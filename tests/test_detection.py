import json

import pytest

from projectsync.discovery import scan


def only(root):
    projects = scan([str(root)]).projects
    assert len(projects) == 1, [p.path for p in projects]
    return projects[0]


REACT = json.dumps({"name": "shop", "version": "1.0.0", "dependencies": {"react": "19"}})
NEXT = json.dumps({"name": "site", "scripts": {}, "dependencies": {"next": "15", "react": "19"},
                   "devDependencies": {"typescript": "5"}})
VUE = json.dumps({"name": "panel", "scripts": {}, "dependencies": {"vue": "3"}})
POM = ("<project><parent><artifactId>spring-boot-starter-parent</artifactId>"
       "<groupId>org.springframework.boot</groupId></parent><artifactId>orders</artifactId></project>")

CASES = {
    "pyproject": ({"p/pyproject.toml": '[project]\nname = "tool"\ndependencies = ["FastAPI>=0.1"]'},
                  ("tool", "Python", "Python", "FastAPI")),
    "requirements": ({"p/requirements.txt": "# web\nDjango==5.0\n"},
                     ("p", "Python", "Python", "Django")),
    "react": ({"p/package.json": REACT}, ("shop", "Node.js", "JavaScript", "React")),
    "next": ({"p/package.json": NEXT}, ("site", "Node.js", "TypeScript", "Next.js")),
    "vue": ({"p/package.json": VUE}, ("panel", "Node.js", "JavaScript", "Vue")),
    "cmake c++": ({"p/CMakeLists.txt": "project(engine CXX)\n", "p/src/a.cpp": ""},
                  ("engine", "C / C++ (CMake)", "C++", "")),
    "cmake c": ({"p/CMakeLists.txt": "project(${NAME})\n", "p/a.c": ""},
                ("p", "C / C++ (CMake)", "C", "")),
    "maven": ({"p/pom.xml": POM}, ("orders", "Java (Maven)", "Java", "Spring Boot")),
    "gradle kotlin": ({"p/settings.gradle.kts": 'rootProject.name = "notes"',
                       "p/build.gradle.kts": 'plugins { id("com.android.application") }',
                       "p/src/Main.kt": ""}, ("notes", "Java (Gradle)", "Kotlin", "Android")),
    "csproj": ({"p/Desk.csproj": "<Project><UseWPF>true</UseWPF></Project>"},
               ("Desk", ".NET", "C#", "WPF")),
    "rust": ({"p/Cargo.toml": '[package]\nname = "crab"\n[dependencies]\naxum = "0.8"'},
             ("crab", "Rust", "Rust", "Axum")),
    "go": ({"p/go.mod": "module github.com/me/server2/v2\n"}, ("server2", "Go", "Go", "")),
    "arduino": ({"Blink/Blink.ino": "void setup(){}"}, ("Blink", "Arduino", "Arduino C++", "")),
    "platformio": ({"p/platformio.ini": "[env:uno]\nframework = arduino\n"},
                   ("p", "PlatformIO", "C++", "Arduino")),
    "kicad": ({"p/amp.kicad_pro": "{}", "p/amp.kicad_pcb": "", "p/amp.kicad_sch": ""},
              ("amp", "KiCad PCB", "KiCad", "")),
    "flutter": ({"p/pubspec.yaml": "name: wallet\ndependencies:\n  flutter:\n    sdk: flutter\n",
                 "p/android/build.gradle": ""}, ("wallet", "Dart / Flutter", "Dart", "Flutter")),
    "unity": ({"p/Assets/a.cs": "", "p/ProjectSettings/ProjectVersion.txt": "", "p/p.sln": ""},
              ("p", "Unity", "C#", "Unity")),
    "ide only": ({"p/.idea/p.iml": "", "p/main.py": ""}, ("p", "JetBrains IDE project", "Python", "")),
    "git only": ({"p/.git/HEAD": "ref: refs/heads/main", "p/a.lua": ""},
                 ("p", "Git repository", "Lua", "")),
}


@pytest.mark.parametrize("case", CASES)
def test_project_types(tree, case):
    files, expected = CASES[case]
    root = tree(files)
    project = only(root)
    assert (project.name, project.kind, project.language, project.framework) == expected
    assert project.path == str(root / next(iter(files)).split("/")[0])


@pytest.mark.parametrize("name", ["package.json", "pyproject.toml", "Cargo.toml", "pom.xml"])
@pytest.mark.parametrize("content", ["", "{", "[" * 50_000, "\x00\xff", '{"name": 5}', "[1]"])
def test_malformed_manifests_still_identify_the_project(tree, name, content):
    project = only(tree({f"broken/{name}": content}))
    assert project.name == "broken"


def test_generic_manifest_name_falls_back_to_folder(tree):
    assert only(tree({"Invoice Tool/package.json": '{"name": "vite-project"}'})).name == "Invoice Tool"


def test_mixed_folder_uses_the_technology_with_most_sources(tree):
    files = {"p/package.json": '{"name": "lint", "scripts": {}}', "p/pyproject.toml": "",
             "p/a.py": "", "p/b.py": "", "p/c.js": ""}
    project = only(tree(files))
    assert project.kind == "Python"
    assert project.technologies == ["Node.js"]


def test_size_and_date_ignore_dependencies(tree):
    import os
    root = tree({"p/go.mod": "module p", "p/a/b.go": "12345", "p/node_modules/x.js": "x" * 9999})
    os.utime(root / "p/go.mod", (1000, 1000))
    os.utime(root / "p/a/b.go", (2000, 2000))
    project = only(root)
    assert (project.size_bytes, project.file_count, project.last_modified) == (13, 2, 2000)
