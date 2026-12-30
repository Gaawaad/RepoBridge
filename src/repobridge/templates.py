"""Suggested .gitignore and README content. The user edits both before anything is written."""

from __future__ import annotations

from .models import Project

COMMON_IGNORES = """\
# Secrets and local settings
.env
.env.*
!.env.example
*.pfx
*.p12
*.ppk
id_rsa
id_ed25519

# System and editor files
.DS_Store
Thumbs.db
desktop.ini
.idea/
.vscode/
*.log
"""

IGNORES = {
    "Python": "__pycache__/\n*.py[cod]\n.venv/\nvenv/\nenv/\nbuild/\ndist/\n*.egg-info/\n.pytest_cache/\n"
              ".mypy_cache/\n.ruff_cache/\n.ipynb_checkpoints/\n.coverage\nhtmlcov/\n",
    "Node.js": "node_modules/\ndist/\nbuild/\n.next/\n.nuxt/\n.output/\n.svelte-kit/\n.cache/\ncoverage/\n"
               "*.tsbuildinfo\n",
    ".NET": "bin/\nobj/\n.vs/\n*.user\n*.suo\nTestResults/\n",
    "Java": "target/\nbuild/\n.gradle/\n*.class\nlocal.properties\n",
    "Rust": "target/\n",
    "Go": "bin/\n*.exe\n*.test\n",
    "C / C++": "build/\ncmake-build-*/\n.vs/\n*.o\n*.obj\n*.exe\n*.pdb\n*.ilk\n",
    "PlatformIO": ".pio/\n",
    "Arduino": "build/\n",
    "KiCad": "*-backups/\n*.kicad_prl\n*.lck\nfp-info-cache\n_autosave-*\n",
    "Dart": ".dart_tool/\nbuild/\n",
    "Unity": "[Ll]ibrary/\n[Tt]emp/\n[Oo]bj/\n[Bb]uild/\n[Ll]ogs/\n[Uu]ser[Ss]ettings/\n*.csproj\n*.sln\n",
    "Unreal": "Binaries/\nDerivedDataCache/\nIntermediate/\nSaved/\n",
    "Godot": ".godot/\n",
    "PHP": "vendor/\n",
    "Ruby": ".bundle/\nvendor/bundle/\n",
}


def gitignore(project: Project) -> str:
    text = COMMON_IGNORES
    kinds = [project.kind, *project.technologies]
    if project.kind in ("JetBrains IDE project", "Git repository", "Folder"):
        kinds += {"Python": ["Python"], "JavaScript": ["Node.js"], "TypeScript": ["Node.js"],
                  "C": ["C / C++"], "C++": ["C / C++"], "Java": ["Java"], "C#": [".NET"]
                  }.get(project.language, [])
    for name, rules in IGNORES.items():
        if any(kind.startswith(name) for kind in kinds):
            text += f"\n# {name}\n{rules}"
    return text


def readme(project: Project, description: str = "") -> str:
    """Only state what is known about the project; the rest is for the user to add."""
    lines = [f"# {project.name}", ""]
    if description.strip():
        lines += [description.strip(), ""]
    built_with = [part for part in dict.fromkeys((project.language, project.framework)) if part]
    if built_with:
        lines += ["## Built with", "", *(f"- {part}" for part in built_with), ""]
    steps = {
        "pyproject.toml": "python -m pip install -e .",
        "requirements.txt": "python -m pip install -r requirements.txt",
        "package.json": "npm install", "Cargo.toml": "cargo build", "go.mod": "go build ./...",
        "pom.xml": "mvn package", "platformio.ini": "pio run",
        "CMakeLists.txt": "cmake -B build\ncmake --build build",
    }
    command = next((steps[marker] for marker in project.markers if marker in steps), "")
    if command:
        lines += ["## Setup", "", "```sh", command, "```", ""]
    return "\n".join(lines)
