"""Window frame, navigation, and the link between pages and background work."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, autostart, backup, syncing, updates
from ..ai.tasks import TASKS
from ..database import Database
from ..errors import AppError
from ..github import Account, GitHubClient, auth
from ..inventory import Inventory, ScanSummary
from . import theme
from .ask_dialog import AskDialog
from .assistant_page import AISettingsDialog, AssistantPage
from .github_page import GitHubPage
from .pages import ActivityPage, DashboardPage, DiscoverPage, ProjectsPage
from .publish import PublishDialog
from .repositories import CloneDialog
from .settings_page import SettingsPage
from .storage_page import StoragePage
from .sync_dialog import SyncDialog
from .sync_page import SyncPage, approval_box
from .widgets import button, label, show_error
from .workers import ActionWorker, ScanWorker, TaskWorker, Worker

DASHBOARD, DISCOVER, PROJECTS, GITHUB, SYNC, ASSISTANT, STORAGE, ACTIVITY, SETTINGS = range(9)

TICK = 60_000  # Milliseconds between looks at the synchronization schedule
SIGN_IN_RETRY = 15 * 60  # Seconds


class MainWindow(QMainWindow):
    def __init__(self, database: Database):
        super().__init__()
        self.db = database
        self.inventory = Inventory(database)
        self.worker: Worker | None = None
        self.account: Account | None = None  # Kept in memory only
        self.dialog: PublishDialog | SyncDialog | AskDialog | AISettingsDialog | CloneDialog | None = None
        self.background: TaskWorker | None = None  # Scheduled and automatic synchronization
        self.reader: ActionWorker | None = None  # Commit history
        self._wanted_history = ""
        self._sign_in_retry = 0.0
        self.update_check: ActionWorker | None = None
        self.release: updates.Release | None = None
        self.installer: Path | None = None  # Started when everything else has ended
        self._leaving = False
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
        self.sync = SyncPage()
        self.assistant = AssistantPage()
        self.storage = StoragePage()
        self.activity = ActivityPage()
        self.settings = SettingsPage(settings, os.path.dirname(os.path.abspath(database.path)))
        self.pages = QStackedWidget()
        for page in (self.dashboard, self.discover, self.projects, self.github, self.sync, self.assistant,
                     self.storage, self.activity, self.settings):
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
        self.projects.details.sync_requested.connect(self.synchronize)
        self.projects.details.last_publication = lambda key: next(iter(self.db.publications(key, 1)), None)
        self.github.sign_in_requested.connect(self.sign_in)
        self.github.token_submitted.connect(self.use_token)
        self.github.disconnect_requested.connect(self.disconnect_account)
        self.github.cancel_requested.connect(self.cancel)
        self.sync.sync_requested.connect(self.synchronize)
        self.sync.check_requested.connect(self.check_for_changes)
        self.sync.cancel_requested.connect(self.cancel)
        self.sync.mode_requested.connect(self.set_sync_mode)
        self.sync.history_requested.connect(self._read_history)
        self.sync.projects_requested.connect(lambda: self.go_to(PROJECTS))
        self.assistant.settings_requested.connect(self.open_ai_settings)
        self.assistant.task_requested.connect(self.ask_assistant)
        self.assistant.draft_requested.connect(self._open_draft)
        self.assistant.clear_requested.connect(self._clear_drafts)
        self.assistant.projects_requested.connect(lambda: self.go_to(DISCOVER))
        self.projects.details.favorite_requested.connect(self._set_favorite)
        self.projects.details.archive_requested.connect(self._set_archived)
        self.projects.details.collection_requested.connect(self._set_in_collection)
        self.projects.details.new_collection_requested.connect(self._new_collection)
        self.projects.collection_requested.connect(self._edit_collection)
        self.projects.export_requested.connect(self.export)
        self.github.repositories.load_requested.connect(self.load_repositories)
        self.github.repositories.clone_requested.connect(self.clone)
        self.github.repositories.project_requested.connect(self._show_project)
        self.storage.measure_requested.connect(self.measure_storage)
        self.storage.duplicates_requested.connect(self.find_duplicates)
        self.storage.cancel_requested.connect(self.cancel)
        self.storage.project_requested.connect(self._show_project)
        self.storage.archive_requested.connect(self._set_archived)
        self.settings.restore_requested.connect(self._unhide_project)
        self.settings.theme_requested.connect(self.set_theme)
        self.settings.tray_requested.connect(self.set_tray)
        self.settings.autostart_requested.connect(self.set_autostart)
        self.settings.update_check_requested.connect(self.check_for_update)
        self.settings.install_requested.connect(self.install_update)
        self.settings.backup_requested.connect(self.save_backup)
        self.settings.restore_backup_requested.connect(self.ask_restore)
        self.github.show_account(settings.github_login)
        self._make_tray()
        self._show_settings()
        application = QApplication.instance()
        application.styleHints().colorSchemeChanged.connect(self._on_system_colours)
        application.commitDataRequest.connect(self._on_session_end)
        self.reload()
        self.go_to(DASHBOARD)
        self.timer = QTimer(self, interval=TICK)
        self.timer.timeout.connect(self.run_due)
        self.timer.timeout.connect(self._daily_check)
        self.timer.start()

    def _sidebar(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("sidebar")
        frame.setFixedWidth(212)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 18, 12, 14)
        layout.setSpacing(4)
        brand = QHBoxLayout()
        self._mark = label()
        brand.addWidget(self._mark)
        brand.addWidget(label("RepoBridge", "brand"), 1)
        layout.addLayout(brand)
        layout.addSpacing(14)
        self.scan_button = button("Scan Projects", self.start_scan, primary=True)
        layout.addWidget(self.scan_button)
        layout.addSpacing(10)
        self.nav = QButtonGroup(self)
        self._symbols: list[str] = []
        for index, (text, symbol) in enumerate((
                ("Dashboard", "dashboard"), ("Discover Projects", "discover"), ("All Projects", "projects"),
                ("GitHub", "github"), ("Synchronization", "sync"), ("AI Assistant", "assistant"),
                ("Storage", "storage"), ("Activity", "activity"), ("Settings", "settings"))):
            item = QPushButton("  " + text)
            self._symbols.append(symbol)
            item.setObjectName("nav")
            item.setIconSize(QSize(18, 18))
            item.setCheckable(True)
            self.nav.addButton(item, index)
            layout.addWidget(item)
        self.nav.idClicked.connect(self.go_to)
        layout.addStretch()
        layout.addWidget(label(f"Version {__version__}", "muted"))
        self._draw_icons()
        return frame

    def _draw_icons(self) -> None:
        self._mark.setPixmap(theme.icon("app", theme.ACCENT, 24).pixmap(24, 24))
        for index, symbol in enumerate(self._symbols):
            self.nav.button(index).setIcon(theme.icon(symbol))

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
        self.projects.update_data(projects, self.db.collections())
        self.github.repositories.update_data(projects)
        self.storage.update_data(projects, self.db.usage())
        self.activity.update_data(activity)
        self.github.update_data(self.db.publications())
        active = [p for p in projects if not p.archived]
        self.sync.update_data(active, self.db.sync_rules(), self.db.sync_runs(limit=1000))
        self.assistant.update_data(active, self.inventory.ai_connection(), self.db.drafts())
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
            self.github.repositories.show_repositories(None)

        self._start(ActionWorker(self.db.path, action, self), done, "Disconnecting…", self._not_connected)

    def publish(self, key: str) -> None:
        self._with_account(lambda: self._open_publish(key))

    def _with_account(self, then) -> None:
        """Continue once there is a usable sign-in, or lead to the GitHub page."""
        login = self.inventory.settings.github_login
        if self.account:
            then()
        elif not login:
            self.github.show_account("", "Connect to GitHub first, then try again.")
            self.go_to(GITHUB)
        else:
            def connected(account: Account) -> None:
                self._connected(account)
                then()

            def failed(error: str) -> None:
                if "could not be reached" in error:
                    show_error(self, "RepoBridge", error)
                    return
                self.inventory.settings.github_login = ""
                self._not_connected(error)

            self._start(ActionWorker(self.db.path, lambda _inv, cancelled: auth.connect(False, login, cancelled),
                                     self), connected, "Checking your GitHub sign-in…", failed)

    def _open_publish(self, key: str) -> None:
        self._open(PublishDialog, key)

    def _open(self, kind: type[PublishDialog] | type[SyncDialog], key: str) -> None:
        project = self.db.project(key)
        if project is None or self.dialog:
            return
        if self.background:
            self.background.cancel()  # What the user does now comes first
        self._open_dialog(kind(project, self.db.path, self.account, self))

    def _open_dialog(self, dialog) -> None:
        self.dialog = dialog

        def finished(_code: int) -> None:
            self.dialog.deleteLater()
            self.dialog = None
            self.reload()

        self.dialog.finished.connect(finished)
        self.dialog.open()

    def load_repositories(self) -> None:
        def start() -> None:
            token = self.account.token
            self._start(ActionWorker(self.db.path, lambda _inv, _cancelled: GitHubClient(token).all_repositories(),
                                     self), self.github.repositories.show_repositories, "Reading your repositories…")

        self._with_account(start)

    def clone(self, slug: str) -> None:
        def start() -> None:
            if self.dialog:
                return
            existing = next((p.path for p in self.db.projects()
                             if slug and p.git.github_slug.lower() == slug.lower() and not p.missing), "")
            dialog = CloneDialog(slug, self.inventory.settings.clone_folder, self.db.collections(), existing,
                                 self.db.path, self.account, self)

            def cloned(key: str) -> None:
                self.reload()
                self._show_project(key)

            dialog.cloned.connect(cloned)
            self._open_dialog(dialog)

        self._with_account(start)

    # --- Organizing -----------------------------------------------------------------------

    def _set_favorite(self, key: str, favorite: bool) -> None:
        self.db.set_favorite(key, favorite)
        self.reload()

    def _set_archived(self, key: str, archived: bool) -> None:
        if project := self.db.project(key):
            self.inventory.set_archived(project, archived)
        self.reload()

    def _set_in_collection(self, collection_id: int, key: str, member: bool) -> None:
        self.db.set_in_collection(collection_id, key, member)
        self.reload()

    def _new_collection(self, key: str) -> None:
        def save(name: str) -> None:
            self.db.set_in_collection(self.db.save_collection(name), key, True)

        self._ask_name("New collection", "", save)

    def _edit_collection(self, what: str, collection_id: int) -> None:
        chosen = next((c for c in self.db.collections() if c.id == collection_id), None)
        if what == "new":
            self._ask_name("New collection", "", self.db.save_collection)
        elif what == "rename" and chosen:
            self._ask_name("Rename collection", chosen.name,
                           lambda name: self.db.save_collection(name, collection_id))
        elif what == "delete" and chosen:
            box = QMessageBox(QMessageBox.Icon.Question, "Delete collection",
                              f"Delete the collection {chosen.name}?", parent=self)
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setInformativeText("Its projects stay in the list and on your disk.")
            box.addButton("Delete collection", QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))

            def answered(_code: int) -> None:
                if box.buttonRole(box.clickedButton()) == QMessageBox.ButtonRole.AcceptRole:
                    self.db.delete_collection(collection_id)
                    self.reload()

            box.finished.connect(answered)
            self.question = box
            box.open()

    def _ask_name(self, title: str, current: str, save) -> None:
        dialog = QInputDialog(self)
        dialog.setWindowTitle(title)
        dialog.setLabelText("Name, such as Work or University")
        dialog.setTextValue(current)

        def accepted() -> None:
            try:
                save(dialog.textValue())
            except AppError as error:
                show_error(self, title, str(error))
            self.reload()

        dialog.accepted.connect(accepted)
        self.question = dialog
        dialog.open()

    def export(self, projects: list, path: str) -> None:
        def done(_result) -> None:
            self._tell("Exported", f"Saved {len(projects)} project{'s' * (len(projects) != 1)} to {path}")

        self._start(ActionWorker(self.db.path, lambda inv, _cancelled: inv.export(projects, path), self),
                    done, "Exporting…")

    def measure_storage(self) -> None:
        self._run_storage(lambda inv, report, cancelled: inv.measure_storage(report, cancelled),
                          lambda _count: None, "Measuring…")

    def find_duplicates(self) -> None:
        self._run_storage(lambda inv, report, cancelled: inv.find_duplicates(report, cancelled),
                          self.storage.show_duplicates, "Comparing…")

    def _run_storage(self, action, on_done, message: str) -> None:
        def failed(error: str) -> None:
            if not error.startswith("Cancelled"):
                show_error(self, "RepoBridge", error)

        worker = TaskWorker(self.db.path, action, self)
        worker.progressed.connect(self.storage.show_progress)
        self._start(worker, on_done, message, failed)

    # --- Synchronization ------------------------------------------------------------------

    def synchronize(self, key: str) -> None:
        self._with_account(lambda: self._open(SyncDialog, key))

    def check_for_changes(self) -> None:
        keys = [p.key for p in self.db.projects() if p.git.github_slug and not p.archived]

        def start() -> None:
            account = self.account

            def done(problems: list[str]) -> None:
                self.sync.show_note("\n".join(problems[:5]) or "Checked. The list shows the state on GitHub.")

            worker = TaskWorker(self.db.path, lambda inv, report, cancelled: inv.check_for_changes(
                keys, account, report, cancelled), self)
            worker.progressed.connect(lambda text, _percent: self.sync.show_note(text))
            self._start(worker, done, "Asking GitHub…")

        self._with_account(start)

    def set_sync_mode(self, key: str, mode: str, minutes: int) -> None:
        project = self.db.project(key)
        if project is None:
            return
        rule = self.db.sync_rules().get(key)
        if mode == "manual":
            if rule and rule.mode != "manual":
                self.inventory.set_sync_mode(project, mode, minutes, rule.private)
            self.reload()
            return

        def start() -> None:
            account = self.account

            def ask(repository) -> None:
                box = approval_box(project, repository.private, mode, minutes, self)
                self.approval = box

                def answered(_code: int) -> None:
                    if box.buttonRole(box.clickedButton()) == QMessageBox.ButtonRole.AcceptRole:
                        self.inventory.set_sync_mode(project, mode, minutes, repository.private)
                    self.reload()

                box.finished.connect(answered)
                box.open()

            self._start(ActionWorker(self.db.path, lambda _inv, _cancelled: GitHubClient(
                account.token).repository(project.git.github_slug), self), ask, "Asking GitHub…")

        self._with_account(start)

    def run_due(self) -> None:
        """Start scheduled and automatic synchronizations. The user's own actions go first."""
        login = self.inventory.settings.github_login
        if self.worker or self.dialog or self.background or not login \
                or all(rule.mode == "manual" for rule in self.db.sync_rules().values()):
            return
        account = self.account
        may_sign_in = time.time() >= self._sign_in_retry

        def action(inventory, report, cancelled):
            due = inventory.due_projects(time.time())
            if not due:
                return account, "", False
            current = account
            if current is None:
                if not may_sign_in:
                    return None, "", False
                try:
                    current = auth.connect(False, login, cancelled)
                except AppError as error:
                    return None, f"Scheduled synchronization is waiting. {error}", False
            for key in due:
                if cancelled():
                    break
                inventory.synchronize_unattended(key, current, report, cancelled)
            return current, "", True

        def done(outcome) -> None:
            self.background = None
            found, problem, ran = outcome
            if found and self.account is None and self.inventory.settings.github_login == login:
                self.account = found
            if problem:
                self._sign_in_retry = time.time() + SIGN_IN_RETRY
                self.sync.show_note(problem)
            if ran:
                self.reload()
                if new := self._failing() - failing:
                    self._notify("Synchronization needs you", ", ".join(sorted(new)))

        def failed(error: str) -> None:
            self.background = None
            self.sync.show_note(error)

        failing = self._failing()
        self.background = TaskWorker(self.db.path, action, self)
        self.background.completed.connect(done)
        self.background.failed.connect(failed)
        self.background.finished.connect(self.background.deleteLater)
        self.background.start()

    def _failing(self) -> set[str]:
        return {p.name for p in self.db.projects() if p.sync_error}

    def _read_history(self, key: str) -> None:
        self._wanted_history = key
        project = self.db.project(key)
        if self.reader or project is None:
            return  # The running one starts the next when it ends
        path = project.path

        def finish(commits, problem: str = "") -> None:
            self.reader = None
            self.sync.show_history(key, commits, problem)
            if self._wanted_history != key:
                self._read_history(self._wanted_history)

        self.reader = ActionWorker(self.db.path, lambda _inv, _cancelled: syncing.history(path), self)
        self.reader.completed.connect(finish)
        self.reader.failed.connect(lambda error: finish([], error))
        self.reader.finished.connect(self.reader.deleteLater)
        self.reader.start()

    # --- Assistant ------------------------------------------------------------------------

    def open_ai_settings(self) -> None:
        if self.dialog is None:
            self._open_dialog(AISettingsDialog(self.inventory.settings, self.db.path, self))

    def ask_assistant(self, key: str, task: str) -> None:
        project, connection = self.db.project(key), self.inventory.ai_connection()
        if project and connection and self.dialog is None:
            self._ask(project, task, lambda: AskDialog(project, TASKS[task], self.db.path, connection, self,
                                                       self.account))

    def _ask(self, project, task: str, dialog) -> None:
        """Topics end up on GitHub, so they need the sign-in, if there is one."""
        if task == "topics" and project.git.github_slug and self.inventory.settings.github_login:
            self._with_account(lambda: self._open_dialog(dialog()))
        else:
            self._open_dialog(dialog())

    def _open_draft(self, draft_id: int) -> None:
        draft = next((d for d in self.db.drafts() if d.id == draft_id), None)
        project = self.db.project(draft.project_key) if draft else None
        if project is None or draft.task not in TASKS:
            show_error(self, "RepoBridge", "The project of this answer is no longer in the list.")
        elif self.dialog is None:
            self._ask(project, draft.task, lambda: AskDialog(
                project, TASKS[draft.task], self.db.path, self.inventory.ai_connection(), self, self.account, draft))

    def _clear_drafts(self) -> None:
        self.db.delete_drafts()
        self.reload()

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
        self.sync.set_busy(busy, message)
        self.storage.set_busy(busy, message)
        self.settings.set_busy(busy)
        if not busy:
            self.sync.show_note("")

    def _on_scanned(self, summary: ScanSummary) -> None:
        self.discover.show_result(summary.describe(), summary)

    # --- Appearance and background --------------------------------------------------------

    def _show_settings(self) -> None:
        self.settings.show_settings(autostart.enabled(), QSystemTrayIcon.isSystemTrayAvailable())

    def set_theme(self, name: str) -> None:
        self.inventory.settings.theme = name
        self._restyle()

    def _on_system_colours(self, _scheme) -> None:
        if not self._leaving and self.inventory.settings.theme == theme.SYSTEM:
            QTimer.singleShot(0, self._restyle)  # Not from within the change itself

    def _restyle(self) -> None:
        if self._leaving:
            return
        theme.apply(QApplication.instance(), self.inventory.settings.theme)
        self._draw_icons()
        self.projects.model.restyle()
        self.discover.load()
        self.tray.setIcon(theme.icon("app", theme.ACCENT, 64))
        self.reload()

    def _make_tray(self) -> None:
        self.tray = QSystemTrayIcon(theme.icon("app", theme.ACCENT, 64), self)
        self.tray.setToolTip("RepoBridge")
        self.tray_menu = QMenu(self)
        self.tray_menu.addAction("Open RepoBridge", self.bring_up)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Quit", self.leave)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(lambda reason: self.bring_up() if reason in (
            QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        self.tray.messageClicked.connect(self.bring_up)
        self._apply_tray()

    def _stays(self) -> bool:
        """Whether closing the window only hides it. Never without an icon to bring it back."""
        return self.inventory.settings.tray and QSystemTrayIcon.isSystemTrayAvailable()

    def _apply_tray(self) -> None:
        self.tray.setVisible(self._stays())
        QApplication.setQuitOnLastWindowClosed(not self._stays())

    def set_tray(self, on: bool) -> None:
        self.inventory.settings.tray = on
        self._apply_tray()

    def set_autostart(self, on: bool) -> None:
        try:
            autostart.set_enabled(on)
        except AppError as error:
            show_error(self, "RepoBridge", str(error))
        self._show_settings()

    def bring_up(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def start(self, in_background: bool) -> None:
        """First appearance. Started by the computer, it stays out of the way."""
        if not in_background:
            self.show()
        elif not self._stays():
            self.showMinimized()

    def _notify(self, title: str, text: str) -> None:
        if self.tray.isVisible() and not self.isVisible():
            self.tray.showMessage(title, text, theme.icon("app", theme.ACCENT, 64))

    def leave(self) -> None:
        self._leaving = True
        self.close()
        QApplication.quit()

    def _on_session_end(self, _manager) -> None:
        self._leaving = True  # Hiding instead of ending would hold up signing out

    # --- Updates --------------------------------------------------------------------------

    def check_for_update(self, asked: bool = True) -> None:
        if self.update_check:
            return
        if asked:
            self.settings.show_update("Asking GitHub…")

        def finish() -> None:
            self.update_check = None
            self.inventory.settings.last_update_check = time.time()

        def done(release: updates.Release | None) -> None:
            finish()
            self.release = release if release and release.is_newer else None
            if self.release:
                action = f"Install {release.version}" if updates.is_installed() else "Open the download page"
                self.settings.show_update(f"Version {release.version} is available. You have {__version__}.", action)
                if not asked:
                    self._notify("Update available", f"RepoBridge {release.version} can be installed in Settings.")
            elif asked:
                self.settings.show_update(
                    f"You have version {__version__}, " + ("the newest one." if release else
                                                           "and no newer version has been published."))

        def failed(error: str) -> None:
            finish()
            if asked:
                self.settings.show_update(error)

        self.update_check = ActionWorker(self.db.path, lambda _inv, _cancelled: updates.latest(), self)
        self.update_check.completed.connect(done)
        self.update_check.failed.connect(failed)
        self.update_check.finished.connect(self.update_check.deleteLater)
        self.update_check.start()

    def _daily_check(self) -> None:
        settings = self.inventory.settings
        if settings.daily_update_check and abs(time.time() - settings.last_update_check) >= updates.DAY:
            self.check_for_update(asked=False)

    def install_update(self) -> None:
        release = self.release
        if release is None:
            return
        if not updates.is_installed():
            QDesktopServices.openUrl(QUrl(updates.RELEASES_PAGE))
            return
        folder = Path(self.db.path).parent / "updates"
        worker = TaskWorker(self.db.path, lambda _inv, report, cancelled: updates.download(
            release, folder, report, cancelled), self)
        worker.progressed.connect(lambda text, percent: self.settings.show_update(f"{text}: {percent} %"))

        def done(installer: Path) -> None:
            self.settings.show_update(f"Version {release.version} is ready.", f"Install {release.version}")
            box = QMessageBox(QMessageBox.Icon.Question, "Install the update",
                              f"RepoBridge closes, installs version {release.version} and starts again.", parent=self)
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.addButton("Install now", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Later", QMessageBox.ButtonRole.RejectRole)

            def answered(_code: int) -> None:
                if box.buttonRole(box.clickedButton()) == QMessageBox.ButtonRole.AcceptRole:
                    self.installer = installer
                    self.leave()

            box.finished.connect(answered)
            self.question = box
            box.open()

        def failed(error: str) -> None:
            self.settings.show_update(error, f"Install {release.version}")

        self._start(worker, done, f"Downloading version {release.version}", failed)

    # --- Backup ---------------------------------------------------------------------------

    def save_backup(self, path: str) -> None:
        self._start(ActionWorker(self.db.path, lambda inv, _cancelled: backup.save(inv, path), self),
                    lambda _: self._tell("Backup saved", f"Saved to {path}"), "Saving the backup…")

    def ask_restore(self, path: str) -> None:
        try:
            chosen = backup.load(path)
        except AppError as error:
            show_error(self, "RepoBridge", str(error))
            return
        safety = Path(self.db.path).parent / "backups" / "settings before restore.json"
        box = QMessageBox(QMessageBox.Icon.Question, "Restore a backup",
                          f"Restore the backup from {chosen.created[:10]}? It holds marks for "
                          f"{len(chosen.projects)} project{'s' * (len(chosen.projects) != 1)}.", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText(f"It replaces your settings and the marks of these projects. What you have now is saved "
                               f"first, in {safety}. No project files are changed.")
        box.addButton("Restore", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))

        def answered(_code: int) -> None:
            if box.buttonRole(box.clickedButton()) == QMessageBox.ButtonRole.AcceptRole:
                self._restore_backup(chosen, safety)

        box.finished.connect(answered)
        self.question = box
        box.open()

    def _restore_backup(self, chosen: backup.Backup, safety: Path) -> None:
        def action(inventory, report, cancelled):
            backup.save(inventory, safety)
            return backup.restore(inventory, chosen, report, cancelled)

        def done(result: backup.Restored) -> None:
            self._apply_tray()
            self._show_settings()
            self._restyle()
            text = f"Restored your settings and {result.projects} project{'s' * (result.projects != 1)}."
            if result.skipped:
                text += f" {result.skipped} are not on this computer, so they were left out."
            self._tell("Backup restored", text)

        self._start(TaskWorker(self.db.path, action, self), done, "Restoring the backup…")

    def _tell(self, title: str, text: str) -> None:
        box = QMessageBox(QMessageBox.Icon.Information, title, text, parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        self.question = box
        box.open()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._stays() and not self._leaving:
            event.ignore()
            self.hide()
            if not self.db.get_setting("tray_explained", False):
                self.db.set_setting("tray_explained", True)
                self._notify("RepoBridge is still running", "Use this icon to open it again or to quit.")
            return
        self.timer.stop()
        self.tray.hide()
        self._leaving = True  # Nothing may use the database from here on
        for worker in filter(None, (self.worker, self.background, self.reader, self.update_check)):
            worker.completed.disconnect()
            worker.failed.disconnect()
            worker.cancel()
            self.hide()
            worker.wait()  # What was found so far is saved before leaving
        self.worker = self.background = self.reader = self.update_check = None
        self.db.set_setting("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        event.accept()
