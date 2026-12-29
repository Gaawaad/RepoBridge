"""Small shared widgets and text formatting.

Names and paths come from scanned folders, so every label is forced to plain text: Qt would
otherwise render HTML found in a project name.
"""

from __future__ import annotations

import time
from datetime import datetime
from html import escape

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text: str, on_click, primary: bool = False) -> QPushButton:
    widget = QPushButton(text)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(lambda: on_click())
    return widget


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    return frame, layout


def page_layout(page: QWidget, title: str, subtitle: str = "") -> tuple[QVBoxLayout, QHBoxLayout]:
    """Standard page frame; returns the body layout and the header row for buttons."""
    page.setObjectName("page")
    page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(14)
    header = QHBoxLayout()
    texts = QVBoxLayout()
    texts.setSpacing(2)
    texts.addWidget(label(title, "title"))
    if subtitle:
        texts.addWidget(label(subtitle, "muted"))
    header.addLayout(texts, 1)
    layout.addLayout(header)
    return layout, header


class ElidedLabel(QWidget):
    """One line that shortens in the middle, which keeps both ends of a path visible."""

    def __init__(self, text: str = "", muted: bool = True):
        super().__init__()
        self._text, self._muted = "", muted
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802 (Qt naming)
        self._text = text
        self.setToolTip(plain_tooltip(text))
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(80, self.fontMetrics().height() + 4)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setPen(theme.MUTED if self._muted else theme.TEXT)
        text = self.fontMetrics().elidedText(self._text, Qt.TextElideMode.ElideMiddle, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class EmptyState(QWidget):
    def __init__(self, title: str, text: str, action: str = "", on_click=None):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addStretch()
        for widget in (label(title, "heading"), label(text, "muted", wrap=True)):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(widget)
        if action:
            layout.addSpacing(8)
            layout.addWidget(button(action, on_click, primary=True), 0, Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()


def show_error(parent: QWidget, title: str, text: str) -> None:
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.open()  # Not exec(): never block background results


def plain_tooltip(text: str) -> str:
    return f"<qt>{escape(text)}</qt>" if text else ""


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" or value >= 100 else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def format_date(timestamp: float | None) -> str:
    if not timestamp:
        return "Unknown"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "Unknown"


def format_age(timestamp: float | None) -> str:
    if not timestamp:
        return "Unknown"
    seconds = time.time() - timestamp
    if seconds < 60:
        return "Just now"
    for limit, size, unit in ((3600, 60, "minute"), (86400, 3600, "hour"), (30 * 86400, 86400, "day")):
        if seconds < limit:
            count = int(seconds // size)
            return f"{count} {unit}{'s' * (count != 1)} ago"
    return format_date(timestamp)[:10]


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())
