"""The user's repositories on GitHub, and the window that copies one to this computer."""

from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..cloning import folder_problem, parse_slug
from ..github import Account, Repository
from ..models import Collection, Project
from .assistant import TaskDialog, new_page
from .widgets import EmptyState, button, format_age, format_size, label, plain_tooltip

NAME, VISIBILITY, PUSHED, SIZE, LOCAL = range(5)
SLUG = Qt.ItemDataRole.UserRole
SORT = Qt.ItemDataRole.UserRole + 1
FILTERS = ("All repositories", "Not on this PC", "On this PC", "Private", "Public", "Archived on GitHub")
HERE = "On this PC"


def pushed_time(repository: Repository) -> float:
    try:
        return datetime.fromisoformat(repository.pushed_at).timestamp()
    except (ValueError, OSError, OverflowError):
        return 0.0


class SortedItem(QTreeWidgetItem):
    """Sorts by a stored value where there is one, otherwise by its text."""

    def __lt__(self, other) -> bool:
        column = self.treeWidget().sortColumn()
        mine, theirs = self.data(column, SORT), other.data(column, SORT)
        if mine is not None and theirs is not None:
            return mine < theirs
        return self.text(column).casefold() < other.text(column).casefold()


class RepositoriesTab(QWidget):
    load_requested = Signal()
    clone_requested = Signal(str)  # Empty: ask for the address
    project_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self._repositories: list[Repository] | None = None
        self._local: dict[str, Project] = {}
        self._busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(10)
        row = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search repositories")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill)
        self.filter = QComboBox()
        self.filter.setAccessibleName("Repository filter")
        self.filter.addItems(FILTERS)
        self.filter.currentIndexChanged.connect(self._fill)
        self.count = label("", "muted")
        self.reload_button = button("Reload", self.load_requested.emit)
        row.addWidget(self.search, 1)
        for widget in (self.filter, self.count, self.reload_button):
            row.addWidget(widget)
        layout.addLayout(row)

        self.stack = QStackedWidget()
        self.empty = EmptyState("Your repositories are not loaded yet",
                                "See everything you can reach on GitHub, and which of it is on this computer.",
                                "Load my repositories", self.load_requested.emit)
        self.stack.addWidget(self.empty)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Repository", "Visibility", "Last push", "Size", "On this PC"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.list.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for column, width in ((NAME, 250), (VISIBILITY, 130), (PUSHED, 110), (SIZE, 80)):
            self.list.setColumnWidth(column, width)
        self.list.setSortingEnabled(True)
        self.list.sortByColumn(PUSHED, Qt.SortOrder.DescendingOrder)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.stack.addWidget(self.list)
        self.stack.addWidget(EmptyState("Nothing matches", "Try a shorter search or another filter."))
        layout.addWidget(self.stack, 1)

        actions = QHBoxLayout()
        self.clone_button = button("Clone to this PC…", self._clone, primary=True)
        self.show_button = button("Show project", self._show)
        self.open_button = button("Open on GitHub", self._open)
        self.address_button = button("Clone by address…", lambda: self.clone_requested.emit(""))
        for widget in (self.clone_button, self.show_button, self.open_button):
            actions.addWidget(widget)
        actions.addStretch()
        actions.addWidget(self.address_button)
        layout.addLayout(actions)
        self._fill()

    def show_repositories(self, repositories: list[Repository] | None) -> None:
        self._repositories = repositories
        self._fill()

    def update_data(self, projects: list[Project]) -> None:
        self._local = {}
        for project in projects:
            if project.git.github_slug and not project.missing:
                self._local.setdefault(project.git.github_slug.lower(), project)
        self._fill()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (self.reload_button, self.address_button, self.empty):
            widget.setEnabled(not busy)
        self._update_buttons()

    def _matches(self, repository: Repository) -> bool:
        here = repository.slug.lower() in self._local
        wanted = (True, not here, here, repository.private, not repository.private,
                  repository.archived)[self.filter.currentIndex()]
        text = f"{repository.slug} {repository.description}".casefold()
        return wanted and all(word in text for word in self.search.text().casefold().split())

    def _fill(self) -> None:
        loaded = self._repositories is not None
        for widget in (self.search, self.filter, self.count, self.reload_button):
            widget.setVisible(loaded)
        chosen = self._slug()
        self.list.setSortingEnabled(False)
        self.list.clear()
        shown = [r for r in self._repositories or () if self._matches(r)]
        for repository in shown:
            project = self._local.get(repository.slug.lower())
            pushed = pushed_time(repository)
            notes = [text for text, on in (("fork", repository.fork), ("archived", repository.archived)) if on]
            item = SortedItem([repository.slug, ", ".join(["Private" if repository.private else "Public", *notes]),
                               format_age(pushed) if pushed else "Never", format_size(repository.size_kb * 1024),
                               project.path if project else "No"])
            item.setData(PUSHED, SORT, pushed)
            item.setData(SIZE, SORT, repository.size_kb)
            item.setData(NAME, SLUG, repository.slug)
            item.setTextAlignment(SIZE, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setToolTip(NAME, plain_tooltip(repository.description or repository.slug))
            item.setToolTip(LOCAL, plain_tooltip(project.path if project else ""))
            self.list.addTopLevelItem(item)
            if repository.slug == chosen:
                self.list.setCurrentItem(item)
        self.list.setSortingEnabled(True)
        self.count.setText(f"{len(shown)} of {len(self._repositories or ())}")
        self.stack.setCurrentIndex(0 if not loaded else 1 if shown else 2)
        self._update_buttons()

    def _slug(self) -> str:
        items = self.list.selectedItems()
        return items[0].data(NAME, SLUG) if items else ""

    def _update_buttons(self) -> None:
        slug = self._slug()
        here = slug.lower() in self._local
        self.clone_button.setEnabled(bool(slug) and not self._busy)
        self.show_button.setEnabled(here)
        self.open_button.setEnabled(bool(slug))

    def _clone(self) -> None:
        if self._slug():
            self.clone_requested.emit(self._slug())

    def _show(self) -> None:
        if project := self._local.get(self._slug().lower()):
            self.project_requested.emit(project.key)

    def _open(self) -> None:
        if self._slug():
            QDesktopServices.openUrl(QUrl(f"https://github.com/{self._slug()}"))


FORM = 2


class CloneDialog(TaskDialog):
    cloned = Signal(str)  # Project key

    def __init__(self, slug: str, folder: str, collections: list[Collection], existing: str, database_path: str,
                 account: Account, parent=None):
        """``existing`` is where a copy is already, if there is one."""
        super().__init__(database_path, parent)
        self._account = account
        self.setWindowTitle("Clone a repository to this computer")
        self.setModal(True)
        self.resize(620, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        self.pages = QStackedWidget()
        for page in (self._wait_page(), self._problem_page(), self._form(slug, folder, collections, existing)):
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)
        row = QHBoxLayout()
        self.hint = label("", "muted", wrap=True)
        row.addWidget(self.hint, 1)
        self.close_button = button("Cancel", self.reject)
        self.close_button.setAutoDefault(False)
        self.back_button = button("Back", lambda: self._show(FORM))
        self.clone_button = button("Clone", self._clone, primary=True)
        self.clone_button.setDefault(True)
        for widget in (self.close_button, self.back_button, self.clone_button):
            row.addWidget(widget)
        layout.addLayout(row)
        self._show(FORM)
        self._check()

    def _form(self, slug: str, folder: str, collections: list[Collection], existing: str) -> QWidget:
        page, layout = new_page()
        grid = QGridLayout()
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        self.address = QLineEdit(slug, placeholderText="owner/name or https://github.com/owner/name")
        self.folder = QLineEdit(folder or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation))
        self.name = QLineEdit(slug.rpartition("/")[2])
        self.collection = QComboBox()
        self.collection.addItem("None", None)
        for collection in collections:
            self.collection.addItem(collection.name, collection.id)
        browse = button("Browse…", self._browse)
        browse.setAutoDefault(False)
        for row, (text, widget) in enumerate((("Repository", self.address), ("Copy into", self.folder),
                                              ("Folder name", self.name), ("Collection", self.collection))):
            grid.addWidget(label(text, "muted"), row, 0)
            grid.addWidget(widget, row, 1)
            widget.setAccessibleName(text)
        grid.addWidget(browse, 1, 2)
        layout.addLayout(grid)
        note = "Copies the files and their Git history. RepoBridge runs and installs nothing from the repository."
        if existing:
            note = f"You already have a copy in {existing}. This makes a second one.\n\n{note}"
        layout.addWidget(label(note, "muted", wrap=True))
        layout.addStretch()
        self.address.textChanged.connect(self._on_address)
        self.folder.textChanged.connect(self._check)
        self.name.textChanged.connect(self._check)
        return page

    def _show(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.clone_button.setVisible(index == FORM)
        self.back_button.setVisible(index == 1)
        self.hint.setVisible(index == FORM)
        self.close_button.setEnabled(True)

    def _nothing_loaded(self) -> bool:
        return False  # Cancelling leads back to the form

    def _browse(self) -> None:
        if path := QFileDialog.getExistingDirectory(self, "Choose where to put the copy", self.folder.text()):
            self.folder.setText(os.path.normpath(path))

    def _on_address(self, text: str) -> None:
        if slug := parse_slug(text):
            self.name.setText(slug.rpartition("/")[2])
        self._check()

    def _check(self) -> None:
        slug, name = parse_slug(self.address.text()), self.name.text().strip()
        problem = "Enter a GitHub repository as owner/name or its web address." if not slug \
            else folder_problem(self.folder.text().strip(), name)
        self.hint.setText(problem or f"Creates {os.path.join(self.folder.text().strip(), name)}")
        self.clone_button.setEnabled(not problem)

    def _clone(self) -> None:
        slug, folder, name = parse_slug(self.address.text()), self.folder.text().strip(), self.name.text().strip()
        account, collection = self._account, self.collection.currentData()

        def done(project: Project) -> None:
            self.accept()
            self.cloned.emit(project.key)

        def failed(text: str) -> None:
            if text.startswith("Cancelled"):
                self._show(FORM)
                self._check()
            else:
                self._cannot(text)

        self._run(lambda inventory, report, cancelled: inventory.clone(
            slug, folder, name, account, report, cancelled, collection), done, failed)
