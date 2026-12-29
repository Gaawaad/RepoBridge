"""Rules that map files in a folder to a project type."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from . import manifests
from .manifests import Facts

SPECIFIC = 3  # A specialised toolchain, wins over a general one in the same folder
STRONG = 2  # A real project manifest
WEAK = 1  # A hint that also turns up as a stray file


@dataclass(frozen=True)
class Rule:
    ecosystem: str
    kind: str
    language: str  # Empty: decide from the source files
    patterns: tuple[str, ...]
    strength: int = STRONG
    read: Callable[[Path], Facts] | None = None


@dataclass
class Evidence:
    ecosystem: str
    kind: str
    language: str
    strength: int
    markers: list[str]
    name: str = ""
    framework: str = ""
    part_language: str = ""  # Learned from the parts of a solution


# Order breaks ties. Patterns are compared in lower case.
RULES: tuple[Rule, ...] = (
    Rule("unreal", "Unreal Engine", "C++", ("*.uproject",), SPECIFIC, manifests.stem),
    Rule("godot", "Godot", "GDScript", ("project.godot",), SPECIFIC, manifests.godot),
    Rule("flutter", "Dart / Flutter", "Dart", ("pubspec.yaml",), SPECIFIC, manifests.pubspec),
    Rule("embedded", "PlatformIO", "C++", ("platformio.ini",), SPECIFIC, manifests.platformio),
    Rule("embedded", "Arduino", "Arduino C++", ("*.ino",), SPECIFIC),
    Rule("embedded", "Arduino library", "Arduino C++", ("library.properties",), SPECIFIC,
         manifests.arduino_library),
    Rule("kicad", "KiCad PCB", "KiCad", ("*.kicad_pro", "*.kicad_pcb"), SPECIFIC, manifests.stem),
    Rule("dotnet", ".NET", "", ("*.sln", "*.slnx"), STRONG, manifests.stem),
    Rule("dotnet", ".NET", "C#", ("*.csproj",), STRONG, manifests.dotnet),
    Rule("dotnet", ".NET", "F#", ("*.fsproj",), STRONG, manifests.dotnet),
    Rule("dotnet", ".NET", "Visual Basic", ("*.vbproj",), STRONG, manifests.dotnet),
    Rule("rust", "Rust", "Rust", ("cargo.toml",), STRONG, manifests.cargo),
    Rule("go", "Go", "Go", ("go.mod",), STRONG, manifests.go_mod),
    Rule("jvm", "Java (Maven)", "", ("pom.xml",), STRONG, manifests.maven),
    Rule("jvm", "Java (Gradle)", "",
         ("settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts"),
         STRONG, manifests.gradle),
    Rule("jvm", "Scala (sbt)", "Scala", ("build.sbt",)),
    Rule("javascript", "Node.js", "", ("package.json",), STRONG, manifests.package_json),
    Rule("javascript", "Deno", "TypeScript", ("deno.json", "deno.jsonc")),
    Rule("python", "Python", "Python", ("pyproject.toml",), STRONG, manifests.pyproject),
    Rule("python", "Python", "Python", ("setup.py", "setup.cfg", "pipfile", "manage.py"),
         STRONG, manifests.python_other),
    Rule("php", "PHP", "PHP", ("composer.json",), STRONG, manifests.composer),
    Rule("ruby", "Ruby", "Ruby", ("gemfile", "*.gemspec"), STRONG, manifests.gemfile),
    Rule("swift", "Swift", "Swift", ("package.swift",)),
    Rule("elixir", "Elixir", "Elixir", ("mix.exs",)),
    Rule("zig", "Zig", "Zig", ("build.zig",)),
    Rule("haskell", "Haskell", "Haskell", ("*.cabal", "stack.yaml")),
    Rule("r", "R", "R", ("*.rproj",), STRONG, manifests.stem),
    Rule("cpp", "C / C++ (CMake)", "", ("cmakelists.txt",), STRONG, manifests.cmake),
    Rule("cpp", "C / C++ (Meson)", "", ("meson.build",)),
    Rule("cpp", "C / C++ (Visual Studio)", "", ("*.vcxproj",), STRONG, manifests.stem),
    Rule("python", "Python", "Python", ("requirements.txt", "environment.yml"), WEAK,
         manifests.requirements),
    Rule("make", "Makefile", "", ("makefile",), WEAK),
)

# Generated or platform code that belongs to the project above it.
ABSORBS: dict[str, frozenset[str]] = {
    "unity": frozenset({"dotnet"}),
    "unreal": frozenset({"dotnet", "cpp"}),
    "flutter": frozenset({"jvm", "swift", "cpp", "ruby"}),
    "embedded": frozenset({"cpp", "make"}),
    "cpp": frozenset({"make"}),
}
NATIVE_SHELLS = frozenset({"React Native", "Expo", "Capacitor"})

# Folders that support a project rather than being one.
SUPPORT_DIRS = frozenset({
    "doc", "docs", "test", "tests", "example", "examples", "sample", "samples", "fixtures",
    "testdata", "templates", "third_party", "third-party", "external",
})

LANGUAGE_BY_EXTENSION = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript",
    ".cjs": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".vue": "Vue",
    ".svelte": "Svelte", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".scala": "Scala",
    ".cs": "C#", ".fs": "F#", ".vb": "Visual Basic", ".c": "C", ".cpp": "C++", ".cc": "C++",
    ".cxx": "C++", ".hpp": "C++", ".rs": "Rust", ".go": "Go", ".php": "PHP", ".rb": "Ruby",
    ".swift": "Swift", ".dart": "Dart", ".r": "R", ".jl": "Julia", ".m": "MATLAB / Objective-C",
    ".ino": "Arduino C++", ".kicad_sch": "KiCad", ".kicad_pcb": "KiCad", ".lua": "Lua",
    ".ex": "Elixir", ".exs": "Elixir", ".zig": "Zig", ".hs": "Haskell", ".gd": "GDScript",
    ".sh": "Shell", ".ps1": "PowerShell", ".html": "HTML", ".css": "CSS", ".sql": "SQL",
    ".ipynb": "Jupyter Notebook", ".v": "Verilog", ".sv": "SystemVerilog", ".vhd": "VHDL",
    ".vhdl": "VHDL", ".asm": "Assembly", ".tex": "TeX",
}

LANGUAGES_BY_ECOSYSTEM = {
    "dotnet": ("C#", "F#", "Visual Basic", "C++"),
    "jvm": ("Java", "Kotlin", "Scala"),
    "javascript": ("JavaScript", "TypeScript", "Vue", "Svelte"),
    "python": ("Python", "Jupyter Notebook"),
    "cpp": ("C", "C++"),
    "rust": ("Rust",), "go": ("Go",), "php": ("PHP",), "ruby": ("Ruby",),
}


def detect(folder: Path, files: list[str], dirs: list[str]) -> list[Evidence]:
    """Return one Evidence per technology found directly in ``folder``."""
    lower = {name.lower(): name for name in files}
    found: dict[str, Evidence] = {}

    if "projectsettings" in {d.lower() for d in dirs} and "assets" in {d.lower() for d in dirs}:
        found["unity"] = Evidence("unity", "Unity", "C#", SPECIFIC, ["ProjectSettings"],
                                  framework="Unity")

    for rule in RULES:
        matches = sorted(
            original for name, original in lower.items()
            if any(fnmatchcase(name, pattern) for pattern in rule.patterns)
        )
        if not matches:
            continue
        # The first pattern listed is the most informative, so read that file.
        matches.sort(key=lambda m: next(
            i for i, p in enumerate(rule.patterns) if fnmatchcase(m.lower(), p)))
        facts = rule.read(folder / matches[0]) if rule.read else Facts()
        if rule.read is manifests.stem and len(matches) > 1:
            stems = {Path(m).stem for m in matches}
            if len(stems) > 1:
                facts = Facts()  # Several candidates: the folder name is the fair choice
        evidence = found.get(rule.ecosystem)
        if evidence is None:
            found[rule.ecosystem] = Evidence(
                rule.ecosystem, rule.kind, facts.language or rule.language, rule.strength,
                matches, facts.name, facts.framework)
        else:
            evidence.markers += matches
            evidence.strength = max(evidence.strength, rule.strength)
            evidence.name = evidence.name or facts.name
            evidence.framework = evidence.framework or facts.framework
            evidence.language = evidence.language or facts.language or rule.language

    ordered = sorted(found.values(), key=lambda e: -e.strength)
    if not ordered and ".idea" in {d.lower() for d in dirs}:
        ordered.append(Evidence("ide", "JetBrains IDE project", "", WEAK, [".idea"]))
    return ordered
