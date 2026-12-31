"""Themes, tray, startup, backup, updates and the single running copy."""

import hashlib
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon
from test_ui import open_window  # noqa: F401 (fixture)

from repobridge import autostart, backup, updates
from repobridge.backup import BackupError
from repobridge.database import Database
from repobridge.discovery.scanner import path_key
from repobridge.errors import Cancelled
from repobridge.inventory import Inventory
from repobridge.models import Status
from repobridge.ui import main_window, theme
from repobridge.ui.instance import Instance


@pytest.fixture(autouse=True)
def no_real_startup_entry(monkeypatch):
    monkeypatch.setattr(autostart, "NAME", "RepoBridgeTest")
    yield
    if sys.platform == "win32":
        autostart.set_enabled(False)


@pytest.fixture
def tray(monkeypatch):
    """Pretend that there is a notification area, and record what is shown there."""
    shown = []
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(main_window.MainWindow, "_notify", lambda self, title, text: shown.append((title, text)))
    quits = []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: quits.append(True)))
    yield shown, quits
    QApplication.setQuitOnLastWindowClosed(True)


def press(box, role=QMessageBox.ButtonRole.AcceptRole):
    next(b for b in box.buttons() if box.buttonRole(b) == role).click()


# --- Themes ---

def contrast(one, two):
    def light(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    high, low = sorted((light(one), light(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("name", [theme.DARK, theme.LIGHT])
def test_texts_are_readable_in_every_theme(name):
    theme.use(name)
    try:
        c = theme._THEMES[name]
        pairs = [(c[text], c[ground]) for text in ("TEXT", "MUTED") for ground in ("BACKGROUND", "SURFACE", "RAISED")]
        pairs += [(c["ACCENT_TEXT"], c["ACCENT"]), (c["ACCENT_TEXT"], c["ACCENT_HOVER"]), (c["TEXT"], c["SELECTED"])]
        pairs += [(colour, c["SURFACE"]) for colour in theme.LEVEL_COLOURS.values()]
        assert [(p, round(contrast(*p), 1)) for p in pairs if contrast(*p) < 4.5] == []
        for part in ("check", "chevron"):
            assert os.path.isfile(f"{theme.ASSETS}/{part}-{name}.svg")
        assert set(theme.STATUS_COLOURS) == set(Status)
    finally:
        theme.use(theme.DARK)


def test_theme_changes_at_once_and_is_remembered(qapp, open_window, tree):  # noqa: F811
    window = open_window()
    window.inventory.register(str(tree({"a/go.mod": "module a"}) / "a"))
    window.reload()
    page = window.settings
    page.theme.setCurrentIndex(page.theme.findData(theme.LIGHT))
    page.theme.activated.emit(page.theme.currentIndex())
    assert theme.current == theme.LIGHT and theme.BACKGROUND in qapp.styleSheet()
    assert window.grab().toImage().pixelColor(230, 5).name() == theme.BACKGROUND
    assert window.inventory.settings.theme == theme.LIGHT
    assert open_window().settings.theme.currentData() == theme.LIGHT
    window.set_theme(theme.SYSTEM)
    assert theme.current in (theme.DARK, theme.LIGHT)
    window.set_theme(theme.DARK)
    assert theme.current == theme.DARK


# --- Tray and startup ---

def test_closing_hides_only_when_asked_for(open_window, tray):  # noqa: F811
    shown, quits = tray
    window = open_window()
    window.settings.tray.click()
    assert window.inventory.settings.tray and not QApplication.quitOnLastWindowClosed()
    window.close()
    window.bring_up()
    assert window.isVisible() and window.timer.isActive()
    window.close()
    assert not window.isVisible() and len(shown) == 1 and not quits  # Explained once
    window.leave()
    assert quits and not window.timer.isActive()


def test_without_a_notification_area_closing_ends_it(open_window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    window = open_window()
    window.set_tray(True)
    window._show_settings()
    assert not window.settings.tray.isEnabled() and QApplication.quitOnLastWindowClosed()
    window.close()
    assert not window.timer.isActive()


def test_signing_out_of_the_computer_is_not_held_up(open_window, tray):  # noqa: F811
    window = open_window()
    window.set_tray(True)
    window._on_session_end(None)
    assert window.close() and not window.timer.isActive()


def test_background_start_stays_out_of_the_way(open_window, tray):  # noqa: F811
    window = open_window()
    window.hide()
    window.set_tray(True)
    window.start(True)
    assert not window.isVisible()
    window.set_tray(False)
    window.start(True)
    assert window.isMinimized()
    window.bring_up()
    assert not window.isMinimized()


def test_startup_entry(open_window, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    window = open_window()
    assert not autostart.enabled() and not window.settings.autostart.isChecked()
    window.settings.autostart.click()
    assert autostart.enabled() and window.settings.autostart.isChecked()
    monkeypatch.setattr(sys, "executable", os.path.join(os.path.dirname(sys.executable), "elsewhere", "python"))
    assert not autostart.enabled()  # It would start another copy
    monkeypatch.undo()
    monkeypatch.setattr(autostart, "NAME", "RepoBridgeTest")
    autostart.set_enabled(False)
    autostart.set_enabled(False)


def test_only_one_copy_runs(qtbot, tmp_path):
    first, second = Instance(tmp_path), Instance(tmp_path)
    assert first.acquire()
    try:
        assert not second.acquire()
        with qtbot.waitSignal(first.show_requested, timeout=5000):
            second.ask_to_show()
    finally:
        first.release()
    assert second.acquire()
    second.release()


# --- Backup ---

@pytest.fixture
def filled(tree, inventory):
    root = tree({"a/go.mod": "module a", "b/go.mod": "module b", "c/go.mod": "module c", "notes/x.txt": "1"})
    inventory.scan([str(root)])
    inventory.register(str(root / "notes"))
    db = inventory.db
    db.set_favorite(path_key(root / "a"), True)
    db.set_archived(path_key(root / "b"), True)
    inventory.hide(path_key(root / "c"))
    db.set_in_collection(db.save_collection("Work"), path_key(root / "a"), True)
    inventory.settings.excludes = ["one"]
    inventory.settings.theme = "light"
    inventory.settings.github_login = "me"
    return root


def test_backup_restores_everything_on_an_empty_computer(filled, inventory, tmp_path):
    file = tmp_path / "backup.json"
    backup.save(inventory, file)
    assert "github_login" not in file.read_text("utf-8")
    with Database(tmp_path / "new.db") as db:
        new = Inventory(db)
        result = backup.restore(new, backup.load(file))
        assert (result.projects, result.skipped) == (4, 0)
        marks = {p.name: (p.favorite, p.archived, p.source) for p in db.projects()}
        assert marks == {"a": (True, False, "scan"), "b": (False, True, "scan"), "notes": (False, False, "manual")}
        assert [p.name for p in db.projects(ignored=True)] == ["c"]
        assert [(c.name, c.keys) for c in db.collections()] == [("Work", {path_key(filled / "a")})]
        assert new.settings.excludes == ["one"] and new.settings.theme == "light" and new.settings.github_login == ""
        backup.restore(new, backup.load(file))  # Again: nothing doubles
        assert len(db.collections()) == 1 and len(db.projects()) == 3


def test_missing_projects_are_left_out(filled, inventory, tmp_path):
    file = tmp_path / "backup.json"
    backup.save(inventory, file)
    data = json.loads(file.read_text("utf-8"))
    for path in (str(tmp_path / "gone"), r"\\server\share\x", "//server/share/x"):
        data["projects"].append({"path": path, "favorite": True, "archived": False, "hidden": False, "manual": True})
        data["collections"][0]["projects"].append(path)
    file.write_text(json.dumps(data), "utf-8")
    result = backup.restore(inventory, backup.load(file))
    assert (result.projects, result.skipped) == (4, 3) and len(inventory.db.collections()[0].keys) == 1


@pytest.mark.parametrize("change", [
    lambda d: d.update(application="Other"), lambda d: d.update(format=99), lambda d: d.pop("projects"),
    lambda d: d["settings"].update(theme="pink"), lambda d: d["settings"].update(excludes="x"),
    lambda d: d["settings"].update(ollama_address="file:///etc"), lambda d: d["settings"].update(ai_provider=[]),
    lambda d: d["projects"].append({"path": 5}), lambda d: d["collections"].append({"name": " ", "projects": []}),
])
def test_wrong_backups_are_refused(filled, inventory, tmp_path, change):
    file = tmp_path / "backup.json"
    backup.save(inventory, file)
    data = json.loads(file.read_text("utf-8"))
    change(data)
    file.write_text(json.dumps(data), "utf-8")
    with pytest.raises(BackupError):
        backup.load(file)


def test_other_files_and_unknown_settings(inventory, tmp_path):
    file = tmp_path / "x.json"
    for content in (b"", b"\xff\xfe", b"[]", b"{}"):
        file.write_bytes(content)
        with pytest.raises(BackupError):
            backup.load(file)
    with pytest.raises(BackupError, match="could not be read"):
        backup.load(tmp_path / "none.json")
    backup.save(inventory, file)
    data = json.loads(file.read_text("utf-8"))
    data["settings"]["github_login"] = "someone"
    file.write_text(json.dumps(data), "utf-8")
    assert "github_login" not in backup.load(file).settings


def test_backup_in_the_window(qtbot, open_window, tree, tmp_path):  # noqa: F811
    window = open_window()
    project = window.inventory.register(str(tree({"a/go.mod": "module a"}) / "a"))
    window.db.set_favorite(project.key, True)
    file = tmp_path / "b.json"
    window.settings.backup_requested.emit(str(file))
    qtbot.waitUntil(lambda: window.worker is None)
    assert "Saved to" in window.question.text()
    window.db.set_favorite(project.key, False)
    window.inventory.settings.excludes = ["changed"]
    window.settings.restore_backup_requested.emit(str(file))
    press(window.question, QMessageBox.ButtonRole.RejectRole)
    assert window.inventory.settings.excludes == ["changed"]
    window.settings.restore_backup_requested.emit(str(file))
    press(window.question)
    qtbot.waitUntil(lambda: window.worker is None)
    assert window.db.project(project.key).favorite and "1 project." in window.question.text()
    kept = json.loads(next((Path(window.db.path).parent / "backups").glob("*.json")).read_text("utf-8"))
    assert kept["settings"]["excludes"] == ["changed"]


# --- Updates ---

@pytest.fixture
def releases():
    """A pretend GitHub that offers one release."""
    class Handler(BaseHTTPRequestHandler):
        content, status, redirect = b"installer" * 1000, 200, ""
        release: dict = {}

        def log_message(self, *_):
            pass

        def do_GET(self):  # noqa: N802
            if self.redirect and self.path.startswith("/files"):
                self.send_response(302)
                self.send_header("Location", self.redirect)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = self.content if self.path.startswith("/files") else json.dumps(self.release).encode()
            self.send_response(self.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.base = f"http://127.0.0.1:{server.server_port}"
    Handler.release = {"tag_name": "v99.1.0", "body": "New", "assets": [
        {"name": "RepoBridge-99.1.0-setup.exe", "browser_download_url": Handler.base + "/files/setup.exe",
         "size": len(Handler.content), "digest": "sha256:" + hashlib.sha256(Handler.content).hexdigest()}]}
    yield Handler
    server.shutdown()
    server.server_close()


def test_versions_are_compared_as_numbers():
    assert updates.Release("99.0.0").is_newer
    assert updates._numbers("3.10.0") > updates._numbers("3.9.9")
    assert not updates.Release(updates.__version__).is_newer and not updates.Release("1.0.0").is_newer


def test_update_is_downloaded_and_checked(releases, tmp_path):
    (tmp_path / "RepoBridge-2.0.0-setup.exe").write_text("old")
    release = updates.latest(releases.base)
    seen = []
    file = updates.download(release, tmp_path, lambda _t, p: seen.append(p), source=releases.base)
    assert file.read_bytes() == releases.content and seen[-1] == 100
    assert os.listdir(tmp_path) == ["RepoBridge-99.1.0-setup.exe"]


def test_bad_downloads_are_never_kept(releases, tmp_path):
    release = updates.latest(releases.base)

    def refused(match, changed=release, source=releases.base, **options):
        with pytest.raises(updates.AppError, match=match):
            updates.download(changed, tmp_path, source=source, **options)
        assert os.listdir(tmp_path) == []

    good = releases.content
    for content in (b"X" + good[1:], good + b"more", good[:-1]):
        releases.content = content
        refused("damaged")
    releases.content = good
    refused("no installer", source=updates._DOWNLOADS)  # Not from this repository
    refused("no installer", updates.Release("99.1.0", "", release.installer_url, release.size, ""))
    with pytest.raises(Cancelled):
        updates.download(release, tmp_path, cancelled=lambda: True, source=releases.base)
    releases.redirect = "https://example.com/setup.exe"
    refused("unexpected address")


def test_answers_of_github(releases):
    releases.release = {"tag_name": "nightly", "assets": []}
    with pytest.raises(updates.UpdateError, match="does not understand"):
        updates.latest(releases.base)
    releases.status = 404
    assert updates.latest(releases.base) is None
    releases.status = 403
    with pytest.raises(updates.UpdateError, match="no more requests"):
        updates.latest(releases.base)
    with pytest.raises(updates.UpdateError, match="could not be reached"):
        updates.latest("http://127.0.0.1:9")


def test_update_in_the_window(qtbot, open_window, releases, tray, monkeypatch):  # noqa: F811
    window = open_window()
    latest, download = updates.latest, updates.download
    monkeypatch.setattr(updates, "latest", lambda: latest(releases.base))
    monkeypatch.setattr(updates, "download", lambda *a: download(*a, source=releases.base))
    monkeypatch.setattr(updates, "is_installed", lambda: True)
    page = window.settings
    page.check_button.click()
    qtbot.waitUntil(lambda: window.update_check is None)
    assert "99.1.0 is available" in page.update_note.text() and not page.install_button.isHidden()
    page.install_button.click()
    qtbot.waitUntil(lambda: window.worker is None)
    assert window.installer is None
    press(window.question)
    assert window.installer.read_bytes() == releases.content and tray[1]


def test_daily_check_only_when_turned_on(qtbot, open_window, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(updates, "latest", lambda: asked.append(True))
    window = open_window()
    window._daily_check()
    assert window.update_check is None
    window.settings.daily.click()
    window._daily_check()
    qtbot.waitUntil(lambda: window.update_check is None)
    window._daily_check()
    assert asked == [True] and abs(time.time() - window.inventory.settings.last_update_check) < 60
