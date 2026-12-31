"""Table model, sorting and filtering for projects."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

from ..models import Project, Status
from . import theme
from .widgets import format_age, format_date, format_size, plain_tooltip

COLUMNS = ("Project", "Type", "Language", "Framework", "Status", "Branch", "Modified", "Size", "Location")
NAME, TYPE, LANGUAGE, FRAMEWORK, STATUS, BRANCH, MODIFIED, SIZE, LOCATION = range(9)

ANY = "All statuses"
ON_GITHUB = "On GitHub"
UNCOMMITTED = "Uncommitted changes"
STATUS_FILTERS = (ANY, ON_GITHUB, UNCOMMITTED, *(status.value for status in Status))


ACTIVE, FAVORITES, ARCHIVED, EVERYTHING = "Active projects", "Favorites", "Archived", "Everything"
GROUPS: dict[str, Callable[[Project], bool]] = {
    ACTIVE: lambda p: not p.archived,
    FAVORITES: lambda p: p.favorite and not p.archived,
    ARCHIVED: lambda p: p.archived,
    EVERYTHING: lambda p: True,
}


def matches_status(project: Project, choice: str) -> bool:
    if choice == ANY:
        return True
    if choice == ON_GITHUB:
        return bool(project.git.github_slug)
    if choice == UNCOMMITTED:
        return project.git.changed_files > 0
    return project.status == choice


class ProjectTable(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.projects: list[Project] = []
        self.restyle()

    def restyle(self) -> None:
        self._dots = {status: theme.dot(colour) for status, colour in theme.STATUS_COLOURS.items()}

    def replace(self, projects: list[Project]) -> None:
        self.beginResetModel()
        self.projects = projects
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(self.projects)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        project, column = self.projects[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(project, column)
        if role == Qt.ItemDataRole.DecorationRole and column == STATUS:
            return self._dots[project.status]
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == MODIFIED:
                return format_date(project.last_modified)
            if column == STATUS and project.git.error:
                return plain_tooltip(project.git.error)
            return plain_tooltip(project.path if column in (NAME, LOCATION)
                                 else self._text(project, column))
        if role == Qt.ItemDataRole.TextAlignmentRole and column == SIZE:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def _text(project: Project, column: int) -> str:
        name = f"★ {project.name}" if project.favorite else project.name
        return (name, project.kind, project.language, project.framework, project.status.value,
                project.git.branch, format_age(project.last_modified), format_size(project.size_bytes),
                project.path)[column]

    def sort_value(self, row: int, column: int):
        project = self.projects[row]
        if column == MODIFIED:
            return project.last_modified or 0.0
        if column == SIZE:
            return project.size_bytes
        if column == NAME:
            return project.name.casefold()
        return self._text(project, column).casefold()


class ProjectFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._words: list[str] = []
        self._language, self._status = "", ANY
        self._group = GROUPS[ACTIVE]

    def set_filter(self, text: str, language: str, status: str,
                   group: Callable[[Project], bool]) -> None:
        self.beginResetModel()
        self._words, self._language, self._status = text.casefold().split(), language, status
        self._group = group
        self.endResetModel()

    def filterAcceptsRow(self, row, _parent) -> bool:  # noqa: N802
        project = self.sourceModel().projects[row]
        if not self._group(project):
            return False
        if self._language and project.language != self._language:
            return False
        if not matches_status(project, self._status):
            return False
        text = " ".join((project.name, project.path, project.kind, project.language, project.framework,
                         project.git.github_slug, *project.technologies)).casefold()
        return all(word in text for word in self._words)

    def lessThan(self, left, right) -> bool:  # noqa: N802
        model = self.sourceModel()
        return model.sort_value(left.row(), left.column()) < model.sort_value(right.row(), right.column())
