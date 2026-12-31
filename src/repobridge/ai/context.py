"""Collect what the assistant may see of a project. Files that may hold secrets are left out whole."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from .. import git_ops, safety
from ..errors import AppError
from ..git_ops import run, run_bytes
from ..models import Project

MAX_NAMES = 150
MAX_WALK = 5000
MANIFEST_CHARS = 3000
EXCERPT_CHARS = 3000
README_CHARS = 5000
DIFF_CHARS = 24_000
FILE_DIFF_CHARS = 5000

MANIFESTS = ("pyproject.toml", "requirements.txt", "setup.cfg", "package.json", "cargo.toml", "go.mod", "pom.xml",
             "build.gradle", "build.gradle.kts", "settings.gradle", "cmakelists.txt", "platformio.ini", "composer.json",
             "gemfile", "pubspec.yaml", "makefile", "dockerfile")
SOURCES = (".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".java", ".kt", ".cs", ".rs", ".go", ".c", ".cpp", ".h", ".hpp",
           ".ino", ".php", ".rb", ".dart", ".swift")
ENTRY_NAMES = ("main", "app", "index", "__main__", "program", "server", "cli", "lib", "mod")


@dataclass
class Material:
    """Text about a project, and what was kept out of it."""

    parts: list[tuple[str, str]] = field(default_factory=list)
    withheld: list[str] = field(default_factory=list)

    def add(self, title: str, text: str) -> None:
        if text.strip():
            self.parts.append((title, text.strip()))

    def render(self) -> str:
        return "\n\n".join(f"## {title}\n{text}" for title, text in self.parts)


def files(project: Project, excludes: frozenset[str]) -> list[str]:
    """Names of the project's own files: what Git would publish, or a walk without generated folders."""
    if git_ops.find_root(project.path):
        try:
            output = run(project.path, "ls-files", "-z", "--cached", "--others", "--exclude-standard", timeout=60)
            return sorted({name for name in output.split("\0") if name and not name.endswith("/")})
        except AppError:
            pass
    found: list[str] = []
    skipped = {name.lower() for name in excludes}
    for folder, folders, names in os.walk(project.path):
        folders[:] = sorted(f for f in folders if not f.startswith(".") and f.lower() not in skipped)
        base = os.path.relpath(folder, project.path)
        found += [(name if base == "." else os.path.join(base, name)).replace(os.sep, "/") for name in names]
        if len(found) >= MAX_WALK:
            break
    return sorted(found[:MAX_WALK])


def _read(project: Project, name: str, limit: int, material: Material) -> str:
    """Start of a text file; empty for binary files, links, and anything that may hold a secret."""
    path = os.path.join(project.path, name)
    try:
        if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > safety.MIB:
            return ""
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return ""
    if safety.worst(safety.check_name(name), safety.check_content(data)):
        material.withheld.append(name)
        return ""
    if b"\0" in data:
        return ""
    text = data.decode("utf-8", "replace")
    return text if len(text) <= limit else text[:limit] + "\n[shortened]"


def describe(project: Project, excludes: frozenset[str], readme: bool = True, sources: bool = False) -> Material:
    material = Material()
    known = [("Name", project.name), ("Type", project.kind), ("Language", project.language),
             ("Framework", project.framework), ("Also uses", ", ".join(project.technologies))]
    material.add("Detected facts", "\n".join(f"{key}: {value}" for key, value in known if value))
    names = files(project, excludes)
    shown = sorted(names, key=lambda n: (n.count("/"), n.lower()))[:MAX_NAMES]
    material.add("Files", "\n".join(shown) + (f"\nand {len(names) - len(shown)} more" if len(names) > MAX_NAMES
                                              else ""))
    top = [name for name in names if name.count("/") <= 1]
    for name in [n for n in top if n.rsplit("/", 1)[-1].lower() in MANIFESTS][:5]:
        material.add(f"Content of {name}", _read(project, name, MANIFEST_CHARS, material))
    if readme:
        for name in [n for n in names if "/" not in n and n.lower().startswith("readme")][:1]:
            material.add(f"Content of {name}", _read(project, name, README_CHARS, material))
    if sources:
        code = [n for n in names if n.lower().endswith(SOURCES)]
        code.sort(key=lambda n: (os.path.splitext(n.rsplit("/", 1)[-1])[0].lower() not in ENTRY_NAMES, n.count("/"),
                                 n.lower()))
        for name in code[:5]:
            material.add(f"Start of {name}", _read(project, name, EXCERPT_CHARS, material))
    return material


def changes(project: Project, selected: set[str] | None = None) -> Material:
    """Uncommitted changes, for the given files or all of them. Without any, the last commit."""
    root = git_ops.find_root(project.path)
    if not root:
        raise AppError("This project has no Git repository, so there are no changes to describe.")
    material = Material()
    git = git_ops.inspect(project.path)
    options = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames")
    # Names are relative to the project, also when it is a part of a larger repository.
    tracked = _names(run(project.path, "diff", *options, "--name-only", "--relative", "-z", "HEAD", "--", ".",
                         timeout=60)) if git.has_commits else []
    new = _names(run(project.path, "ls-files", "-z", "--others", "--exclude-standard", timeout=60))
    if selected is not None:
        tracked, new = ([name for name in names if name in selected] for names in (tracked, new))
    if tracked or new:
        material.add("Changed files", "\n".join([f"changed: {n}" for n in tracked] + [f"new: {n}" for n in new][:200]))
        for name in tracked[:200]:
            _add_diff(material, name, run_bytes(project.path, "diff", *options, "--relative", "HEAD", "--",
                                                f":(literal){name}", timeout=60))
        for name in new[:200]:
            if not name.endswith("/") and _room(material):
                material.add(f"New file {name}", _read(project, name, FILE_DIFF_CHARS, material))
    elif selected is not None or not git.has_commits:
        raise AppError("There are no changes to describe.")
    else:
        material.add("Last commit", run(project.path, "log", "-1", "--format=%s%n%b"))
        show = ("diff-tree", "--root", "--no-commit-id", "--relative", *options)
        names = _names(run(project.path, *show, "-r", "-z", "--name-only", "HEAD"))
        material.add("Changed files", "\n".join(names[:200]))
        for name in names[:200]:
            _add_diff(material, name, run_bytes(project.path, *show, "-p", "HEAD", "--", f":(literal){name}",
                                                timeout=60))
    return material


def _names(output: str) -> list[str]:
    return [name for name in output.split("\0") if name]


def _room(material: Material) -> bool:
    return sum(len(text) for _, text in material.parts) < DIFF_CHARS


def _add_diff(material: Material, name: str, diff: bytes) -> None:
    # Removed lines count too: a secret that is taken out must not be sent either.
    if len(diff) > safety.MIB or not _room(material):
        return
    plain = b"\n".join(line[1:] if line[:1] in (b"+", b"-", b" ") else line for line in diff.split(b"\n"))
    if safety.worst(safety.check_name(name), safety.check_content(plain)):
        material.withheld.append(name)
        return
    text = diff.decode("utf-8", "replace")
    start = text.find("@@")
    if start < 0:
        return  # Binary, or only the file mode changed
    text = text[start:]
    shortened = "\n[shortened]" if len(text) > FILE_DIFF_CHARS else ""
    material.add(f"Changes in {name}", text[:FILE_DIFF_CHARS] + shortened)
