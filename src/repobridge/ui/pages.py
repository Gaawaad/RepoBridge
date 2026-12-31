"""The five pages of version 1.0."""

from __future__ import annotations

import os

from PySide6.QtCore import QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..discovery.scanner import DEFAULT_EXCLUDES
from ..inventory import ScanSummary
from ..models import Activity, Collection, Project, Status
from ..paths import development_folders
from ..settings import Settings
from . import table, theme
from .details import DetailsPanel
from .widgets import (
    ElidedLabel,
    EmptyState,
    button,
    card,
    clear_layout,
    format_age,
    format_date,
    label,
    page_layout,
    plain_tooltip,
)

PATH_ROLE = Qt.ItemDataRole.UserRole


class DashboardPage(QWidget):
    filter_requested = Signal(str)
    project_requested = Signal(str)
    discover_requested = Signal()

    TILES = (("All projects", table.ANY), ("Local only", Status.LOCAL_ONLY.value),
             ("On GitHub", table.ON_GITHUB), ("Changes pending", Status.CHANGES_PENDING.value),
             ("Up to date", Status.UP_TO_DATE.value))

    def __init__(self):
        super().__init__()
        layout, _ = page_layout(self, "Dashboard")
        self._stack = QStackedWidget()
        layout.addWidget(self._stack, 1)
        self._stack.addWidget(EmptyState(
            "No projects yet", "Choose the folders where you keep code, then run a scan.",
            "Choose folders", self.discover_requested.emit))

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.values = {}
        for title, choice in self.TILES:
            tile = QPushButton()
            tile.setObjectName("tile")
            tile.setAccessibleName(title)
            tile.setMinimumHeight(84)
            tile.clicked.connect(lambda _=False, c=choice: self.filter_requested.emit(c))
            inner = QVBoxLayout(tile)
            inner.setContentsMargins(16, 12, 16, 12)
            self.values[choice] = label("0", "tileValue")
            for widget in (self.values[choice], label(title, "muted")):
                widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                inner.addWidget(widget)
            tiles.addWidget(tile)
        body.addLayout(tiles)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        recent, recent_layout = card()
        recent_layout.addWidget(label("Recently modified", "heading"))
        self.recent = QListWidget()
        self.recent.itemActivated.connect(lambda i: self.project_requested.emit(i.data(PATH_ROLE)))
        self.recent.itemClicked.connect(lambda i: self.project_requested.emit(i.data(PATH_ROLE)))
        self.recent.setStyleSheet("border: 0")
        recent_layout.addWidget(self.recent)
        activity, activity_layout = card()
        activity_layout.addWidget(label("Recent activity", "heading"))
        self._activity = QVBoxLayout()
        self._activity.setSpacing(10)
        activity_layout.addLayout(self._activity)
        activity_layout.addStretch()
        columns.addWidget(recent, 3)
        columns.addWidget(activity, 2)
        body.addLayout(columns, 1)
        self._stack.addWidget(content)

    def update_data(self, projects: list[Project], activity: list[Activity]) -> None:
        self._stack.setCurrentIndex(1 if projects else 0)
        projects = [p for p in projects if not p.archived]
        for choice, value in self.values.items():
            value.setText(str(sum(table.matches_status(p, choice) for p in projects)))
        self.recent.clear()
        present = [p for p in projects if not p.missing]
        for project in sorted(present, key=lambda p: -(p.last_modified or 0))[:12]:
            detail = " · ".join(filter(None, (project.framework or project.kind,
                                              format_age(project.last_modified))))
            item = QListWidgetItem(theme.dot(theme.STATUS_COLOURS[project.status]),
                                   f"{project.name}   {detail}")
            item.setData(PATH_ROLE, project.key)
            item.setToolTip(plain_tooltip(project.path))
            self.recent.addItem(item)
        clear_layout(self._activity)
        for entry in activity[:9]:
            block = QVBoxLayout()
            block.setSpacing(0)
            block.addWidget(ElidedLabel(entry.message, muted=False))
            block.addWidget(label(format_age(entry.timestamp), "muted"))
            self._activity.addLayout(block)


class DiscoverPage(QWidget):
    scan_requested = Signal()
    cancel_requested = Signal()
    register_requested = Signal(str)

    def __init__(self, settings: Settings):
        super().__init__()
        self._settings = settings
        self._busy = False
        layout, _ = page_layout(self, "Discover Projects",
                                "Tick the folders to scan. Scanning only reads; it never changes your files.")
        self.folders = QListWidget()
        self.folders.itemChanged.connect(self._save)
        self.folders.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.folders, 1)

        actions = QHBoxLayout()
        self.add_button = button("Add folder…", self._choose_folder)
        self.remove_button = button("Remove", self._remove_folder)
        self.remove_button.setToolTip("Remove an added folder from this list")
        self.register_button = button("Register project…", self._choose_project)
        self.register_button.setToolTip("Add one folder as a project even if its type is not recognized")
        self.scan_button = button("Scan Projects", self.scan_requested.emit, primary=True)
        self.cancel_button = button("Cancel", self._cancel)
        for widget in (self.add_button, self.remove_button, self.register_button):
            actions.addWidget(widget)
        actions.addStretch()
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.scan_button)
        layout.addLayout(actions)

        self._panel, panel = card()
        self.message = label("", "heading", wrap=True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.current = ElidedLabel()
        self.problems = QPlainTextEdit(readOnly=True)
        self.problems.setMaximumHeight(120)
        for widget in (self.message, self.bar, self.current, self.problems):
            panel.addWidget(widget)
        layout.addWidget(self._panel)
        self._panel.hide()
        self._load()
        self.set_busy(False)

    # --- Folder list ---

    @staticmethod
    def _suggestions() -> list[str]:
        places = QStandardPaths.StandardLocation
        paths = [QStandardPaths.writableLocation(place) for place in
                 (places.DesktopLocation, places.DocumentsLocation, places.DownloadLocation)]
        home = os.path.normcase(os.path.expanduser("~"))
        # Linux reports the home folder when a location is not set up.
        paths = [os.path.normpath(p) for p in paths if p and os.path.isdir(p)
                 and os.path.normcase(os.path.normpath(p)) != home]
        return list(dict.fromkeys(paths + development_folders()))

    def _load(self) -> None:
        self.folders.blockSignals(True)
        self.folders.clear()
        selected = {os.path.normcase(p) for p in self._settings.scan_folders}
        suggested = self._suggestions()
        custom = [p for p in dict.fromkeys(self._settings.custom_folders + self._settings.scan_folders)
                  if os.path.normcase(p) not in {os.path.normcase(s) for s in suggested}]
        for path in suggested + custom:
            available = os.path.isdir(path)
            item = QListWidgetItem(theme.icon("projects"), path + ("" if available else "   (not available)"))
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                          | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if os.path.normcase(path) in selected
                               else Qt.CheckState.Unchecked)
            item.setData(PATH_ROLE, path)
            item.setData(PATH_ROLE + 1, path in custom)
            self.folders.addItem(item)
        self.folders.blockSignals(False)
        self._update_buttons()

    def selected_folders(self) -> list[str]:
        items = (self.folders.item(row) for row in range(self.folders.count()))
        return [i.data(PATH_ROLE) for i in items if i.checkState() == Qt.CheckState.Checked]

    def _save(self) -> None:
        self._settings.scan_folders = self.selected_folders()
        self._update_buttons()

    def add_folder(self, path: str) -> None:
        path = os.path.normpath(path)
        known = {os.path.normcase(self.folders.item(r).data(PATH_ROLE)): self.folders.item(r).data(PATH_ROLE)
                 for r in range(self.folders.count())}
        if os.path.normcase(path) in known:
            path = known[os.path.normcase(path)]
        else:
            self._settings.custom_folders = self._settings.custom_folders + [path]
        self._settings.scan_folders = self._settings.scan_folders + [path]
        self._load()

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a folder to scan")
        if path:
            self.add_folder(path)

    def _choose_project(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose the project folder")
        if path:
            self.register_requested.emit(os.path.normpath(path))

    def _remove_folder(self) -> None:
        for item in self.folders.selectedItems():
            path = item.data(PATH_ROLE)
            self._settings.custom_folders = [p for p in self._settings.custom_folders if p != path]
            self._settings.scan_folders = [p for p in self._settings.scan_folders if p != path]
        self._load()

    def _update_buttons(self) -> None:
        chosen = self.folders.selectedItems()
        self.remove_button.setEnabled(not self._busy and bool(chosen)
                                      and all(i.data(PATH_ROLE + 1) for i in chosen))
        self.scan_button.setEnabled(not self._busy and bool(self.selected_folders()))

    # --- Progress ---

    def set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.folders.setEnabled(not busy)
        self.add_button.setEnabled(not busy)
        self.register_button.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(True)
        self.bar.setVisible(busy)
        self.current.setVisible(busy)
        self._update_buttons()
        if busy:
            self._panel.show()
            self.problems.hide()
            self.message.setText(message)
            self.current.setText("")
            self.bar.setRange(0, 0)

    def _cancel(self) -> None:
        self.cancel_button.setEnabled(False)
        self.message.setText("Cancelling…")
        self.cancel_requested.emit()

    def show_walking(self, path: str, folders: int, found: int) -> None:
        if self.cancel_button.isEnabled():
            self.message.setText(f"Scanning: {found:,} projects found in {folders:,} folders")
        self.current.setText(path)

    def show_git(self, done: int, total: int) -> None:
        if self.cancel_button.isEnabled():
            self.message.setText(f"Checking Git: {done:,} of {total:,} projects")
        self.current.setText("")
        self.bar.setRange(0, total)
        self.bar.setValue(done)

    def show_result(self, message: str, summary: ScanSummary | None = None) -> None:
        self._panel.show()
        self.message.setText(message)
        errors = summary.errors if summary else []
        self.problems.setVisible(bool(errors))
        self.problems.setPlainText("\n".join(f"{path}: {reason}" for path, reason in errors[:500]))


class ProjectsPage(QWidget):
    discover_requested = Signal()
    export_requested = Signal(list, str)  # projects, file
    collection_requested = Signal(str, int)  # "new", "rename" or "delete"; collection

    def __init__(self):
        super().__init__()
        layout, header = page_layout(self, "All Projects")
        self.collection_menu = QMenu(self)
        self.collection_button = button("Collection", lambda: None)
        self.collection_button.setMenu(self.collection_menu)
        for text, what in (("New collection…", "new"), ("Rename…", "rename"), ("Delete…", "delete")):
            self.collection_menu.addAction(text, lambda w=what: self.collection_requested.emit(
                w, self.group.currentData() if isinstance(self.group.currentData(), int) else 0))
        self.export_button = button("Export…", self._ask_export)
        self.export_button.setToolTip("Save the projects shown in the list as a CSV or JSON file")
        header.addWidget(self.collection_button, 0, Qt.AlignmentFlag.AlignTop)
        header.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignTop)
        self._stack = QStackedWidget()
        layout.addWidget(self._stack, 1)
        self._stack.addWidget(EmptyState(
            "No projects yet", "Projects appear here after a scan.", "Choose folders",
            self.discover_requested.emit))
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        filters = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search name, path, language, framework or repository")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(140)
        self.group = QComboBox()
        self.group.setAccessibleName("Group of projects")
        self.group.setMinimumWidth(150)
        self.group.setMaximumWidth(220)
        for name in table.GROUPS:
            self.group.addItem(name, name)
        self.language = QComboBox()
        self.language.setAccessibleName("Language filter")
        self.language.setMinimumWidth(130)
        self.status = QComboBox()
        self.status.setAccessibleName("Status filter")
        self.status.addItems(table.STATUS_FILTERS)
        self.status.setMinimumWidth(150)
        self.count = label("", "muted")
        filters.addWidget(self.group)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.language)
        filters.addWidget(self.status)
        filters.addWidget(self.count)
        body.addLayout(filters)

        self.model = table.ProjectTable(self)
        self.proxy = table.ProjectFilter(self)
        self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.view.setAlternatingRowColors(True)
        self.view.setShowGrid(False)
        self.view.setWordWrap(False)
        self.view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(36)
        header = self.view.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        header.moveSection(table.LOCATION, 1)
        for column, width in enumerate((170, 130, 100, 105, 160, 90, 115, 80, 230)):
            self.view.setColumnWidth(column, width)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(table.MODIFIED, Qt.SortOrder.DescendingOrder)

        self.details = DetailsPanel()
        self._results = QStackedWidget()
        self._results.addWidget(self.view)
        self._results.addWidget(EmptyState("Nothing matches",
                                           "Try a shorter search, another group, or clear the filters.",
                                           "Clear filters", self.clear_filters))
        splitter = QSplitter()
        splitter.addWidget(self._results)
        splitter.addWidget(self.details)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([700, 330])
        body.addWidget(splitter, 1)
        self._stack.addWidget(content)

        self.search.textChanged.connect(self._apply)
        self.group.currentIndexChanged.connect(self._apply)
        self.language.currentIndexChanged.connect(self._apply)
        self.status.currentIndexChanged.connect(self._apply)
        self.view.selectionModel().selectionChanged.connect(self._on_selected)
        self.view.doubleClicked.connect(lambda _: self.details._open_folder())

    def update_data(self, projects: list[Project], collections: list[Collection]) -> None:
        self._stack.setCurrentIndex(1 if projects else 0)
        self.export_button.setEnabled(bool(projects))
        self.collection_button.setEnabled(bool(projects))
        self.details.collections = collections
        group = self.group.currentData()
        self.group.blockSignals(True)
        while self.group.count() > len(table.GROUPS):
            self.group.removeItem(self.group.count() - 1)
        if collections:
            self.group.insertSeparator(self.group.count())
        for collection in collections:
            self.group.addItem(collection.name, collection.id)
        self.group.setCurrentIndex(max(0, self.group.findData(group)))
        self.group.blockSignals(False)
        selected = self.details.project.key if self.details.project else ""
        language = self.language.currentData() or ""
        self.language.blockSignals(True)
        self.language.clear()
        self.language.addItem("All languages", "")
        for name in sorted({p.language for p in projects if p.language}):
            self.language.addItem(name, name)
        self.language.setCurrentIndex(max(0, self.language.findData(language)))
        self.language.blockSignals(False)
        self.model.replace(projects)
        self._apply()
        self._select(selected)

    def _apply(self) -> None:
        selected = self.details.project.key if self.details.project else ""
        choice = self.group.currentData()
        chosen = next((c for c in self.details.collections if c.id == choice), None)
        accepts = (lambda p: p.key in chosen.keys) if chosen else table.GROUPS.get(choice, table.GROUPS[table.ACTIVE])
        for action in self.collection_menu.actions()[1:]:
            action.setEnabled(chosen is not None)
        self.proxy.set_filter(self.search.text(), self.language.currentData() or "",
                              self.status.currentText(), accepts)
        shown, total = self.proxy.rowCount(), sum(map(accepts, self.model.projects))
        self.count.setText(f"{shown} of {total}")
        self._results.setCurrentIndex(0 if shown else 1)
        self._select(selected)

    def shown(self) -> list[Project]:
        """In the order of the list."""
        return [self.model.projects[self.proxy.mapToSource(self.proxy.index(row, 0)).row()]
                for row in range(self.proxy.rowCount())]

    def _ask_export(self) -> None:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        path, kind = QFileDialog.getSaveFileName(
            self, f"Export {self.proxy.rowCount()} projects", os.path.join(folder, "projects.csv"),
            "Spreadsheet (*.csv);;JSON (*.json)")
        if path:
            if not path.lower().endswith((".csv", ".json")):
                path += ".json" if "json" in kind else ".csv"
            self.export_requested.emit(self.shown(), path)

    def clear_filters(self) -> None:
        self.group.setCurrentIndex(0)
        self.search.clear()
        self.language.setCurrentIndex(0)
        self.status.setCurrentIndex(0)

    def show_status(self, choice: str) -> None:
        self.clear_filters()
        self.status.setCurrentText(choice)

    def show_project(self, key: str) -> None:
        self.clear_filters()
        if any(p.key == key and p.archived for p in self.model.projects):
            self.group.setCurrentText(table.ARCHIVED)
        self._select(key)

    def _select(self, key: str) -> None:
        for row, project in enumerate(self.model.projects):
            if key and project.key == key:
                index = self.proxy.mapFromSource(self.model.index(row, 0))
                if index.isValid():
                    self.view.selectRow(index.row())
                    self.view.scrollTo(index)
                    self.details.show_project(project)
                    return
        self.view.clearSelection()
        self.details.show_project(None)

    def _on_selected(self) -> None:
        rows = self.view.selectionModel().selectedRows()
        self.details.show_project(
            self.model.projects[self.proxy.mapToSource(rows[0]).row()] if rows else None)


class ActivityPage(QWidget):
    def __init__(self):
        super().__init__()
        layout, _ = page_layout(self, "Activity", "Scans, new projects and problems, newest first.")
        self._stack = QStackedWidget()
        self._stack.addWidget(EmptyState("No activity yet", "Scans and changes are recorded here."))
        self.entries = QListWidget()
        self.entries.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self._stack.addWidget(self.entries)
        layout.addWidget(self._stack, 1)

    def update_data(self, activity: list[Activity]) -> None:
        self._stack.setCurrentIndex(1 if activity else 0)
        self.entries.clear()
        for entry in activity:
            item = QListWidgetItem(theme.dot(theme.LEVEL_COLOURS.get(entry.level, theme.MUTED)),
                                   f"{format_date(entry.timestamp)}   {entry.message}")
            item.setToolTip(plain_tooltip(entry.message))
            self.entries.addItem(item)


class SettingsPage(QWidget):
    restore_requested = Signal(str)

    def __init__(self, settings: Settings, data_folder: str):
        super().__init__()
        self._settings = settings
        layout, _ = page_layout(self, "Settings")

        scanning, body = card()
        body.addWidget(label("Folders to skip", "heading"))
        body.addWidget(label("One name per line, upper or lower case. Hidden folders (starting with a dot) and "
                             "Python environments are always skipped. Changes apply to the next scan.",
                             "muted", wrap=True))
        self.excludes = QPlainTextEdit("\n".join(settings.excludes))
        self.excludes.setAccessibleName("Folders to skip")
        self.excludes.textChanged.connect(lambda: self._saved.setText(""))
        body.addWidget(self.excludes)
        row = QHBoxLayout()
        self._saved = label("", "muted")
        row.addWidget(button("Save", self.save, primary=True))
        row.addWidget(button("Restore defaults", self._defaults))
        row.addWidget(self._saved, 1)
        body.addLayout(row)
        self.components = QCheckBox("List parts of a project separately, such as each .csproj in a solution")
        self.components.setChecked(settings.list_components)
        self.components.toggled.connect(self._on_components)
        body.addWidget(self.components)
        layout.addWidget(scanning, 2)

        hidden, hidden_body = card()
        hidden_body.addWidget(label("Hidden projects", "heading"))
        self._hidden_note = label("Projects you hide are listed here.", "muted")
        hidden_body.addWidget(self._hidden_note)
        self.hidden = QListWidget()
        hidden_body.addWidget(self.hidden)
        self._restore = button("Show again", self._on_restore)
        self._restore.setEnabled(False)
        self.hidden.itemSelectionChanged.connect(
            lambda: self._restore.setEnabled(bool(self.hidden.selectedItems())))
        hidden_body.addWidget(self._restore, 0, Qt.AlignmentFlag.AlignLeft)
        hidden_body.addStretch()
        layout.addWidget(hidden, 1)

        data = QGridLayout()
        data.setColumnStretch(1, 1)
        data.addWidget(label("Inventory and log are stored in", "muted"), 0, 0)
        data.addWidget(ElidedLabel(data_folder, muted=False), 0, 1)
        layout.addLayout(data)

    def save(self) -> None:
        self._settings.excludes = self.excludes.toPlainText().splitlines()
        self.excludes.setPlainText("\n".join(self._settings.excludes))
        self._saved.setText("Saved")

    def _defaults(self) -> None:
        self.excludes.setPlainText("\n".join(DEFAULT_EXCLUDES))
        self.save()

    def _on_components(self, checked: bool) -> None:
        self._settings.list_components = checked

    def _on_restore(self) -> None:
        for item in self.hidden.selectedItems():
            self.restore_requested.emit(item.data(PATH_ROLE))

    def update_data(self, hidden: list[Project]) -> None:
        self._hidden_note.setVisible(not hidden)
        self.hidden.setVisible(bool(hidden))
        self._restore.setVisible(bool(hidden))
        self.hidden.clear()
        for project in hidden:
            item = QListWidgetItem(f"{project.name}   {project.path}")
            item.setData(PATH_ROLE, project.key)
            self.hidden.addItem(item)
