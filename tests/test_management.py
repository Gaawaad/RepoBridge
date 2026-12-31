"""Collections, archive, duplicates, storage, export and cloning, without a window."""

import csv
import io
import json
import os
import shutil

import pytest
from conftest import ACCOUNT

from repobridge import cloning, duplicates, exporting, storage
from repobridge.cloning import CloneError, folder_problem, parse_slug
from repobridge.database import MIGRATIONS, Database, DatabaseError
from repobridge.discovery.scanner import DEFAULT_EXCLUDES, path_key
from repobridge.errors import AppError, Cancelled
from repobridge.github import GitHubClient


@pytest.fixture
def projects(tree, inventory):
    root = tree({"a/go.mod": "module a", "b/go.mod": "module b", "c/go.mod": "module c"})
    inventory.scan([str(root)])
    return {p.name: p for p in inventory.db.projects()}


def test_collections_favorites_and_archive_survive_a_scan(projects, inventory, tree):
    db, a = inventory.db, projects["a"]
    work = db.save_collection("  Work  ")
    db.set_in_collection(work, a.key, True)
    db.set_in_collection(work, a.key, True)
    db.set_favorite(a.key, True)
    inventory.set_archived(a, True)
    inventory.scan([os.path.dirname(a.path)])
    inventory.refresh(a.key)
    again = db.project(a.key)
    assert again.favorite and again.archived
    assert [(c.name, c.keys) for c in db.collections()] == [("Work", {a.key})]
    db.set_in_collection(work, a.key, False)
    assert db.collections()[0].keys == set()


def test_collection_names(inventory):
    db = inventory.db
    work, home = db.save_collection("Work"), db.save_collection("Home")
    for name, collection in (("work", None), ("WORK", home), ("  ", None)):
        with pytest.raises(DatabaseError):
            db.save_collection(name, collection)
    db.save_collection("work", work)  # Changing only the case is fine
    db.delete_collection(home)
    assert [c.name for c in db.collections()] == ["work"]


def test_removed_project_leaves_nothing_behind(projects, inventory):
    a = projects["a"]
    inventory.db.set_in_collection(inventory.db.save_collection("Work"), a.key, True)
    inventory.db.save_usage(a.key, storage.Usage(1))
    os.unlink(os.path.join(a.path, "go.mod"))
    inventory.scan([os.path.dirname(a.path)])
    assert inventory.db.collections()[0].keys == set() and a.key not in inventory.db.usage()


def test_archived_project_is_not_synchronized_by_itself(work, inventory):
    work.publish()
    project = inventory.refresh(work.project.key)
    inventory.set_sync_mode(project, "scheduled", 15, True)
    later = 10**11
    assert inventory.due_projects(later) == [project.key]
    inventory.set_archived(project, True)
    assert inventory.due_projects(later) == []


def test_upgrade_from_2_0_keeps_projects(tmp_path, monkeypatch, tree):
    from repobridge.inventory import Inventory
    path = tmp_path / "old.db"
    root = tree({"a/go.mod": "module a"})
    with Database(path) as db:
        Inventory(db).scan([str(root)])
        db._db.executescript("DROP TABLE collections; DROP TABLE collection_projects; DROP TABLE storage_usage;"
                             "ALTER TABLE projects DROP COLUMN favorite; ALTER TABLE projects DROP COLUMN archived;"
                             f"PRAGMA user_version = {len(MIGRATIONS) - 1}")
    with Database(path) as db:
        project = db.projects()[0]
        assert (project.name, project.favorite, project.archived) == ("a", False, False)
        assert db.collections() == [] and db.usage() == {}


# --- Storage ---

def test_storage_is_split_by_kind(tree, tmp_path):
    root = tree({"p/main.py": "x" * 100, "p/.github/ci.yml": "y" * 10, "p/node_modules/a/b.js": "z" * 1000,
                 "p/.venv/lib.py": "v" * 500, "p/env3/pyvenv.cfg": "e" * 7, "p/env3/lib/x.py": "f" * 13,
                 "p/.git/objects/x": "g" * 300, "p/sub/node_modules/c.js": "s" * 50, "outside/big": "o" * 9999})
    try:
        os.symlink(root / "outside", root / "p/link", target_is_directory=True)
    except OSError:
        pass  # Windows without the privilege
    usage = storage.measure(str(root / "p"), DEFAULT_EXCLUDES)
    assert (usage.source, usage.git, usage.generated) == (110, 300, 1570)
    assert usage.folders == [("node_modules", 1000), (".venv", 500), (os.path.join("sub", "node_modules"), 50),
                             ("env3", 20)]
    assert usage.total == 1980 and usage.unreadable == 0
    with pytest.raises(Cancelled):
        storage.measure(str(root / "p"), DEFAULT_EXCLUDES, lambda: True)


def test_storage_is_saved_and_nested_projects_count_once(tree, inventory):
    root = tree({"p/package.json": '{"name": "p"}', "p/tools/go.mod": "module t", "q/go.mod": "module q"})
    for name in ("p", "p/tools", "q"):
        inventory.register(str(root / name))
    seen = []
    assert inventory.measure_storage(lambda text, percent: seen.append(percent)) == 3
    usage = inventory.db.usage()
    assert usage[path_key(root / "p")].source == 13 + 8 and usage[path_key(root / "q")].measured > 0
    assert {p.path for p in storage.outermost(inventory.db.projects())} == {str(root / "p"), str(root / "q")}
    assert seen == sorted(seen)


# --- Duplicates ---

def found(inventory):
    names = {p.key: os.path.basename(p.path) for p in inventory.db.projects()}
    return [(g.reason.split(":")[0], g.certain, sorted(names[k] for k in g.keys)) for g in inventory.find_duplicates()]


def test_identical_copies_and_same_names(tree, inventory):
    app = '{"name": "app"}'
    root = tree({"one/package.json": app, "one/x.js": "1234", "copy/package.json": app, "copy/x.js": "1234",
                 "copy/node_modules/m.js": "ignored", "near/package.json": app, "near/x.js": "1235",
                 "old/near/package.json": app, "old/near/x.js": "12345", "other/go.mod": "module other"})
    inventory.scan([str(root)])
    assert found(inventory) == [("Identical files", True, ["copy", "one"]),
                                ("Same name and type, but different content", False, ["near", "near"])]


def test_same_repository_and_same_history(tree, inventory, git):
    root = tree({"first/go.mod": "module first", "first/a.txt": "1"})
    git(root / "first", "init")
    git(root / "first", "add", ".")
    git(root / "first", "commit", "-m", "start")
    for name in ("second", "third"):
        shutil.copytree(root / "first", root / name)
        (root / name / "go.mod").write_text(f"module {name}")
        (root / name / f"{name}.txt").write_text(name * 3)
    for name in ("first", "second"):
        git(root / name, "remote", "add", "origin", "https://github.com/Me/Demo.git" if name == "first"
            else "git@github.com:me/demo.git")
    inventory.scan([str(root)])
    assert found(inventory) == [("Same repository", True, ["first", "second"]),
                                ("Same Git history", True, ["first", "second", "third"])]


def test_parts_of_one_repository_are_no_duplicates(tree, inventory, git):
    root = tree({"mono/a/go.mod": "module a", "mono/b/go.mod": "module b"})
    git(root / "mono", "init")
    git(root / "mono", "remote", "add", "origin", "https://github.com/me/mono")
    git(root / "mono", "add", ".")
    git(root / "mono", "commit", "-m", "x")
    inventory.scan([str(root)])
    assert len(inventory.db.projects()) >= 2 and found(inventory) == []


def test_unreadable_files_are_never_called_identical(projects, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("locked")

    monkeypatch.setattr("builtins.open", refuse)
    a = projects["a"]
    assert duplicates._fingerprint(a, DEFAULT_EXCLUDES, lambda: False) == a.key


# --- Export ---

def test_export_csv_and_json(projects, inventory, tmp_path):
    a = projects["a"]
    a.name = "=1+1"
    inventory.db.set_in_collection(inventory.db.save_collection("Wörk"), a.key, True)
    for name in ("list.csv", "list.json"):
        inventory.export([a, projects["b"]], str(tmp_path / name))
    raw = (tmp_path / "list.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert (rows[0]["name"], rows[0]["collections"], rows[0]["favorite"]) == ("'=1+1", "Wörk", "no")
    assert [r["path"] for r in rows] == [a.path, projects["b"].path]
    data = json.loads((tmp_path / "list.json").read_text("utf-8"))
    assert data["projects"][0]["name"] == "=1+1" and data["projects"][0]["collections"] == ["Wörk"]
    assert set(data["projects"][0]) == set(exporting.COLUMNS)


def test_failed_export_keeps_the_old_file(projects, tmp_path, monkeypatch):
    target = tmp_path / "list.csv"
    target.write_text("old")

    def refuse(*_args):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("os.replace", refuse)
    with pytest.raises(AppError, match="could not be written"):
        exporting.export([projects["a"]], {}, str(target))
    assert target.read_text() == "old" and [p.name for p in tmp_path.glob("*.part")] == []


# --- Cloning ---

@pytest.mark.parametrize("text, slug", [
    ("me/demo", "me/demo"), (" https://github.com/me/demo.git ", "me/demo"), ("github.com/me/demo", "me/demo"),
    ("https://www.github.com/me/demo/tree/main/src", "me/demo"), ("git@github.com:me/demo.git", "me/demo"),
    ("https://github.com/me/demo?tab=readme", "me/demo"), ("https://example.com/me/demo", ""), ("demo", ""),
    ("", ""), ("--upload-pack=x/y", ""), ("https://github.com.evil.test/me/demo", "")])
def test_addresses(text, slug):
    assert parse_slug(text) == slug


def test_destination_rules(tmp_path):
    (tmp_path / "taken").mkdir()
    assert folder_problem(str(tmp_path), "fine.name") == ""
    for name in ("taken", "", "..", "a/b", "a\\b", "CON", "com1.txt", "dot.", "a:b"):
        assert folder_problem(str(tmp_path), name), name
    assert folder_problem(str(tmp_path / "nope"), "x") and folder_problem("relative", "x")


@pytest.fixture
def remote(work):
    """me/demo on the pretend GitHub, with one commit."""
    work.publish()
    return work


def clone(inventory, github, slug, parent, name="copy", **options):
    return inventory.clone(slug, str(parent), name, ACCOUNT, client=GitHubClient(ACCOUNT.token, github.base),
                           url_for=github.url, protocol="http", **options)


def test_clone_adds_the_project(remote, inventory, github, git, tmp_path):
    parent, seen = tmp_path / "clones", []
    parent.mkdir()
    collection = inventory.db.save_collection("Work")
    project = clone(inventory, github, "ME/demo", parent, report=lambda text, _p: seen.append(text),
                    collection_id=collection)
    copy = parent / "copy"
    assert (copy / "app.py").read_text() == "print('hi')\n" and os.listdir(parent) == ["copy"]
    assert project.git.github_slug == "me/demo" and project.kind.startswith("Python")
    assert inventory.db.collections()[0].keys == {project.key}
    assert inventory.settings.clone_folder == str(parent)
    config = (copy / ".git/config").read_text()
    assert ACCOUNT.token not in config and "x-access-token" not in config and "extraheader" not in config
    assert git(copy, "remote", "get-url", "origin") == "https://github.com/me/demo.git"
    assert git(copy, "status", "--porcelain", "--branch").startswith("## main...origin/main")
    assert {g.reason for g in inventory.find_duplicates()} == {"Identical files"}  # Source and copy, listed once
    assert "Asking GitHub" in seen


def test_empty_repository_can_be_cloned(inventory, github, tmp_path):
    github.add("me/empty")
    project = clone(inventory, github, "me/empty", tmp_path, "empty")
    assert project.git.is_repo and not project.git.has_commits


def test_failed_and_cancelled_clones_leave_nothing(remote, inventory, github, tmp_path):
    parent = tmp_path / "clones"
    parent.mkdir()
    with pytest.raises(AppError):
        clone(inventory, github, "me/unknown", parent)
    with pytest.raises(Cancelled):
        clone(inventory, github, "me/demo", parent, cancelled=lambda: True)
    github.path("me/demo").rename(tmp_path / "gone.git")  # Listed by the API, but no longer there
    with pytest.raises(CloneError, match="does not exist"):
        clone(inventory, github, "me/demo", parent)
    assert os.listdir(parent) == []


def test_existing_folder_is_never_touched(remote, inventory, github, tmp_path, monkeypatch):
    target = tmp_path / "copy"
    target.mkdir()
    (target / "mine.txt").write_text("mine")
    with pytest.raises(CloneError, match="exists already"):
        clone(inventory, github, "me/demo", tmp_path)
    monkeypatch.setattr(cloning, "folder_problem", lambda *_: "")  # It appears during the download
    with pytest.raises(CloneError, match="in the meantime"):
        clone(inventory, github, "me/demo", tmp_path)
    assert os.listdir(target) == ["mine.txt"] and not list(tmp_path.glob(".repobridge-*"))


def test_all_repositories_include_read_only_ones(github):
    github.add("me/new", size=2048, pushed_at="2026-12-01T10:00:00Z", fork=True)
    github.add("team/old", archived=True, permissions={"push": False})
    client = GitHubClient(ACCOUNT.token, github.base)
    everything = client.all_repositories()
    assert [(r.slug, r.size_kb, r.fork, r.archived) for r in everything] == [
        ("me/new", 2048, True, False), ("team/old", 0, False, True)]
    assert [r.slug for r in client.repositories()] == ["me/new"]
