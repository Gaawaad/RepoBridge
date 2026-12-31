"""Colours, style sheet and icons."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from ..models import Status

ASSETS = (Path(__file__).parent / "assets").as_posix()

DARK, LIGHT, SYSTEM = "dark", "light", "system"

# Every colour of a theme, by the name it has in this module.
_THEMES = {
    DARK: {
        "BACKGROUND": "#11151a", "SURFACE": "#181e25", "RAISED": "#212932", "BORDER": "#2c3641",
        "TEXT": "#e7ebef", "MUTED": "#9aa7b4", "DISABLED": "#66727f",
        "ACCENT": "#3dbd9c", "ACCENT_TEXT": "#06231b", "ACCENT_HOVER": "#57cdae",
        "ACCENT_OFF": "#28574b", "ACCENT_OFF_TEXT": "#8fb3a8",
        "SELECTED": "#24443c", "STRIPE": "#1b222a", "HANDLE": "#45525f",
    },
    LIGHT: {
        "BACKGROUND": "#f3f5f7", "SURFACE": "#ffffff", "RAISED": "#eceff2", "BORDER": "#d0d7de",
        "TEXT": "#1a2129", "MUTED": "#55626f", "DISABLED": "#8b96a1",
        "ACCENT": "#0e775d", "ACCENT_TEXT": "#ffffff", "ACCENT_HOVER": "#0b644e",
        "ACCENT_OFF": "#a3cbbf", "ACCENT_OFF_TEXT": "#f5faf8",
        "SELECTED": "#d3ebe3", "STRIPE": "#f8f9fb", "HANDLE": "#aeb8c2",
    },
}
_GREY, _BLUE, _AMBER, _GREEN, _RED, _VIOLET = range(6)
_SIGNALS = {DARK: ("#9aa7b4", "#6aa9f4", "#e6b04c", "#4cc38a", "#f0766d", "#b698ee"),
            LIGHT: ("#66727f", "#1f6fd1", "#96600a", "#16804d", "#c2352b", "#7650c4")}
# What takes up space, checked for colour-blind readers on SURFACE of each theme
_STORAGE = {DARK: ("#338ced", "#e76624", "#00a888"), LIGHT: ("#257de0", "#e0601c", "#00946f")}

current = DARK
BACKGROUND = SURFACE = RAISED = BORDER = TEXT = MUTED = DISABLED = ACCENT = ACCENT_TEXT = ""
STATUS_COLOURS: dict[Status, str] = {}
LEVEL_COLOURS: dict[str, str] = {}
STORAGE_COLOURS: dict[str, str] = {}


def use(name: str) -> None:
    """Set the colours above. Read them when painting, never at import."""
    global current
    current = name
    globals().update(_THEMES[name])
    signal = _SIGNALS[name]
    STATUS_COLOURS.update({
        Status.LOCAL_ONLY: signal[_GREY], Status.CONNECTED: signal[_BLUE], Status.CHANGES_PENDING: signal[_AMBER],
        Status.UP_TO_DATE: signal[_GREEN], Status.SYNC_FAILED: signal[_RED], Status.OTHER_REMOTE: signal[_VIOLET],
        Status.CHECK_FAILED: signal[_RED], Status.MISSING: signal[_RED]})
    LEVEL_COLOURS.update(info=MUTED, warning=signal[_AMBER], error=signal[_RED])
    STORAGE_COLOURS.update(zip(("source", "git", "generated"), _STORAGE[name], strict=True))


use(DARK)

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

def style() -> str:
    c = _THEMES[current]
    return f"""
* {{ font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QMessageBox, #page {{ background: {BACKGROUND}; }}
QToolTip {{ background: {RAISED}; border: 1px solid {BORDER}; padding: 4px; }}
#sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
#brand {{ font-size: 16px; font-weight: 600; }}
#title {{ font-size: 22px; font-weight: 600; }}
#heading {{ font-size: 14px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#error {{ color: {LEVEL_COLOURS["error"]}; }}
#warning {{ color: {LEVEL_COLOURS["warning"]}; }}
#strongWarning {{ color: {LEVEL_COLOURS["warning"]}; font-weight: 600; }}
#source, #git, #generated {{ border-radius: 3px; }}
#source {{ background: {STORAGE_COLOURS["source"]}; }}
#git {{ background: {STORAGE_COLOURS["git"]}; }}
#generated {{ background: {STORAGE_COLOURS["generated"]}; }}
#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; }}
QPushButton {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {MUTED}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {DISABLED}; background: {SURFACE}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: {ACCENT_TEXT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {c["ACCENT_HOVER"]}; }}
QPushButton#primary:disabled {{ background: {c["ACCENT_OFF"]}; border-color: {c["ACCENT_OFF"]};
    color: {c["ACCENT_OFF_TEXT"]}; }}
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
QComboBox::down-arrow {{ image: url("{ASSETS}/chevron-{current}.svg"); width: 14px; height: 14px; }}
QCheckBox::indicator, QListWidget::indicator, QTreeWidget::indicator {{
    width: 15px; height: 15px; border: 1px solid {MUTED};
    border-radius: 4px; background: {BACKGROUND}; }}
QCheckBox::indicator:checked, QListWidget::indicator:checked, QTreeWidget::indicator:checked {{
    background: {ACCENT}; border-color: {ACCENT};
    image: url("{ASSETS}/check-{current}.svg"); }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {MUTED}; border-radius: 8px;
    background: {BACKGROUND}; }}
QRadioButton::indicator:checked {{ border-color: {ACCENT}; background: qradialgradient(cx: 0.5, cy: 0.5,
    radius: 0.5, fx: 0.5, fy: 0.5, stop: 0 {ACCENT}, stop: 0.5 {ACCENT}, stop: 0.6 {BACKGROUND},
    stop: 1 {BACKGROUND}); }}
QRadioButton:disabled, QCheckBox:disabled, QLabel:disabled, QLineEdit:disabled, QComboBox:disabled {{
    color: {DISABLED}; }}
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
    alternate-background-color: {c["STRIPE"]}; gridline-color: transparent; }}
QTableView::item, QListWidget::item, QTreeWidget::item {{ padding: 6px 8px; border: 0; }}
QTableView::item:selected, QListWidget::item:selected, QTreeWidget::item:selected {{
    background: {c["SELECTED"]}; color: {TEXT}; }}
QMenu {{ background: {RAISED}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 26px; border-radius: 4px; }}
QMenu::item:selected {{ background: {BORDER}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 6px; }}
QPushButton::menu-indicator {{ image: url("{ASSETS}/chevron-{current}.svg"); width: 14px; height: 14px;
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
QScrollBar::handle:hover {{ background: {c["HANDLE"]}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
"""


def icon(name: str, colour: str = "", size: int = 20) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour or MUTED}" '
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


def _wanted(app: QApplication, choice: str) -> str:
    if choice in (DARK, LIGHT):
        return choice
    return LIGHT if app.styleHints().colorScheme() == Qt.ColorScheme.Light else DARK


def apply(app: QApplication, choice: str = DARK) -> None:
    """Colour the whole application. ``choice`` may be SYSTEM."""
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8. Also colours the title bar and file dialogs.
        hints.setColorScheme({DARK: Qt.ColorScheme.Dark, LIGHT: Qt.ColorScheme.Light}.get(
            choice, Qt.ColorScheme.Unknown))
    use(_wanted(app, choice))
    if app.style().name() != "fusion":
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
    app.setStyleSheet(style())
    app.setWindowIcon(icon("app", ACCENT, 64))
