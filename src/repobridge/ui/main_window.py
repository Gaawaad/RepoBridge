"""Window frame, navigation, and the link between pages and background work."""

from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QSize
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..database import Database
from ..github import Account, auth
from ..inventory import Inventory, ScanSummary
from . import theme
from .github_page import GitHubPage
from .pages import ActivityPage, DashboardPage, DiscoverPage, ProjectsPage, SettingsPage
from .publish import PublishDialog
from .widgets import button, label, show_error
from .workers import ActionWorker, ScanWorker, Worker

DASHBOARD, DISCOVER, PROJECTS, GITHUB, ACTIVITY, SETTINGS = range(6)


class MainWindow(QMainWindow):
    def __init__(self, database: Database):
        super().__init__()
        self.db = database
        self.inventory = Inventory(database)
        self.worker: Worker | None = None
        self.account: Account | None = None  # Kept in memory only
        self.dialog: PublishDialog | None = None
        self.setWindowTitle("RepoBridge")
        self.setMinimumSize(980, 620)
        self.resize(1320, 820)
        geometry = database.get_setting("window_geometry")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))

        settings = self.inventory.settings
        self.dashboard = DashboardPage()
        self.discover = DiscoverPage(settings)
        self.projects = ProjectsPage()
        self.github = GitHubPage()
        self.activity = ActivityPage()
        self.settings = SettingsPage(settings, os.path.dirname(os.path.abspath(database.path)))
        self.pages = QStackedWidget()
        for page in (self.dashboard, self.discover, self.projects, self.github, self.activity, self.settings):
            self.pages.addWidget(page)

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._sidebar())
        row.addWidget(self.pages, 1)
        self.setCentralWidget(central)

        self.dashboard.filter_requested.connect(self._show_filtered)
        self.dashboard.project_requested.connect(self._show_project)
        self.dashboard.discover_requested.connect(lambda: self.go_to(DISCOVER))
        self.projects.discover_requested.connect(lambda: self.go_to(DISCOVER))
        self.discover.scan_requested.connect(self.start_scan)
        self.discover.cancel_requested.connect(self.cancel)
        self.discover.register_requested.connect(self.register)
        self.projects.details.refresh_requested.connect(self.refresh)
        self.projects.details.hide_requested.connect(self._hide_project)
        self.projects.details.publish_requested.connect(self.publish)
        self.projects.details.last_publication = lambda key: next(iter(self.db.publications(key, 1)), None)
        self.github.sign_in_requested.connect(self.sign_in)
        self.github.token_submitted.connect(self.use_token)
        self.github.disconnect_requested.connect(self.disconnect_account)
        self.github.cancel_requested.connect(self.cancel)
        self.settings.restore_requested.connect(self._unhide_project)
        self.github.show_account(settings.github_login)
        self.reload()
        self.go_to(DASHBOARD)

    def _sidebar(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("sidebar")
        frame.setFixedWidth(212)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 18, 12, 14)
        layout.setSpacing(4)
        brand = QHBoxLayout()
        mark = label()
        mark.setPixmap(theme.icon("app", theme.ACCENT, 24).pixmap(24, 24))
        brand.addWidget(mark)
        brand.addWidget(label("RepoBridge", "brand"), 1)
        layout.addLayout(brand)
        layout.addSpacing(14)
        self.scan_button = button("Scan Projects", self.start_scan, primary=True)
        layout.addWidget(self.scan_button)
        layout.addSpacing(10)
        self.nav = QButtonGroup(self)
        for index, (text, symbol) in enumerate((
                ("Dashboard", "dashboard"), ("Discover Projects", "discover"), ("All Projects", "projects"),
                ("GitHub", "github"),
                ("Activity", "activity"), ("Settings", "settings"))):
            item = QPushButton(theme.icon(symbol), "  " + text)
            item.setObjectName("nav")
            item.setIconSize(QSize(18, 18))
            item.setCheckable(True)
            self.nav.addButton(item, index)
            layout.addWidget(item)
        self.nav.idClicked.connect(self.go_to)
        layout.addStretch()
        layout.addWidget(label(f"Version {__version__}", "muted"))
        return frame

    # --- Navigation and data --------------------------------------------------------------

    def go_to(self, index: int) -> None:
        self.nav.button(index).setChecked(True)
        self.pages.setCurrentIndex(index)

    def _show_filtered(self, choice: str) -> None:
        self.projects.show_status(choice)
        self.go_to(PROJECTS)

    def _show_project(self, key: str) -> None:
        self.projects.show_project(key)
        self.go_to(PROJECTS)

    def reload(self) -> None:
        """Show what is stored, so the screen always equals the saved inventory."""
        projects, activity = self.db.projects(), self.db.activity()
        self.dashboard.update_data(projects, activity)
        self.projects.update_data(projects)
        self.activity.update_data(activity)
        self.github.update_data(self.db.publications())
        self.settings.update_data(self.db.projects(ignored=True))

    # --- Actions --------------------------------------------------------------------------

    def start_scan(self) -> None:
        folders = self.discover.selected_folders()
        self.go_to(DISCOVER)
        if self.worker or not folders:
            return
        worker = ScanWorker(self.db.path, folders, self)
        worker.walking.connect(self.discover.show_walking)
        worker.checking_git.connect(self.discover.show_git)
        self._start(worker, self._on_scanned, "Starting scan…")

    def register(self, path: str) -> None:
        def done(project) -> None:
            self.discover.show_result(f"Registered {project.name}")
            self._show_project(project.key)

        self._start(ActionWorker(self.db.path, lambda inv, cancelled: inv.register(path, cancelled), self),
                    done, "Reading the folder…")

    def refresh(self, key: str) -> None:
        self._start(ActionWorker(self.db.path, lambda inv, cancelled: inv.refresh(key, cancelled), self),
                    lambda project: self.discover.show_result(f"Refreshed {project.name}"),
                    "Refreshing the project…")

    # --- GitHub ---------------------------------------------------------------------------

    def _connected(self, account: Account) -> None:
        self.account = account
        self.inventory.settings.github_login = account.login
        self.github.show_account(account.login, "" if account.stored else
                                 "Git has no safe place to keep this token, so it is forgotten when RepoBridge "
                                 "closes.")

    def _not_connected(self, error: str) -> None:
        self.account = None
        self.github.show_account(self.inventory.settings.github_login, error)
        self.go_to(GITHUB)

    def sign_in(self) -> None:
        self._start(ActionWorker(self.db.path, lambda _inv, cancelled: auth.connect(True, "", cancelled), self),
                    self._connected, "Finish signing in, in the window or browser page that opened.",
                    self._not_connected)

    def use_token(self, token: str) -> None:
        self._start(ActionWorker(self.db.path, lambda _inv, _cancelled: auth.use_token(token), self),
                    self._connected, "Checking the token with GitHub…", self._not_connected)

    def disconnect_account(self, sign_out_git: bool) -> None:
        account, login = self.account, self.inventory.settings.github_login

        def action(_inventory, _cancelled) -> None:
            current = account
            if sign_out_git and current is None:
                current = auth.connect(False, login)
            auth.disconnect(current, sign_out_git)

        def done(_result) -> None:
            self.account = None
            self.inventory.settings.github_login = ""
            self.github.show_account("")

        self._start(ActionWorker(self.db.path, action, self), done, "Disconnecting…", self._not_connected)

    def publish(self, key: str) -> None:
        login = self.inventory.settings.github_login
        if self.account:
            self._open_publish(key)
        elif not login:
            self.github.show_account("", "Connect to GitHub first, then publish your project.")
            self.go_to(GITHUB)
        else:
            def connected(account: Account) -> None:
                self._connected(account)
                self._open_publish(key)

            def failed(error: str) -> None:
                self.inventory.settings.github_login = ""
                self._not_connected(error)

            self._start(ActionWorker(self.db.path, lambda _inv, cancelled: auth.connect(False, login, cancelled),
                                     self), connected, "Checking your GitHub sign-in…", failed)

    def _open_publish(self, key: str) -> None:
        project = self.db.project(key)
        if project is None or self.dialog:
            return
        self.dialog = PublishDialog(project, self.db.path, self.account, self)

        def finished(_code: int) -> None:
            self.dialog.deleteLater()
            self.dialog = None
            self.reload()

        self.dialog.finished.connect(finished)
        self.dialog.open()

    def cancel(self) -> None:
        if self.worker:
            self.worker.cancel()

    def _hide_project(self, key: str) -> None:
        self.inventory.hide(key)
        self.reload()

    def _unhide_project(self, key: str) -> None:
        self.inventory.unhide(key)
        self.reload()

    # --- Background work ------------------------------------------------------------------

    def _start(self, worker: Worker, on_done, message: str, on_failed=None) -> None:
        if self.worker:
            return
        self.worker = worker
        self._set_busy(True, message)

        def completed(result) -> None:
            self._finish()
            on_done(result)

        def failed(error: str) -> None:
            self._finish()
            if on_failed:
                on_failed(error)
                return
            self.discover.show_result(error)
            show_error(self, "RepoBridge", error)

        worker.completed.connect(completed)
        worker.failed.connect(failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _finish(self) -> None:
        self.worker = None
        self._set_busy(False)
        self.reload()

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.scan_button.setEnabled(not busy)
        self.discover.set_busy(busy, message)
        self.projects.details.set_busy(busy)
        self.github.set_busy(busy, message)

    def _on_scanned(self, summary: ScanSummary) -> None:
        self.discover.show_result(summary.describe(), summary)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self.worker:
            worker = self.worker
            worker.completed.disconnect()
            worker.failed.disconnect()
            worker.cancel()
            self.hide()
            worker.wait()  # What was found so far is saved before leaving
            self.worker = None
        self.db.set_setting("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        event.accept()
