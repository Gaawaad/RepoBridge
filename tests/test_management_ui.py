"""The screens for organizing, storage, duplicates, export and cloning."""

import json
import os

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox
from test_sync_ui import ACCOUNT, root, window  # noqa: F401 (fixtures)

from repobridge.github import GitHubClient
from repobridge.ui import main_window, table
from repobridge.ui.main_window import GITHUB, PROJECTS, STORAGE
from repobridge.ui.repositories import CloneDialog


@pytest.fixture
def three(window, tree):  # noqa: F811
    folder = tree({"a/go.mod": "module a", "b/go.mod": "module b", "b/node_modules/x.js": "x" * 5000,
                   "copy/go.mod": "module a"})
    window.inventory.scan([str(folder)])
    window.reload()
    window.go_to(PROJECTS)
    return {os.path.basename(p.path): p.key for p in window.db.projects()}


def names(window):  # noqa: F811
    return sorted(os.path.basename(p.path) for p in window.projects.shown())


def choose(window, text):  # noqa: F811
    window.projects.details.fill_menu()
    next(a for a in window.projects.details.menu.actions() if a.text() == text).trigger()


def idle(qtbot, window):  # noqa: F811
    qtbot.waitUntil(lambda: window.worker is None, timeout=20_000)


def test_favorite_archive_and_groups(window, three):  # noqa: F811
    page = window.projects
    page.show_project(three["a"])
    page.details.favorite.click()
    assert "★ a" in [page.proxy.index(r, 0).data() for r in range(3)]
    page.group.setCurrentText(table.FAVORITES)
    assert names(window) == ["a"] and page.count.text() == "1 of 1"
    page.show_project(three["b"])
    choose(window, "Archive")
    assert names(window) == ["a", "copy"] and window.dashboard.values[table.ANY].text() == "2"
    window._show_project(three["b"])
    assert page.group.currentText() == table.ARCHIVED and page.details.project.name == "b"
    choose(window, "Take out of the archive")
    page.clear_filters()
    assert names(window) == ["a", "b", "copy"]


def test_collections(window, three):  # noqa: F811
    page = window.projects
    page.show_project(three["a"])
    choose(window, "New collection…")
    window.question.setTextValue("R&D")
    window.question.accept()
    page.group.setCurrentText("R&D")
    assert names(window) == ["a"]
    page.show_project(three["b"])
    choose(window, "R&&D")
    page.group.setCurrentText("R&D")
    assert names(window) == ["a", "b"]
    page.collection_menu.actions()[1].trigger()
    window.question.setTextValue("Research")
    window.question.accept()
    assert page.group.currentText() == "Research" and names(window) == ["a", "b"]
    page.collection_menu.actions()[2].trigger()
    box = window.question
    next(b for b in box.buttons() if box.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole).click()
    assert window.db.collections() == [] and page.group.currentText() == table.ACTIVE
    assert not page.collection_menu.actions()[2].isEnabled() and len(names(window)) == 3


def test_export_saves_what_is_shown(qtbot, window, three, tmp_path, monkeypatch):  # noqa: F811
    target = tmp_path / "out"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a: (str(target), "JSON (*.json)"))
    window.projects.search.setText("copy")
    window.projects.export_button.click()
    idle(qtbot, window)
    data = json.loads((tmp_path / "out.json").read_text("utf-8"))
    assert [os.path.basename(p["path"]) for p in data["projects"]] == ["copy"]
    assert "1 project " in window.question.text()
    window.question.close()


def test_storage_page(qtbot, window, three):  # noqa: F811
    page = window.storage
    window.go_to(STORAGE)
    assert page.usage_stack.currentIndex() == 0
    page.measure_requested.emit()
    assert not page.progress.isHidden()
    idle(qtbot, window)
    assert page.usage_stack.currentIndex() == 1 and page.progress.isHidden()
    assert page.totals["generated"].text() == "4.9 KB" and page.totals["source"].text() == "24 B"
    first = page.usage.topLevelItem(0)
    assert first.text(0) == "b" and first.child(0).text(0) == "node_modules"
    page.usage.setCurrentItem(first)
    page.grab()  # Paints the bars
    page.usage_show.click()
    assert window.pages.currentIndex() == PROJECTS and window.projects.details.project.key == three["b"]


def test_duplicates_page(qtbot, window, three):  # noqa: F811
    page = window.storage
    page.duplicates_requested.emit()
    idle(qtbot, window)
    group = page.duplicates.topLevelItem(0)
    assert page.duplicates.topLevelItemCount() == 1 and group.text(0) == "Identical files (2 projects)"
    page.duplicates.setCurrentItem(group)
    assert not page.copy_archive.isEnabled()
    key = group.child(1).data(0, Qt.ItemDataRole.UserRole)
    page.duplicates.setCurrentItem(group.child(1))
    page.copy_archive.click()
    assert window.db.project(key).archived and page.copy_archive.text() == "Take out of the archive"
    window._hide_project(key)
    assert page.duplicates_stack.currentIndex() == 1


def test_repositories_and_clone(qtbot, window, root, github, git, tmp_path, monkeypatch):  # noqa: F811
    original = main_window.Inventory.clone
    monkeypatch.setattr(main_window.Inventory, "clone", lambda self, *a, **k: original(
        self, *a, client=GitHubClient(ACCOUNT.token, github.base), url_for=github.url, protocol="http", **k))
    github.add("team/tools", private=False, pushed_at="2026-12-01T10:00:00Z", size=10)
    work = tmp_path / "seed"
    work.mkdir()
    git(work, "init")
    (work / "go.mod").write_text("module tools")
    git(work, "add", ".")
    git(work, "commit", "-m", "x")
    git(work, "push", str(github.path("team/tools")), "HEAD:main")
    window.go_to(GITHUB)
    tab = window.github.repositories
    tab.load_requested.emit()
    idle(qtbot, window)
    assert tab.count.text() == "2 of 2"
    tab.filter.setCurrentText("On this PC")
    assert [tab.list.topLevelItem(0).text(i) for i in (0, 1)] == ["me/p", "Private"] and tab.count.text() == "1 of 2"
    tab.filter.setCurrentText("Not on this PC")
    tab.list.setCurrentItem(tab.list.topLevelItem(0))
    assert not tab.show_button.isEnabled()
    tab.clone_button.click()
    dialog = window.dialog
    assert isinstance(dialog, CloneDialog) and dialog.name.text() == "tools"
    dialog.folder.setText(str(tmp_path / "missing"))
    assert not dialog.clone_button.isEnabled() and "exists" in dialog.hint.text()
    dialog.folder.setText(str(tmp_path))
    dialog.clone_button.click()
    qtbot.waitUntil(lambda: window.dialog is None, timeout=20_000)
    assert os.path.isfile(tmp_path / "tools/go.mod")
    assert window.pages.currentIndex() == PROJECTS and window.projects.details.project.name == "tools"
    tab.filter.setCurrentText("On this PC")
    assert tab.count.text() == "2 of 2"


def test_clone_by_address_and_failure(qtbot, window, github, tmp_path, monkeypatch):  # noqa: F811
    original = main_window.Inventory.clone
    monkeypatch.setattr(main_window.Inventory, "clone", lambda self, *a, **k: original(
        self, *a, client=GitHubClient(ACCOUNT.token, github.base), url_for=github.url, protocol="http", **k))
    window.clone("")
    dialog = window.dialog
    assert not dialog.clone_button.isEnabled()
    dialog.address.setText("https://github.com/me/nothing-here")
    dialog.folder.setText(str(tmp_path))
    assert dialog.name.text() == "nothing-here"
    dialog.clone_button.click()
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=20_000)
    assert dialog.pages.currentIndex() == 1 and dialog.problem.text()
    dialog.back_button.click()
    assert dialog.clone_button.isVisible()
    dialog.close_button.click()
    assert window.dialog is None


def test_cloning_needs_a_sign_in(window):  # noqa: F811
    window.account = None
    window.inventory.settings.github_login = ""
    window.clone("me/x")
    assert window.dialog is None and window.pages.currentIndex() == GITHUB
