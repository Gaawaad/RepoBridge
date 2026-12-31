"""What projects take up on disk, and projects that exist more than once."""

from __future__ import annotations

import os
from collections import Counter

from PySide6.QtCore import QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QProgressBar,
    QStackedWidget,
    QStyledItemDelegate,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..duplicates import DuplicateGroup
from ..models import Project
from ..storage import Usage, outermost
from . import theme
from .repositories import SORT, SortedItem
from .widgets import EmptyState, button, card, format_age, format_size, label, page_layout, plain_tooltip

KEY = Qt.ItemDataRole.UserRole
PARTS = Qt.ItemDataRole.UserRole + 2
SERIES = (("source", "Your files"), ("git", "Git history"), ("generated", "Generated folders"))
PROJECT, BAR, TOTAL, SOURCE, GIT, GENERATED = range(6)


class BarDelegate(QStyledItemDelegate):
    """One stacked bar per row, all on the same scale."""

    HEIGHT, GAP, RADIUS = 14, 2, 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.largest = 1

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(120, 34)

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        parts = index.data(PARTS)
        if not parts:
            return
        area = QRectF(option.rect).adjusted(8, 0, -8, 0)
        top = area.center().y() - self.HEIGHT / 2
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        left, visible = area.left(), [(name, size) for name, size in parts if size]
        for number, (name, size) in enumerate(visible):
            width = max(1.0, area.width() * size / self.largest)
            last = number == len(visible) - 1
            shape = QRectF(left, top, max(1.0, width - (0 if last else self.GAP)), self.HEIGHT)
            painter.setBrush(QColor(theme.STORAGE_COLOURS[name]))
            if last and shape.width() > 2 * self.RADIUS:  # Only the end of the bar is round
                path = QPainterPath()
                path.setFillRule(Qt.FillRule.WindingFill)  # The two shapes overlap
                path.addRoundedRect(shape, self.RADIUS, self.RADIUS)
                path.addRect(shape.adjusted(0, 0, -self.RADIUS, 0))
                painter.drawPath(path)
            else:
                painter.drawRect(shape)
            left += width
        painter.restore()


class StoragePage(QWidget):
    measure_requested = Signal()
    duplicates_requested = Signal()
    cancel_requested = Signal()
    project_requested = Signal(str)
    archive_requested = Signal(str, bool)

    def __init__(self):
        super().__init__()
        self._projects: dict[str, Project] = {}
        self._groups: list[DuplicateGroup] | None = None
        layout, _ = page_layout(self, "Storage", "RepoBridge only shows what it finds. It never deletes your files.")
        row = QHBoxLayout()
        self.progress_text = label("", "muted")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.cancel = button("Cancel", self.cancel_requested.emit)
        row.addWidget(self.progress_text, 1)
        row.addWidget(self.bar, 1)
        row.addWidget(self.cancel)
        self.progress = QWidget()
        row.setContentsMargins(0, 0, 0, 0)
        self.progress.setLayout(row)
        layout.addWidget(self.progress)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._usage_tab(), "Storage use")
        self.tabs.addTab(self._duplicates_tab(), "Duplicates")
        layout.addWidget(self.tabs, 1)
        self.set_busy(False)

    # --- Storage use ----------------------------------------------------------------------

    def _usage_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(12)
        self.usage_empty = EmptyState("Not measured yet",
                                      "See how much space your files, Git's history and generated folders such as "
                                      "node_modules take up.", "Measure now", self.measure_requested.emit)
        self.usage_stack = QStackedWidget()
        self.usage_stack.addWidget(self.usage_empty)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.totals = {}
        for name, title in SERIES:  # The tiles are also the legend of the bars
            frame, inner = card()
            inner.setSpacing(2)
            self.totals[name] = label("", "tileValue")
            inner.addWidget(self.totals[name])
            legend = QHBoxLayout()
            legend.setSpacing(8)
            swatch = label()
            swatch.setFixedSize(12, 12)
            swatch.setStyleSheet(f"background: {theme.STORAGE_COLOURS[name]}; border-radius: 3px")
            legend.addWidget(swatch)
            legend.addWidget(label(title, "muted"), 1)
            inner.addLayout(legend)
            tiles.addWidget(frame)
        body.addLayout(tiles)
        self.usage = QTreeWidget()
        self.usage.setHeaderLabels(["Project", "", "Total", *(title for _, title in SERIES)])
        self.usage.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.bars = BarDelegate(self.usage)
        self.usage.setItemDelegateForColumn(BAR, self.bars)
        header = self.usage.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(BAR, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(70)
        for column, width in ((PROJECT, 190), (TOTAL, 80), (SOURCE, 85), (GIT, 95), (GENERATED, 145)):
            self.usage.setColumnWidth(column, width)
        self.usage.setSortingEnabled(True)
        self.usage.sortByColumn(TOTAL, Qt.SortOrder.DescendingOrder)
        self.usage.itemSelectionChanged.connect(self._update_buttons)
        body.addWidget(self.usage, 1)
        row = QHBoxLayout()
        self.measure = button("Measure again", self.measure_requested.emit)
        self.usage_show = button("Show project", lambda: self._show(self.usage))
        self.usage_open = button("Open folder", lambda: self._open(self.usage))
        self.usage_note = label("", "muted", wrap=True)
        for widget in (self.measure, self.usage_show, self.usage_open):
            row.addWidget(widget)
        row.addWidget(self.usage_note, 1)
        body.addLayout(row)
        self.usage_stack.addWidget(content)
        layout.addWidget(self.usage_stack, 1)
        return page

    def update_data(self, projects: list[Project], usage: dict[str, Usage]) -> None:
        self._projects = {p.key: p for p in projects}
        measured = [p for p in projects if p.key in usage and not p.missing]
        self.usage_empty.setEnabled(bool(projects))
        self.usage_stack.setCurrentIndex(1 if measured else 0)
        counted = outermost(measured)
        for name, value in self.totals.items():
            value.setText(format_size(sum(getattr(usage[p.key], name) for p in counted)))
        self.bars.largest = max((usage[p.key].total for p in measured), default=1) or 1
        opened = {item.data(PROJECT, KEY) for item in self._top(self.usage) if item.isExpanded()}
        chosen = self._key(self.usage)
        self.usage.setSortingEnabled(False)
        self.usage.clear()
        names = Counter(p.name for p in measured)
        for project in measured:
            found = usage[project.key]
            sizes = (found.total, found.source, found.git, found.generated)
            name = project.name if names[project.name] == 1 else f"{project.name} ({os.path.basename(project.path)})"
            item = SortedItem([name, "", *map(format_size, sizes)])
            item.setData(PROJECT, KEY, project.key)
            item.setToolTip(PROJECT, plain_tooltip(project.path))
            item.setData(BAR, PARTS, [(name, getattr(found, name)) for name, _ in SERIES])
            item.setData(BAR, SORT, found.total)
            item.setToolTip(BAR, plain_tooltip(f"{project.name}: " + ", ".join(
                f"{title.lower()} {format_size(getattr(found, name))}" for name, title in SERIES)))
            for column, size in zip((TOTAL, SOURCE, GIT, GENERATED), sizes, strict=True):
                item.setData(column, SORT, size)
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for name, size in found.folders:
                child = SortedItem([name, "", format_size(size), "", "", format_size(size)])
                child.setData(PROJECT, KEY, project.key)
                child.setToolTip(PROJECT, plain_tooltip(os.path.join(project.path, name)))
                for column in (TOTAL, GENERATED):
                    child.setData(column, SORT, size)
                    child.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item.addChild(child)
            self.usage.addTopLevelItem(item)
            item.setExpanded(project.key in opened)
            if project.key == chosen:
                self.usage.setCurrentItem(item)
        self.usage.setSortingEnabled(True)
        notes = []
        if measured:
            notes.append(f"Measured {format_age(min(usage[p.key].measured for p in measured)).lower()}.")
        if missing := sum(not p.missing for p in projects) - len(measured):
            notes.append(f"{missing} project{'s' * (missing != 1)} not measured yet.")
        if len(counted) < len(measured):
            notes.append("Projects inside another one count once in the totals.")
        if unreadable := sum(usage[p.key].unreadable for p in counted):
            notes.append(f"{unreadable} item{'s' * (unreadable != 1)} could not be read.")
        self.usage_note.setText(" ".join(notes))
        self._fill_duplicates()
        self._update_buttons()

    # --- Duplicates -----------------------------------------------------------------------

    def _duplicates_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(12)
        self.duplicates_stack = QStackedWidget()
        self.duplicates_empty = EmptyState(
            "Find projects you have more than once",
            "Compares files, GitHub repositories, Git histories and names. Archive the copies you no longer need.",
            "Find duplicates", self.duplicates_requested.emit)
        self.none_found = EmptyState("No duplicates found", "Every project in your list looks different.",
                                     "Search again", self.duplicates_requested.emit)
        self.duplicates_stack.addWidget(self.duplicates_empty)
        self.duplicates_stack.addWidget(self.none_found)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        self.duplicates = QTreeWidget()
        self.duplicates.setHeaderLabels(["Project", "Modified", "Status", "Size", "Location"])
        self.duplicates.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        for column, width in enumerate((200, 110, 135, 80)):
            self.duplicates.setColumnWidth(column, width)
        self.duplicates.itemSelectionChanged.connect(self._update_buttons)
        body.addWidget(self.duplicates, 1)
        row = QHBoxLayout()
        self.search_again = button("Search again", self.duplicates_requested.emit)
        self.copy_show = button("Show project", lambda: self._show(self.duplicates))
        self.copy_open = button("Open folder", lambda: self._open(self.duplicates))
        self.copy_archive = button("Archive", self._archive)
        for widget in (self.search_again, self.copy_show, self.copy_open, self.copy_archive):
            row.addWidget(widget)
        row.addStretch()
        body.addLayout(row)
        self.duplicates_stack.addWidget(content)
        layout.addWidget(self.duplicates_stack, 1)
        return page

    def show_duplicates(self, groups: list[DuplicateGroup]) -> None:
        self._groups = groups
        self._fill_duplicates()

    def _fill_duplicates(self) -> None:
        chosen = self._key(self.duplicates)
        self.duplicates.clear()
        for group in self._groups or ():
            members = [self._projects[key] for key in group.keys if key in self._projects]
            if len(members) < 2:
                continue
            top = QTreeWidgetItem([f"{group.reason} ({len(members)} projects)" if group.certain
                                   else f"Possible: {group.reason[0].lower()}{group.reason[1:]}"])
            top.setToolTip(PROJECT, plain_tooltip(group.reason))
            self.duplicates.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)
            for project in sorted(members, key=lambda p: -(p.last_modified or 0)):
                item = QTreeWidgetItem([project.name, format_age(project.last_modified),
                                        "Archived" if project.archived else project.status.value,
                                        format_size(project.size_bytes), project.path])
                item.setData(PROJECT, KEY, project.key)
                item.setToolTip(4, plain_tooltip(project.path))
                top.addChild(item)
                if project.key == chosen:
                    self.duplicates.setCurrentItem(item)
            top.setExpanded(True)
        self.duplicates_stack.setCurrentIndex(
            0 if self._groups is None else 2 if self.duplicates.topLevelItemCount() else 1)
        self._update_buttons()

    # --- Shared ---------------------------------------------------------------------------

    def set_busy(self, busy: bool, message: str = "") -> None:
        self.progress.setVisible(busy)
        self.progress_text.setText(message)
        self.bar.setRange(0, 0)
        for widget in (self.measure, self.search_again, self.duplicates_empty, self.none_found):
            widget.setEnabled(not busy)
        self.usage_empty.setEnabled(not busy and bool(self._projects))

    def show_progress(self, message: str, percent: int) -> None:
        self.progress_text.setText(message)
        self.bar.setRange(0, 0 if percent < 0 else 100)
        self.bar.setValue(max(percent, 0))

    @staticmethod
    def _top(tree: QTreeWidget) -> list[QTreeWidgetItem]:
        return [tree.topLevelItem(row) for row in range(tree.topLevelItemCount())]

    @staticmethod
    def _key(tree: QTreeWidget) -> str:
        items = tree.selectedItems()
        return (items[0].data(PROJECT, KEY) or "") if items else ""

    def _update_buttons(self) -> None:
        if not hasattr(self, "copy_archive"):
            return  # Still being built
        for widget in (self.usage_show, self.usage_open):
            widget.setEnabled(bool(self._key(self.usage)))
        project = self._projects.get(self._key(self.duplicates))
        for widget in (self.copy_show, self.copy_open, self.copy_archive):
            widget.setEnabled(project is not None)
        self.copy_archive.setText("Take out of the archive" if project and project.archived else "Archive")

    def _show(self, tree: QTreeWidget) -> None:
        if key := self._key(tree):
            self.project_requested.emit(key)

    def _open(self, tree: QTreeWidget) -> None:
        project = self._projects.get(self._key(tree))
        if project and os.path.isdir(project.path):  # Only ever a folder: opening a file would run it
            QDesktopServices.openUrl(QUrl.fromLocalFile(project.path))

    def _archive(self) -> None:
        if project := self._projects.get(self._key(self.duplicates)):
            self.archive_requested.emit(project.key, not project.archived)
