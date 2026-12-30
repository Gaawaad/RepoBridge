"""Overview of connected projects: state, mode, commits and past synchronizations."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..models import Project, Status, SyncRule, SyncRun
from ..scheduling import INTERVALS, interval_text
from ..syncing import Commit
from . import theme
from .widgets import EmptyState, button, card, format_age, format_date, label, page_layout, plain_tooltip

KEY = Qt.ItemDataRole.UserRole
MODES = [("Only when I ask", "manual", 60)] \
    + [(text, "scheduled", minutes) for minutes, text in INTERVALS] \
    + [("Automatically, after changes", "automatic", 60)]
OUTCOMES = {"synced": Status.UP_TO_DATE, "current": Status.UP_TO_DATE, "cancelled": Status.LOCAL_ONLY,
            "conflict": Status.CHANGES_PENDING, "review": Status.CHANGES_PENDING, "failed": Status.SYNC_FAILED}


def mode_text(rule: SyncRule | None) -> str:
    if rule is None or rule.mode == "manual":
        return "Manual"
    return "Automatic" if rule.mode == "automatic" else interval_text(rule.interval_minutes)


def approval_box(project: Project, private: bool, mode: str, minutes: int, parent=None) -> QMessageBox:
    """Ask before anything may be uploaded without a review."""
    when = "a few minutes after you change files, and about every 15 minutes to receive changes" \
        if mode == "automatic" else interval_text(minutes).lower()
    seen_by = "It is private." if private else "It is PUBLIC: everyone on the internet can see what is uploaded."
    box = QMessageBox(QMessageBox.Icon.Question, "Allow synchronization without asking?",
                      f"RepoBridge will synchronize {project.name} with {project.git.github_slug}, branch "
                      f"{project.git.branch}, {when}, while RepoBridge is open. {seen_by}", parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setInformativeText(
        "New, changed and deleted files are committed and uploaded without a review, except what .gitignore "
        "leaves out. It stops and waits for you if it finds a possible secret, a large file, a conflict, many "
        "deleted files, or if the repository, its visibility or the branch changes.")
    box.addButton("Allow", QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
    return box


class SyncPage(QWidget):
    sync_requested = Signal(str)
    check_requested = Signal()
    cancel_requested = Signal()
    mode_requested = Signal(str, str, int)  # Project, mode, minutes
    history_requested = Signal(str)
    projects_requested = Signal()

    def __init__(self):
        super().__init__()
        layout, header = page_layout(self, "Synchronization", "Projects that are connected to GitHub.")
        self.check = button("Check GitHub for changes", self.check_requested.emit)
        self.cancel = button("Cancel", self.cancel_requested.emit)
        header.addWidget(self.check)
        header.addWidget(self.cancel)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.note = label("", "muted", wrap=True)
        layout.addWidget(self.note)

        self._stack = QStackedWidget()
        self._stack.addWidget(EmptyState("No connected projects", "Publish a project first. It then appears here.",
                                         "Show all projects", self.projects_requested.emit))
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Project", "Repository", "Status", "Synchronize", "Last run"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.list.header().setStretchLastSection(False)
        for column, width in ((0, 190), (2, 190), (3, 170), (4, 130)):
            self.list.setColumnWidth(column, width)
        self.list.itemSelectionChanged.connect(self._on_selected)
        self.list.itemActivated.connect(lambda _item, _column: self._sync())
        body.addWidget(self.list, 3)

        frame, detail = card()
        row = QHBoxLayout()
        self.name = label("", "heading")
        row.addWidget(self.name, 1)
        row.addWidget(label("Synchronize", "muted"))
        self.mode = QComboBox()
        self.mode.setAccessibleName("When to synchronize")
        self.mode.addItems([text for text, _, _ in MODES])
        self.mode.activated.connect(self._on_mode)
        row.addWidget(self.mode)
        self.sync = button("Synchronize now…", self._sync, primary=True)
        row.addWidget(self.sync)
        detail.addLayout(row)
        self.problem = label("", wrap=True)
        self.problem.setStyleSheet(f"color: {theme.LEVEL_COLOURS['error']}")
        detail.addWidget(self.problem)
        self.tabs = QTabWidget()
        self.commits, self.runs = QListWidget(), QListWidget()
        for widget, title in ((self.commits, "Commits"), (self.runs, "Past synchronizations")):
            widget.setTextElideMode(Qt.TextElideMode.ElideRight)
            self.tabs.addTab(widget, title)
        detail.addWidget(self.tabs, 1)
        body.addWidget(frame, 4)
        self._stack.addWidget(content)
        layout.addWidget(self._stack, 1)

        self._projects: dict[str, Project] = {}
        self._rules: dict[str, SyncRule] = {}
        self._runs: list[SyncRun] = []
        self._busy = False
        self.set_busy(False)

    # --- Data -----------------------------------------------------------------------------

    def update_data(self, projects: list[Project], rules: dict[str, SyncRule], runs: list[SyncRun]) -> None:
        connected = [p for p in projects if p.git.github_slug]
        selected = self.current()
        self._projects = {p.key: p for p in connected}
        self._rules, self._runs = rules, runs
        self._stack.setCurrentIndex(1 if connected else 0)
        last = {run.project_key: run.timestamp for run in reversed(runs)}
        for key, rule in rules.items():
            last[key] = max(rule.last_run, last.get(key, 0))
        self.list.blockSignals(True)
        self.list.clear()
        for project in connected:
            rule = rules.get(project.key)
            item = QTreeWidgetItem([project.name, project.git.github_slug, project.status.value, mode_text(rule),
                                    format_age(last.get(project.key)) if last.get(project.key) else "Never"])
            item.setIcon(2, theme.dot(theme.STATUS_COLOURS[project.status]))
            item.setData(0, KEY, project.key)
            item.setToolTip(0, plain_tooltip(project.path))
            self.list.addTopLevelItem(item)
        self.list.blockSignals(False)
        if connected:
            self.select(selected if selected in self._projects else connected[0].key)
        self.set_busy(self._busy)

    def current(self) -> str:
        items = self.list.selectedItems()
        return items[0].data(0, KEY) if items else ""

    def select(self, key: str) -> None:
        for row in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(row)
            if item.data(0, KEY) == key:
                self.list.setCurrentItem(item)
                break
        self._on_selected()

    def _on_selected(self) -> None:
        project = self._projects.get(self.current())
        if project is None:
            return
        self.name.setText(project.name)
        self.problem.setText(project.sync_error)
        self.problem.setVisible(bool(project.sync_error))
        rule = self._rules.get(project.key)
        wanted = (rule.mode, rule.interval_minutes if rule.mode == "scheduled" else 60) if rule else ("manual", 60)
        self.mode.setCurrentIndex(next((i for i, (_, *value) in enumerate(MODES) if tuple(value) == wanted), 0))
        self.runs.clear()
        for run in (r for r in self._runs if r.project_key == project.key):
            text = run.message.splitlines()[0]
            item = QListWidgetItem(theme.dot(theme.STATUS_COLOURS[OUTCOMES[run.outcome]]),
                                   f"{format_date(run.timestamp)}   {run.trigger.capitalize()}   {text}")
            item.setToolTip(plain_tooltip(run.message))
            self.runs.addItem(item)
        if not self.runs.count():
            self.runs.addItem("Nothing yet")
        self.commits.clear()
        self.commits.addItem("Reading…")
        self.history_requested.emit(project.key)

    def show_history(self, key: str, commits: list[Commit], problem: str = "") -> None:
        if key != self.current():
            return
        self.commits.clear()
        for commit in commits:
            colour = Status.UP_TO_DATE if commit.on_github else Status.CHANGES_PENDING
            suffix = "" if commit.on_github else "   (not on GitHub yet)"
            item = QListWidgetItem(theme.dot(theme.STATUS_COLOURS[colour]),
                                   f"{format_date(commit.timestamp)}   {commit.sha[:7]}   {commit.author}   "
                                   f"{commit.subject}{suffix}")
            item.setToolTip(plain_tooltip(f"{commit.subject}\n{commit.sha}"))
            self.commits.addItem(item)
        if not commits:
            self.commits.addItem(problem or "No commits yet")

    # --- Actions --------------------------------------------------------------------------

    def _sync(self) -> None:
        if self.current() and self.sync.isEnabled():
            self.sync_requested.emit(self.current())

    def _on_mode(self, index: int) -> None:
        _, mode, minutes = MODES[index]
        key = self.current()
        self._on_selected()  # Show the stored choice until the new one is approved
        self.mode_requested.emit(key, mode, minutes)

    def set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.bar.setVisible(busy)
        self.cancel.setVisible(busy)
        self.check.setVisible(not busy)
        self.check.setEnabled(bool(self._projects))
        self.sync.setEnabled(not busy)
        self.mode.setEnabled(not busy)
        if busy:
            self.note.setText(message)

    def show_note(self, text: str) -> None:
        self.note.setText(text)
