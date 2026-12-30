"""Details of one project."""

from __future__ import annotations

import os
from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..models import Project, Publication, Status
from . import theme
from .widgets import (
    button,
    card,
    clear_layout,
    format_date,
    format_size,
    label,
    show_error,
)


def _breakable(path: str) -> str:
    """Allow line breaks after separators; only for display, never for copying."""
    return path.replace("\\", "\\\u200b").replace("/", "/\u200b")


def git_summary(project: Project) -> list[tuple[str, str]]:
    git = project.git
    if not git.is_repo:
        return [("Git", "Not a Git repository")]
    if git.error:
        return [("Git", git.error)]
    work = []
    if git.conflicts:
        work.append(f"{git.conflicts} conflicted")
    if git.changed_files:
        work.append(f"{git.changed_files} changed")
    if git.ahead:
        work.append(f"{git.ahead} to push")
    if git.behind:
        work.append(f"{git.behind} to pull")
    rows = [("Branch", git.branch + ("" if git.has_commits else " (no commits yet)")),
            ("Changes", ", ".join(work) or "None")]
    if os.path.normcase(git.root) != os.path.normcase(project.path):
        rows.append(("Repository", _breakable(git.root)))
    rows.append(("GitHub", git.github_slug or "Not connected"))
    if git.remote_url and not git.github_slug:
        rows.append(("Remote", _breakable(git.remote_url)))
    return rows


class DetailsPanel(QWidget):
    refresh_requested = Signal(str)
    hide_requested = Signal(str)
    publish_requested = Signal(str)
    sync_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.project: Project | None = None
        self.last_publication: Callable[[str], Publication | None] = lambda _key: None
        self.setMinimumWidth(300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, layout = card()
        outer.addWidget(frame)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        self._body = QVBoxLayout(content)
        self._body.setContentsMargins(0, 0, 6, 0)
        self._body.setSpacing(10)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        self._refresh = button("Refresh", self._on_refresh)
        self._hide = button("Hide", self._on_hide)
        self._hide.setToolTip("Remove from the list. Files stay untouched.")
        self._open = button("Open folder", self._open_folder)
        self.publish_button = button("Publish to GitHub…", self._on_publish, primary=True)
        self.sync_button = button("Synchronize…", self._on_sync, primary=True)
        self._github = button("View on GitHub", self._open_github)
        rows = QGridLayout()
        for position, widget in enumerate((self._open, button("Copy path", self._copy_path),
                                           self._refresh, self._hide)):
            rows.addWidget(widget, position // 2, position % 2)
        rows.addWidget(self._github, 2, 0, 1, 2)
        rows.addWidget(self.publish_button, 3, 0, 1, 2)
        rows.addWidget(self.sync_button, 4, 0, 1, 2)
        layout.addLayout(rows)
        self.setVisible(False)

    def set_busy(self, busy: bool) -> None:
        self._refresh.setEnabled(not busy)
        self.publish_button.setEnabled(not busy)
        self.sync_button.setEnabled(not busy)

    def show_project(self, project: Project | None) -> None:
        self.project = project
        self.setVisible(project is not None)
        clear_layout(self._body)
        if project is None:
            return
        self._body.addWidget(label(project.name, "title", wrap=True))
        status = QHBoxLayout()
        mark = label()
        mark.setPixmap(theme.dot(theme.STATUS_COLOURS[project.status]).pixmap(14, 14))
        status.addWidget(mark)
        status.addWidget(label(project.status.value), 1)
        self._body.addLayout(status)

        published = self.last_publication(project.key)
        outcome = ""
        if published:
            outcome = format_date(published.timestamp)
            outcome += f" to {published.repository}" if published.succeeded \
                else f" failed: {published.message.splitlines()[0]}"
        rows = [("Location", _breakable(project.path)), ("Type", project.kind),
                ("Language", project.language or "Unknown"), ("Framework", project.framework or "None detected"),
                ("Also uses", ", ".join(project.technologies)),
                ("Detected by", ", ".join(project.markers) or "Registered by hand"),
                ("Modified", format_date(project.last_modified)),
                ("Size", f"{format_size(project.size_bytes)} in {project.file_count:,} "
                         f"file{'s' * (project.file_count != 1)}, without dependencies and build output"),
                *git_summary(project), ("Synchronization", project.sync_error),
                ("Published", outcome), ("Last checked", format_date(project.last_scanned))]
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, (name, value) in enumerate((n, v) for n, v in rows if v):
            grid.addWidget(label(name, "muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(label(value, wrap=True), row, 1)
        self._body.addLayout(grid)
        self._body.addStretch()
        self._open.setEnabled(not project.missing)
        self._github.setVisible(bool(project.git.github_slug))
        self.publish_button.setVisible(
            project.status in (Status.LOCAL_ONLY, Status.OTHER_REMOTE, Status.CONNECTED))
        self.sync_button.setVisible(bool(project.git.github_slug) and project.status in (
            Status.CHANGES_PENDING, Status.UP_TO_DATE, Status.SYNC_FAILED))

    def _open_folder(self) -> None:
        # Only ever a folder: opening a file path would run it.
        if self.project and os.path.isdir(self.project.path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.project.path))
        elif self.project:
            show_error(self, "Folder not found", f"{self.project.path} no longer exists.")

    def _open_github(self) -> None:
        if self.project and self.project.git.github_slug:
            QDesktopServices.openUrl(QUrl(f"https://github.com/{self.project.git.github_slug}"))

    def _copy_path(self) -> None:
        if self.project:
            QGuiApplication.clipboard().setText(self.project.path)

    def _on_publish(self) -> None:
        if self.project:
            self.publish_requested.emit(self.project.key)

    def _on_sync(self) -> None:
        if self.project:
            self.sync_requested.emit(self.project.key)

    def _on_refresh(self) -> None:
        if self.project:
            self.refresh_requested.emit(self.project.key)

    def _on_hide(self) -> None:
        if self.project:
            self.hide_requested.emit(self.project.key)
