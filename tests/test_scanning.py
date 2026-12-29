import os
import sys

import pytest

from projectsync.discovery import ScanOptions, inspect_folder, path_key, scan


def names(root, *more, **options):
    return sorted(p.name for p in scan([str(root), *map(str, more)], ScanOptions(**options)).projects)


# --- Nesting ------------------------------------------------------------------------------

def test_solution_absorbs_its_projects_and_learns_the_framework(tree):
    root = tree({"App/App.sln": "", "App/Web/Web.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web">',
                 "App/Core/Core.csproj": ""})
    projects = scan([str(root)]).projects
    assert [(p.name, p.language, p.framework) for p in projects] == [("App", "C#", "ASP.NET Core")]


def test_components_can_be_listed(tree):
    root = tree({"App/App.sln": "", "App/Core/Core.csproj": ""})
    assert names(root, list_components=True) == ["App", "Core"]


def test_other_technology_below_a_project_is_listed_with_its_parent(tree):
    root = tree({"shop/package.json": '{"name": "shop"}', "shop/api/go.mod": "module api"})
    found = {p.name: p for p in scan([str(root)]).projects}
    assert found["api"].parent_key == found["shop"].key


def test_nested_repository_is_its_own_project(tree):
    root = tree({"a/Cargo.toml": '[package]\nname="a"', "a/b/Cargo.toml": '[package]\nname="b"',
                 "a/b/.git/HEAD": "ref: x"})
    assert names(root) == ["a", "b"]


def test_stray_markers_do_not_hide_projects_below(tree):
    root = tree({"requirements.txt": "requests", "package.json": '{"dependencies": {"left-pad": "1"}}',
                 "one/requirements.txt": "", "two/pyproject.toml": "",
                 "three/package.json": '{"name": "three"}'})
    assert {"one", "two", "three"} <= set(names(root))


def test_examples_and_docs_belong_to_the_project(tree):
    root = tree({"lib/pyproject.toml": "", "lib/docs/package.json": '{"name": "docs-site"}',
                 "lib/examples/x/go.mod": "module x"})
    assert names(root) == ["lib"]


def test_react_native_shell_is_absorbed(tree):
    root = tree({"m/package.json": '{"name": "m", "dependencies": {"react-native": "1"}}',
                 "m/android/build.gradle": "", "m/ios/Podfile": ""})
    assert names(root) == ["m"]


# --- Exclusions ---------------------------------------------------------------------------

@pytest.mark.parametrize("folder", ["node_modules", ".venv", "build", "dist", "__pycache__", "Build",
                                    ".cache", "vendor"])
def test_generated_folders_are_skipped(tree, folder):
    assert names(tree({f"{folder}/x/package.json": '{"name": "x"}'})) == []


def test_environment_is_recognised_under_any_name(tree):
    assert names(tree({"myenv/pyvenv.cfg": "", "myenv/x/setup.py": ""})) == []


def test_installed_arduino_libraries_are_skipped(tree):
    root = tree({"Arduino/libraries/Servo/library.properties": "name=Servo",
                 "Arduino/Blink/Blink.ino": ""})
    assert names(root) == ["Blink"]


def test_custom_exclusions(tree):
    root = tree({"archive/a/go.mod": "module a", "build/b/go.mod": "module b"})
    assert names(root, excludes=[" Archive "]) == ["b"]


def test_chosen_folder_is_scanned_even_if_its_name_is_excluded(tree):
    root = tree({"build/tool/go.mod": "module tool"})
    assert names(root / "build") == ["tool"]


# --- Duplicates ---------------------------------------------------------------------------

def test_overlapping_folders_give_one_result(tree):
    root = tree({"dev/a/go.mod": "module a"})
    assert names(root, root / "dev", root / "dev" / "a", str(root) + os.sep) == ["a"]


@pytest.mark.skipif(sys.platform == "win32", reason="Links need extra rights on Windows")
def test_links_neither_duplicate_nor_loop(tree):
    root = tree({"a/go.mod": "module a"})
    (root / "alias").symlink_to(root / "a", target_is_directory=True)
    (root / "a" / "loop").symlink_to(root, target_is_directory=True)
    assert names(root) == ["a"]
    assert names(root, root / "alias") == ["a"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths only")
def test_windows_paths_ignore_case_and_junctions(tree):
    import _winapi
    root = tree({"Proj/go.mod": "module a"})
    _winapi.CreateJunction(str(root / "Proj"), str(root / "Alias"))
    assert names(root, str(root / "Proj").upper()) == ["a"]
    assert path_key(str(root).upper()) == path_key(root)


# --- Robustness ---------------------------------------------------------------------------

def test_missing_folder_is_reported_not_raised(tmp_path):
    result = scan([str(tmp_path / "gone")])
    assert result.projects == [] and result.scanned_roots == [] and len(result.errors) == 1


def test_unreadable_folder_does_not_stop_the_scan(tree, monkeypatch):
    root = tree({"locked/go.mod": "", "ok/go.mod": "module ok"})
    real = os.scandir

    def scandir(path):
        if str(path).endswith("locked"):
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    result = scan([str(root)])
    assert [p.name for p in result.projects] == ["ok"]
    assert result.errors == [(str(root / "locked"), "Permission denied")]


def test_cancel_keeps_what_was_found(tree):
    root = tree({f"p{i}/go.mod": f"module p{i}" for i in range(9)})
    seen = []
    result = scan([str(root)], progress=lambda p: seen.append(p.found), cancelled=lambda: len(seen) >= 5)
    assert result.cancelled and 0 < len(result.projects) < 9


def test_very_deep_folders(tree, tmp_path):
    root = tree({"/".join(["d"] * 100) + "/go.mod": "module deep"})
    assert names(root) == ["deep"]


def test_inspect_accepts_any_folder(tree):
    project = inspect_folder(str(tree({"notes.txt": "hello"})))
    assert (project.name, project.kind, project.file_count) == ("work", "Folder", 1)


def test_unicode_and_spaces(tree):
    root = tree({"مشروع تجريبي/requirements.txt": "flask"})
    project = scan([str(root)]).projects[0]
    assert project.name == "مشروع تجريبي" and project.framework == "Flask"
