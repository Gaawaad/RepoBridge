"""Colours, style sheet and icons."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from ..models import Status

ASSETS = (Path(__file__).parent / "assets").as_posix()

BACKGROUND, SURFACE, RAISED, BORDER = "#11151a", "#181e25", "#212932", "#2c3641"
TEXT, MUTED, ACCENT, ACCENT_TEXT = "#e7ebef", "#9aa7b4", "#3dbd9c", "#06231b"

STATUS_COLOURS = {
    Status.LOCAL_ONLY: "#9aa7b4",
    Status.CONNECTED: "#6aa9f4",
    Status.CHANGES_PENDING: "#e6b04c",
    Status.UP_TO_DATE: "#4cc38a",
    Status.SYNC_FAILED: "#f0766d",
    Status.OTHER_REMOTE: "#b698ee",
    Status.CHECK_FAILED: "#f0766d",
    Status.MISSING: "#f0766d",
}
# What takes up space, checked for colour-blind readers on SURFACE
STORAGE_COLOURS = {"source": "#338ced", "git": "#e76624", "generated": "#00a888"}
LEVEL_COLOURS = {"info": MUTED, "warning": "#e6b04c", "error": "#f0766d"}

_ICONS = {
    "dashboard": '<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" '
                 'rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" '
                 'height="5" rx="1"/>',
    "discover": '<circle cx="11" cy="11" r="7"/><path d="M16 16l5 5"/>',
    "projects": '<path d="M3 6a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
    "github": '<path d="M7 18a4.5 4.5 0 0 1-.5-9A6 6 0 0 1 18 8.5a4.8 4.8 0 0 1-.5 9.5"/>'
              '<path d="M12 21v-9M9 15l3-3 3 3"/>',
    "sync": '<path d="M20 11a8 8 0 0 0-14.3-4L3 9.5M3 4v5.5h5.5M4 13a8 8 0 0 0 14.3 4l2.7-2.5M21 20v-5.5h-5.5"/>',
    "assistant": '<path d="M12 3l2.2 6.3L20.5 12l-6.3 2.2L12 20.5l-2.2-6.3L3.5 12l6.3-2.7z"/>'
                 '<path d="M19 3v4M17 5h4"/>',
    "storage": '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6"/>'
               '<path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "settings": '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/>'
                '<circle cx="8" cy="17" r="2"/>',
    "app": '<path d="M4 8h11l-3-3M20 16H9l3 3"/>',
}

STYLE = f"""
* {{ font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QMessageBox, #page {{ background: {BACKGROUND}; }}
QToolTip {{ background: {RAISED}; border: 1px solid {BORDER}; padding: 4px; }}
#sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
#brand {{ font-size: 16px; font-weight: 600; }}
#title {{ font-size: 22px; font-weight: 600; }}
#heading {{ font-size: 14px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; }}
QPushButton {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {MUTED}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #66727f; background: {SURFACE}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: {ACCENT_TEXT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: #57cdae; }}
QPushButton#primary:disabled {{ background: #28574b; border-color: #28574b; color: #8fb3a8; }}
QPushButton#nav {{ background: transparent; border: 1px solid transparent; text-align: left; padding: 9px 12px;
    color: {MUTED}; }}
QPushButton#nav:hover {{ background: {RAISED}; color: {TEXT}; }}
QPushButton#nav:focus {{ border-color: {ACCENT}; }}
QPushButton#nav:checked {{ background: {RAISED}; color: {TEXT}; font-weight: 600; }}
QPushButton#tile {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 0; }}
QPushButton#tile:hover, QPushButton#tile:focus {{ border-color: {ACCENT}; }}
#tileValue {{ font-size: 26px; font-weight: 600; }}
QLineEdit, QComboBox, QPlainTextEdit {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 6px;
    padding: 7px 10px; selection-background-color: {ACCENT}; selection-color: {ACCENT_TEXT}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: 0; width: 22px; }}
QComboBox::down-arrow {{ image: url("{ASSETS}/chevron.svg"); width: 14px; height: 14px; }}
QCheckBox::indicator, QListWidget::indicator, QTreeWidget::indicator {{
    width: 15px; height: 15px; border: 1px solid {MUTED};
    border-radius: 4px; background: {BACKGROUND}; }}
QCheckBox::indicator:checked, QListWidget::indicator:checked, QTreeWidget::indicator:checked {{
    background: {ACCENT}; border-color: {ACCENT};
    image: url("{ASSETS}/check.svg"); }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {MUTED}; border-radius: 8px;
    background: {BACKGROUND}; }}
QRadioButton::indicator:checked {{ border-color: {ACCENT}; background: qradialgradient(cx: 0.5, cy: 0.5,
    radius: 0.5, fx: 0.5, fy: 0.5, stop: 0 {ACCENT}, stop: 0.5 {ACCENT}, stop: 0.6 {BACKGROUND},
    stop: 1 {BACKGROUND}); }}
QRadioButton:disabled, QCheckBox:disabled, QLabel:disabled, QLineEdit:disabled, QComboBox:disabled {{
    color: #66727f; }}
QTabWidget::pane {{ border: 0; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 14px; border: 0;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QCheckBox::indicator:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {RAISED}; border: 1px solid {BORDER};
    selection-background-color: {BORDER}; }}
QTableView, QListWidget, QTreeWidget {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; outline: 0;
    alternate-background-color: #1b222a; gridline-color: transparent; }}
QTableView::item, QListWidget::item, QTreeWidget::item {{ padding: 6px 8px; border: 0; }}
QTableView::item:selected, QListWidget::item:selected, QTreeWidget::item:selected {{
    background: #24443c; color: {TEXT}; }}
QMenu {{ background: {RAISED}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 26px; border-radius: 4px; }}
QMenu::item:selected {{ background: {BORDER}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 6px; }}
QPushButton::menu-indicator {{ image: url("{ASSETS}/chevron.svg"); width: 14px; height: 14px;
    subcontrol-position: right center; right: 8px; }}
QHeaderView::section {{ background: {SURFACE}; color: {MUTED}; border: 0; border-bottom: 1px solid {BORDER};
    padding: 8px; font-weight: 600; }}
QTableCornerButton::section {{ background: {SURFACE}; border: 0; }}
QProgressBar {{ background: {RAISED}; border: 0; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {BORDER}; border-radius: 5px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: #45525f; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
"""


def icon(name: str, colour: str = MUTED, size: int = 20) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{_ICONS[name]}</svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(pixmap.rect()))
    painter.end()
    return QIcon(pixmap)


def dot(colour: str) -> QIcon:
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(colour))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(5, 5, 14, 14)
    painter.end()
    return QIcon(pixmap)


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    for role, colour in (
        (QPalette.ColorRole.Window, BACKGROUND), (QPalette.ColorRole.Base, SURFACE),
        (QPalette.ColorRole.AlternateBase, RAISED), (QPalette.ColorRole.Button, RAISED),
        (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.WindowText, TEXT),
        (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.PlaceholderText, MUTED),
        (QPalette.ColorRole.Highlight, ACCENT), (QPalette.ColorRole.HighlightedText, ACCENT_TEXT),
    ):
        palette.setColor(role, QColor(colour))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    app.setWindowIcon(icon("app", ACCENT, 64))
