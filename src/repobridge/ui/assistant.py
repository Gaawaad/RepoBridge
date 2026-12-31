"""What the publishing and synchronization windows share: background steps and the file list."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QDialog,
    QHeaderView,
    QProgressBar,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..publishing import FileEntry
from ..safety import Level
from . import theme
from .widgets import format_size, label, plain_tooltip
from .workers import TaskWorker

WAIT, PROBLEM = range(2)  # The first two pages of every such window

LEVELS = {Level.WARN: "warning", Level.BLOCK: "error"}  # Names in theme.LEVEL_COLOURS


def new_page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    return page, layout


class TaskDialog(QDialog):
    """A window whose steps run in the background. Subclasses add ``pages`` and ``close_button``."""

    pages: QStackedWidget

    def __init__(self, database_path: str, parent=None):
        super().__init__(parent)
        self._database_path = database_path
        self._worker: TaskWorker | None = None
        self._closing = False

    def _show(self, index: int) -> None:
        raise NotImplementedError

    def _nothing_loaded(self) -> bool:
        """Whether cancelling now leaves nothing to return to."""
        return self.prepared is None

    def _wait_page(self) -> QWidget:
        page, layout = new_page()
        layout.addStretch()
        self.progress_text = label("", "heading")
        self.progress_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        layout.addWidget(self.progress_text)
        layout.addWidget(self.bar)
        layout.addStretch()
        return page

    def _problem_page(self) -> QWidget:
        page, layout = new_page()
        self.problem = label("", wrap=True)
        self.problem.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.problem)
        layout.addStretch()
        return page

    def reject(self) -> None:
        if self._worker:
            self._closing = self._nothing_loaded()  # Later steps return to where they started
            self._worker.cancel()
            self.close_button.setEnabled(False)
            self.progress_text.setText("Cancelling…")
        else:
            super().reject()

    # --- Background work ------------------------------------------------------------------

    def _run(self, action, on_done: Callable, on_failed: Callable[[str], None]) -> None:
        self._show(WAIT)
        self.bar.setRange(0, 0)
        worker = TaskWorker(self._database_path, action, self)
        self._worker = worker

        def finish(handler, value) -> None:
            self._worker = None
            if self._closing:
                super(TaskDialog, self).reject()
            else:
                handler(value)

        worker.progressed.connect(self._on_progress)
        worker.completed.connect(lambda value: finish(on_done, value))
        worker.failed.connect(lambda text: finish(on_failed, text))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_progress(self, text: str, percent: int) -> None:
        if not self.close_button.isEnabled():
            return  # Keep showing that it is being cancelled
        self.progress_text.setText(text)
        self.bar.setRange(0, 0 if percent < 0 else 100)
        self.bar.setValue(max(percent, 0))

    def _cannot(self, text: str) -> None:
        self.problem.setText(text)
        self._show(PROBLEM)


class FileTree(QTreeWidget):
    """Files with a tick each. Flagged ones start unticked, blocked ones cannot be ticked."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setHeaderLabels(["File", "Change", "Size", "Note"])
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(False)
        for column, width in ((1, 80), (2, 80), (3, 300)):
            self.setColumnWidth(column, width)
        self.itemChanged.connect(self._on_item_changed)
        self._decisions: dict[str, bool] = {}

    def fill(self, files: list[FileEntry]) -> None:
        self.blockSignals(True)
        self.clear()
        items = []
        for entry in files:
            note = entry.finding.reason if entry.finding else ""
            item = QTreeWidgetItem([entry.path, entry.change,
                                    "" if entry.change == "Deleted" else format_size(entry.size), note])
            item.setData(0, Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(0, plain_tooltip(entry.path))
            item.setToolTip(3, plain_tooltip(note))
            if entry.level is Level.BLOCK:
                item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                item.setText(3, f"Blocked: {note}")
                item.setToolTip(3, plain_tooltip(f"Cannot be published. {note}"))
            else:
                wanted = self._decisions.get(entry.path, entry.level is Level.OK)
                item.setCheckState(0, Qt.CheckState.Checked if wanted else Qt.CheckState.Unchecked)
            if entry.level in LEVELS:
                item.setForeground(3, QBrush(QColor(theme.LEVEL_COLOURS[LEVELS[entry.level]])))
            items.append(item)
        self.addTopLevelItems(items)
        self.blockSignals(False)

    def items(self) -> list[QTreeWidgetItem]:
        return [self.topLevelItem(row) for row in range(self.topLevelItemCount())]

    def selected(self) -> list[FileEntry]:
        return [item.data(0, Qt.ItemDataRole.UserRole) for item in self.items()
                if item.checkState(0) == Qt.CheckState.Checked]

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 0:
            entry = item.data(0, Qt.ItemDataRole.UserRole)
            self._decisions[entry.path] = item.checkState(0) == Qt.CheckState.Checked
            self.changed.emit()

    def select_all(self, checked: bool) -> None:
        self.blockSignals(True)
        for item in self.items():
            entry = item.data(0, Qt.ItemDataRole.UserRole)
            wanted = checked and entry.level is Level.OK
            self._decisions[entry.path] = wanted
            item.setCheckState(0, Qt.CheckState.Checked if wanted else Qt.CheckState.Unchecked)
        self.blockSignals(False)
        self.changed.emit()
