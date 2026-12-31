"""Settings: appearance, background, updates, backup, and what a scan skips."""

from __future__ import annotations

import os
from datetime import date

from PySide6.QtCore import QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..discovery.scanner import DEFAULT_EXCLUDES
from ..models import Project
from ..settings import Settings
from . import theme
from .pages import PATH_ROLE
from .widgets import ElidedLabel, button, card, label, page_layout

BACKUPS = "RepoBridge backup (*.json)"


class SettingsPage(QWidget):
    restore_requested = Signal(str)  # A hidden project
    theme_requested = Signal(str)
    tray_requested = Signal(bool)
    autostart_requested = Signal(bool)
    update_check_requested = Signal()
    install_requested = Signal()
    backup_requested = Signal(str)
    restore_backup_requested = Signal(str)

    def __init__(self, settings: Settings, data_folder: str):
        super().__init__()
        self._settings = settings
        layout, _ = page_layout(self, "Settings")
        self.tabs = QTabWidget()
        self.tabs.addTab(self._general(), "General")
        self.tabs.addTab(self._scanning(), "Scanning")
        layout.addWidget(self.tabs, 1)
        data = QGridLayout()
        data.setColumnStretch(1, 1)
        data.addWidget(label("Inventory and log are stored in", "muted"), 0, 0)
        data.addWidget(ElidedLabel(data_folder, muted=False), 0, 1)
        layout.addLayout(data)

    # --- General --------------------------------------------------------------------------

    def _general(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(12)

        look, body = card()
        body.addWidget(label("Appearance", "heading"))
        row = QHBoxLayout()
        row.addWidget(label("Theme", "muted"))
        self.theme = QComboBox()
        self.theme.setAccessibleName("Theme")
        for text, name in (("Dark", theme.DARK), ("Light", theme.LIGHT), ("Same as the system", theme.SYSTEM)):
            self.theme.addItem(text, name)
        self.theme.activated.connect(lambda _: self.theme_requested.emit(self.theme.currentData()))
        row.addWidget(self.theme)
        row.addStretch()
        body.addLayout(row)
        layout.addWidget(look)

        running, body = card()
        body.addWidget(label("Background", "heading"))
        self.tray = QCheckBox("Keep running in the notification area when I close the window")
        self.tray.clicked.connect(self.tray_requested)
        self.autostart = QCheckBox("Start RepoBridge when I sign in to this computer")
        self.autostart.clicked.connect(self.autostart_requested)
        self.running_note = label("", "muted", wrap=True)
        for widget in (self.tray, self.autostart, self.running_note):
            body.addWidget(widget)
        layout.addWidget(running)

        updates, body = card()
        body.addWidget(label("Updates", "heading"))
        self.update_note = label(f"You have version {__version__}.", "muted", wrap=True)
        body.addWidget(self.update_note)
        row = QHBoxLayout()
        self.check_button = button("Check for updates", self.update_check_requested.emit)
        self.install_button = button("Install", self.install_requested.emit, primary=True)
        self.install_button.setVisible(False)
        self.daily = QCheckBox("Ask GitHub once a day")
        self.daily.clicked.connect(lambda on: setattr(self._settings, "daily_update_check", on))
        for widget in (self.check_button, self.install_button, self.daily):
            row.addWidget(widget)
        row.addStretch()
        body.addLayout(row)
        layout.addWidget(updates)

        safety, body = card()
        body.addWidget(label("Backup", "heading"))
        body.addWidget(label("Saves settings, favorites, collections, archived and hidden projects in one file. It "
                             "does not hold your project files, API keys, GitHub sign-in or approvals for "
                             "synchronization.",
                             "muted", wrap=True))
        row = QHBoxLayout()
        self.backup_button = button("Save a backup…", self._ask_backup)
        self.restore_button = button("Restore a backup…", self._ask_restore)
        row.addWidget(self.backup_button)
        row.addWidget(self.restore_button)
        row.addStretch()
        body.addLayout(row)
        layout.addWidget(safety)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def show_settings(self, autostart: bool, tray_available: bool) -> None:
        """Show what is stored now, for example after a restored backup."""
        settings = self._settings
        self.theme.setCurrentIndex(max(0, self.theme.findData(settings.theme)))
        self.tray.setChecked(settings.tray and tray_available)
        self.tray.setEnabled(tray_available)
        self.autostart.setChecked(autostart)
        self.running_note.setText(
            "Scheduled and automatic synchronization only work while RepoBridge is running." if tray_available
            else "This system has no notification area, so RepoBridge ends when you close the window.")
        self.daily.setChecked(settings.daily_update_check)
        self.excludes.setPlainText("\n".join(settings.excludes))
        self.components.setChecked(settings.list_components)
        self._saved.setText("")

    def show_update(self, note: str, action: str = "") -> None:
        self.update_note.setText(note)
        self.install_button.setText(action)
        self.install_button.setVisible(bool(action))

    def set_busy(self, busy: bool) -> None:
        for widget in (self.check_button, self.install_button, self.backup_button, self.restore_button):
            widget.setEnabled(not busy)

    def _ask_backup(self) -> None:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        name = f"RepoBridge backup {date.today().isoformat()}.json"
        path, _ = QFileDialog.getSaveFileName(self, "Save a backup", os.path.join(folder, name), BACKUPS)
        if path:
            self.backup_requested.emit(path if path.lower().endswith(".json") else path + ".json")

    def _ask_restore(self) -> None:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        path, _ = QFileDialog.getOpenFileName(self, "Restore a backup", folder, BACKUPS)
        if path:
            self.restore_backup_requested.emit(path)

    # --- Scanning -------------------------------------------------------------------------

    def _scanning(self) -> QWidget:
        settings = self._settings
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(12)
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
        return page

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
