import shutil
import sqlite3

import pytest

from repobridge import paths
from repobridge.database import Database, DatabaseError
from repobridge.discovery import path_key
from repobridge.inventory import Inventory, InventoryError


def listed(inventory):
    return sorted(p.name for p in inventory.db.projects())


def test_inventory_survives_reopening(tree, tmp_path):
    root = tree({"a/go.mod": "module a", "b/requirements.txt": "flask"})
    with Database(tmp_path / "x.db") as db:
        Inventory(db).settings.scan_folders = [str(root)]
        Inventory(db).scan([str(root)])
        before = db.projects()
    with Database(tmp_path / "x.db") as db:
        assert db.projects() == before and len(before) == 2
        assert Inventory(db).settings.scan_folders == [str(root)]
        assert db.activity()[0].message.startswith("Scan finished: 2 projects found, 2 new")


def test_repeat_scan_adds_nothing(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    assert inventory.scan([str(root)]).added == 1
    first_seen = inventory.db.projects()[0].first_seen
    assert inventory.scan([str(root), str(root / "a")]).added == 0
    assert [p.first_seen for p in inventory.db.projects()] == [first_seen]


def test_deleted_folder_is_marked_missing_and_recovers(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    shutil.rmtree(root / "a")
    assert inventory.scan([str(root)]).missing == 1
    assert inventory.db.projects()[0].missing
    assert inventory.scan([str(root)]).missing == 0  # Reported once
    tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    assert not inventory.db.projects()[0].missing


def test_folder_that_stops_being_a_project_is_removed(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    (root / "a/go.mod").unlink()
    assert inventory.scan([str(root)]).removed == 1
    assert listed(inventory) == []


def test_unplugged_drive_changes_nothing(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    root.rename(root.with_name("elsewhere"))
    inventory.scan([str(root)])
    assert not inventory.db.projects()[0].missing


def test_cancelled_scan_never_removes(tree, inventory):
    root = tree({"a/go.mod": "module a", "b/go.mod": "module b"})
    inventory.scan([str(root)])
    (root / "b/go.mod").unlink()
    assert inventory.scan([str(root)], cancelled=lambda: True).cancelled
    assert listed(inventory) == ["a", "b"]


def test_cancel_during_git_checks_saves_projects(tree, inventory, git):
    root = tree({f"p{i}/go.mod": f"module p{i}" for i in range(12)})
    for i in range(12):
        git(root / f"p{i}", "init")
    done = []
    summary = inventory.scan([str(root)], git_progress=lambda d, t: done.append(d),
                             cancelled=lambda: bool(done))
    assert summary.cancelled and len(listed(inventory)) == 12
    assert any("cancelled" in p.git.error for p in inventory.db.projects())


def test_manual_project_survives_and_is_refreshed(tree, inventory):
    root = tree({"notes/a.txt": "1"})
    project = inventory.register(str(root / "notes"))
    assert (project.kind, project.source) == ("Folder", "manual")
    tree({"notes/b.txt": "22"})
    inventory.scan([str(root)])
    assert [(p.file_count, p.source) for p in inventory.db.projects()] == [(2, "manual")]


def test_registering_a_known_project_does_not_duplicate(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    inventory.register(str(root / "a"))
    assert [p.source for p in inventory.db.projects()] == ["manual"]


def test_registering_a_missing_folder_explains(tmp_path, inventory):
    with pytest.raises(InventoryError, match="does not exist"):
        inventory.register(str(tmp_path / "nope"))


def test_hidden_project_stays_hidden_until_restored(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    key = path_key(root / "a")
    inventory.hide(key)
    inventory.scan([str(root)])
    assert listed(inventory) == []
    inventory.unhide(key)
    assert listed(inventory) == ["a"]


def test_refresh_reports_a_vanished_folder(tree, inventory):
    root = tree({"a/go.mod": "module a"})
    inventory.scan([str(root)])
    shutil.rmtree(root / "a")
    assert inventory.refresh(path_key(root / "a")).missing


def test_scan_does_not_modify_the_project(tree, inventory, git):
    root = tree({"a/go.mod": "module a"})
    git(root / "a", "init")
    git(root / "a", "add", ".")

    def snapshot():
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*")}

    before = snapshot()
    inventory.scan([str(root)])
    assert snapshot() == before


def test_newer_database_is_refused(tmp_path):
    raw = sqlite3.connect(tmp_path / "x.db")
    raw.execute("PRAGMA user_version = 99")
    raw.close()
    with pytest.raises(DatabaseError, match="newer version"):
        Database(tmp_path / "x.db")


def test_damaged_database_is_explained(tmp_path):
    (tmp_path / "x.db").write_bytes(b"not a database" * 100)
    with pytest.raises(DatabaseError, match="cannot be opened"):
        Database(tmp_path / "x.db")


def test_activity_is_bounded(inventory):
    inventory.db.log_many(("info", str(i)) for i in range(1200))
    entries = inventory.db.activity(5000)
    assert len(entries) == 1000 and entries[0].message == "1199"


def test_projectsync_inventory_is_carried_over_once(tree):
    root = tree({"a/go.mod": "module a"})
    old_path = paths.data_dir() / "projectsync.db"
    with Database(old_path) as old:  # Still open while copying, so its log is not merged yet
        Inventory(old).settings.scan_folders = [str(root)]
        Inventory(old).scan([str(root)])
        path = paths.database_path()
    with Database(path) as db:
        assert path.name == "repobridge.db" and [p.name for p in db.projects()] == ["a"]
        assert Inventory(db).settings.scan_folders == [str(root)]
        db.delete(db.projects()[0].key)
    with Database(paths.database_path()) as db:
        assert db.projects() == []  # Not copied again over newer data
    assert old_path.exists()


def test_old_and_new_data_folders(monkeypatch, tmp_path):
    monkeypatch.delenv("REPOBRIDGE_DATA_DIR")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    old = paths._data_folder("ProjectSync")
    old.mkdir(parents=True)
    with Database(old / "projectsync.db") as db:
        db.set_setting("x", 1)
    with Database(paths.database_path()) as db:
        assert db.get_setting("x") == 1 and "repobridge" in db.path.lower()


def test_damaged_projectsync_inventory_does_not_block_the_start():
    (paths.data_dir() / "projectsync.db").write_bytes(b"not a database" * 100)
    with Database(paths.database_path()) as db:
        assert db.projects() == []


def test_inventory_of_version_1_1_is_upgraded(tmp_path, monkeypatch):
    from repobridge import database
    from repobridge.models import Project

    path = tmp_path / "old.db"
    current = database.MIGRATIONS
    monkeypatch.setattr(database, "MIGRATIONS", current[:-1])
    with database.Database(path) as old:
        old.upsert(Project(key="k", path="/k", name="kept", kind="Python"))
    monkeypatch.setattr(database, "MIGRATIONS", current)
    with database.Database(path) as upgraded:
        assert upgraded.projects()[0].name == "kept" and upgraded.projects()[0].sync_error == ""
        assert upgraded.sync_rules() == {} and upgraded.sync_runs() == []
