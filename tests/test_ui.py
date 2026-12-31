"""Drives the real window through the Version 1.0 workflow, without a display."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from repobridge import paths
from repobridge.database import Database
from repobridge.models import Status
from repobridge.ui import main_window, table, theme
from repobridge.ui.main_window import MainWindow
from repobridge.ui.widgets import format_size


@pytest.fixture
def open_window(qtbot, qapp):
    theme.apply(qapp)
    opened = []

    def make() -> MainWindow:
        window = MainWindow(Database(paths.database_path()))
        opened.append(window)
        qtbot.addWidget(window)
        window.show()
        return window

    yield make
    for window in opened:
        window.close()
        window.db.close()


def scan(qtbot, window):
    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.worker is None, timeout=20_000)


def rows(window):
    proxy = window.projects.proxy
    return [proxy.index(r, 0).data() for r in range(proxy.rowCount())]


@pytest.fixture
def sample(tree):
    return tree({
        "web/package.json": json.dumps({"name": "storefront", "dependencies": {"next": "15"},
                                        "devDependencies": {"typescript": "5"}}),
        "web/node_modules/dep/package.json": '{"name": "dep"}',
        "api/pyproject.toml": '[project]\nname = "orders-api"\ndependencies = ["fastapi"]',
        "board/board.kicad_pro": "{}",
    })


def test_full_workflow_and_restart(qtbot, open_window, sample):
    """Select folder, scan, detect, display, save, restart, restore."""
    window = open_window()
    assert window.projects.model.rowCount() == 0
    window.discover.add_folder(str(sample))
    scan(qtbot, window)
    assert sorted(rows(window)) == ["board", "orders-api", "storefront"]
    found = {p.name: p for p in window.projects.model.projects}
    assert Path(found["storefront"].path) == sample / "web"
    assert (found["storefront"].language, found["storefront"].framework) == ("TypeScript", "Next.js")
    assert found["board"].kind == "KiCad PCB"
    assert "3 projects found" in window.discover.message.text()
    before = window.projects.model.projects
    if folder := os.environ.get("REPOBRIDGE_SCREENSHOTS"):  # Used by CI to show the real Windows look
        window._show_project(found["storefront"].key)
        qtbot.wait(500)
        window.grab().save(os.path.join(folder, f"projects-{sys.platform}.png"))
    window.close()
    window.db.close()

    restarted = open_window()
    assert restarted.projects.model.projects == before
    assert restarted.discover.selected_folders() == [str(sample)]
    assert restarted.dashboard.values[table.ANY].text() == "3"


def test_inventory_is_readable_from_another_process(qtbot, open_window, sample):
    window = open_window()
    window.discover.add_folder(str(sample))
    scan(qtbot, window)
    code = ("from repobridge import paths; from repobridge.database import Database\n"
            "print(sorted(p.name for p in Database(paths.database_path()).projects()))")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parent.parent / "src")}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "['board', 'orders-api', 'storefront']"


def test_search_filters_and_details(qtbot, open_window, sample):
    window = open_window()
    window.discover.add_folder(str(sample))
    scan(qtbot, window)
    page = window.projects
    page.search.setText("FASTAPI orders")
    assert rows(window) == ["orders-api"]
    page.search.setText("no such thing")
    assert rows(window) == [] and page.count.text() == "0 of 3"
    page.clear_filters()
    page.language.setCurrentText("TypeScript")
    assert rows(window) == ["storefront"]
    page.view.selectRow(0)
    assert page.details.project.name == "storefront" and page.details.isVisibleTo(page)
    page.show_status(Status.UP_TO_DATE.value)
    assert rows(window) == []
    page.show_status(Status.LOCAL_ONLY.value)
    assert len(rows(window)) == 3


def test_sorting_uses_values_not_text(qtbot, open_window, tree):
    root = tree({"small/go.mod": "x" * 900, "large/go.mod": "x" * 20_000})
    window = open_window()
    window.discover.add_folder(str(root))
    scan(qtbot, window)
    window.projects.view.sortByColumn(table.SIZE, Qt.SortOrder.DescendingOrder)
    assert rows(window) == ["large", "small"]


def test_dashboard_tile_opens_filtered_list(qtbot, open_window, sample):
    window = open_window()
    window.discover.add_folder(str(sample))
    scan(qtbot, window)
    window.dashboard.filter_requested.emit(table.ON_GITHUB)
    assert window.pages.currentIndex() == main_window.PROJECTS
    assert window.projects.status.currentText() == table.ON_GITHUB and rows(window) == []


def test_scan_without_folders_guides_the_user(qtbot, open_window):
    window = open_window()
    qtbot.mouseClick(window.scan_button, Qt.MouseButton.LeftButton)
    assert window.worker is None and window.pages.currentIndex() == main_window.DISCOVER


def test_cancel_button(qtbot, open_window, tree):
    window = open_window()
    window.discover.add_folder(str(tree({f"p{i}/go.mod": "module p" for i in range(300)})))
    window.start_scan()
    window.discover.cancel_button.click()
    qtbot.waitUntil(lambda: window.worker is None, timeout=20_000)
    assert "cancelled" in window.discover.message.text()
    assert window.scan_button.isEnabled()


def test_closing_during_a_scan_saves_results(qtbot, open_window, tree):
    window = open_window()
    window.discover.add_folder(str(tree({f"p{i}/go.mod": "module p" for i in range(300)})))
    window.start_scan()
    window.close()
    assert window.worker is None
    assert "Scan" in window.db.activity()[0].message


def test_register_hide_and_restore(qtbot, open_window, tree):
    root = tree({"notes/a.txt": "1"})
    window = open_window()
    window.discover.register_requested.emit(str(root / "notes"))
    qtbot.waitUntil(lambda: window.worker is None, timeout=20_000)
    assert rows(window) == ["notes"]
    window.projects.details.fill_menu()
    next(a for a in window.projects.details.menu.actions() if a.text() == "Hide").trigger()
    assert window.projects.model.rowCount() == 0
    window.settings.hidden.item(0).setSelected(True)
    window.settings._restore.click()
    assert rows(window) == ["notes"]


def test_refresh_updates_details(qtbot, open_window, sample):
    window = open_window()
    window.discover.add_folder(str(sample))
    scan(qtbot, window)
    window._show_project(next(p.key for p in window.projects.model.projects if p.name == "orders-api"))
    (sample / "api/pyproject.toml").write_text('[project]\nname = "renamed"')
    window.projects.details._refresh.click()
    qtbot.waitUntil(lambda: window.worker is None, timeout=20_000)
    assert window.projects.details.project.name == "renamed"


def test_failure_in_background_is_shown(qtbot, open_window, sample, monkeypatch):
    shown = []
    monkeypatch.setattr(main_window, "show_error", lambda _parent, _title, text: shown.append(text))
    window = open_window()
    window.register(str(sample / "missing"))
    qtbot.waitUntil(lambda: bool(shown), timeout=20_000)
    assert "does not exist" in shown[0] and window.scan_button.isEnabled()


def test_removed_folder_and_settings_persist(open_window, sample):
    window = open_window()
    window.discover.add_folder(str(sample))
    window.discover.folders.item(window.discover.folders.count() - 1).setSelected(True)
    window.discover.remove_button.click()
    assert window.discover.selected_folders() == []
    window.settings.excludes.setPlainText("one\n\n two \none")
    window.settings.save()
    assert window.inventory.settings.excludes == ["one", "two"]


@pytest.mark.parametrize("size, text", [(0, "0 B"), (1023, "1023 B"), (1536, "1.5 KB"),
                                        (250 * 1024**2, "250 MB"), (3 * 1024**4, "3.0 TB")])
def test_format_size(size, text):
    assert format_size(size) == text
