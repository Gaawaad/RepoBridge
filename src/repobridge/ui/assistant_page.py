"""The assistant page and its settings window."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai import keys
from ..ai.providers import OLLAMA_ADDRESS, PROVIDERS, Connection, models, preferred, valid_address
from ..ai.tasks import TASKS
from ..errors import AppError
from ..models import Draft, Project
from ..settings import Settings
from . import theme
from .ask_dialog import task_title
from .assistant import TaskDialog
from .widgets import EmptyState, button, card, format_date, label, page_layout

ID = Qt.ItemDataRole.UserRole


class AISettingsDialog(TaskDialog):
    """Choose a provider, store its key, pick a model. Nothing but the model list is asked for here."""

    def __init__(self, settings: Settings, database_path: str, parent=None):
        super().__init__(database_path, parent)
        self._settings = settings
        self.setWindowTitle("AI settings")
        self.setModal(True)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.provider = QComboBox()
        self.provider.setAccessibleName("Provider")
        self.provider.addItem("Off", "")
        for provider in PROVIDERS.values():
            self.provider.addItem(provider.name, provider.id)
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.key.setAccessibleName("API key")
        self.address = QLineEdit(settings.ollama_address, placeholderText=OLLAMA_ADDRESS)
        self.address.setAccessibleName("Ollama address")
        self.model = QComboBox()
        self.model.setAccessibleName("Model")
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.load_button = button("Load models", self._load_models)
        self._rows = {}
        for row, (name, widget) in enumerate((("Provider", self.provider), ("API key", self.key),
                                              ("Address", self.address), ("Model", self.model))):
            title = label(name, "muted")
            grid.addWidget(title, row, 0)
            grid.addWidget(widget, row, 1)
            self._rows[name] = (title, widget)
        self.key_page = button("Get a key", self._open_key_page)
        grid.addWidget(self.key_page, 1, 2)
        grid.addWidget(self.load_button, 3, 2)
        layout.addLayout(grid)
        self.note = label("", "muted", wrap=True)
        layout.addWidget(self.note)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.error = label("", wrap=True)
        self.error.setStyleSheet(f"color: {theme.LEVEL_COLOURS['error']}")
        layout.addWidget(self.error)
        row = QHBoxLayout()
        self.forget_button = button("Remove stored key", self._forget)
        row.addWidget(self.forget_button)
        row.addStretch()
        self.close_button = button("Cancel", self.reject)
        self.save_button = button("Save", self._save, primary=True)
        row.addWidget(self.close_button)
        row.addWidget(self.save_button)
        layout.addLayout(row)
        for widget in (self.key_page, self.load_button, self.forget_button, self.close_button):
            widget.setAutoDefault(False)
        self.provider.currentIndexChanged.connect(self._on_provider)
        self.provider.setCurrentIndex(max(0, self.provider.findData(settings.ai_provider)))
        self._on_provider()
        self._busy(False)

    def _nothing_loaded(self) -> bool:
        return False

    def _current(self):
        return PROVIDERS.get(self.provider.currentData())

    def _on_provider(self) -> None:
        provider = self._current()
        local = bool(provider and provider.local)
        for name, visible in (("API key", bool(provider) and not local), ("Address", local), ("Model", bool(provider))):
            for widget in self._rows[name]:
                widget.setVisible(visible)
        self.key_page.setVisible(bool(provider) and not local)
        self.load_button.setVisible(bool(provider))
        self.key.clear()
        self.model.clear()
        self.model.setEditText(self._settings.ai_models.get(provider.id, "") if provider else "")
        self._show_key_state()
        self.error.setText("")
        if provider is None:
            self.note.setText("The assistant is off. Everything else in RepoBridge works without it.")
        else:
            storage = "" if local else (
                "\n\nThe key is kept in Windows Credential Manager, not in RepoBridge's files."
                if keys.PERMANENT else "\n\nThe key is forgotten when RepoBridge closes.")
            self.note.setText(provider.privacy + storage)
        self._fit()

    def _fit(self) -> None:
        """Wrapped text does not make a window grow by itself."""
        layout = self.layout()
        layout.activate()
        self.setMinimumHeight(0)
        self.resize(self.width(), 0)
        self.setMinimumHeight(layout.totalHeightForWidth(max(self.width(), 560)))

    def _show_key_state(self) -> None:
        provider = self._current()
        stored = bool(provider) and not provider.local and bool(keys.load(provider.id))
        self.forget_button.setVisible(stored)
        self.key.setPlaceholderText("Stored. Enter a new one to replace it." if stored else "Paste your API key")

    def _open_key_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self._current().key_page))

    def _connection(self) -> Connection | None:
        """What is on the screen now, or None with an explanation shown."""
        provider = self._current()
        self.error.setText("")
        address = self.address.text().strip()
        if provider.local:
            if address and not valid_address(address):
                self.error.setText(f"Enter an address such as {OLLAMA_ADDRESS}.")
                return None
            return Connection(provider, self.model.currentText().strip(), "", address)
        key = self.key.text().strip() or keys.load(provider.id)
        if not key:
            self.error.setText("Enter an API key first.")
            return None
        return Connection(provider, self.model.currentText().strip(), key)

    def _show(self, _index: int) -> None:
        self._busy(True)

    def _busy(self, busy: bool) -> None:
        self.bar.setVisible(busy)
        self.close_button.setEnabled(True)
        for widget in (self.provider, self.key, self.address, self.model, self.load_button, self.save_button,
                       self.forget_button):
            widget.setEnabled(not busy)

    def _load_models(self) -> None:
        connection = self._connection()
        if connection is None:
            return

        def loaded(names: list[str]) -> None:
            self._busy(False)
            self.model.clear()
            self.model.addItems(names)
            self.model.setCurrentIndex(-1)
            self.model.setEditText(preferred(connection, names) or (names[0] if connection.provider.local else ""))
            if not self.model.currentText():
                self.error.setText("Choose a model from the list.")

        def failed(text: str) -> None:
            self._busy(False)
            self.error.setText(text)
            self._fit()

        self._run(lambda _inventory, _report, cancelled: models(connection, cancelled), loaded, failed)

    def _on_progress(self, text: str, percent: int) -> None:
        pass

    def reject(self) -> None:
        if self._worker:
            self._worker.cancel()  # Stays open, with what was entered
        else:
            super().reject()

    def _forget(self) -> None:
        try:
            keys.forget(self._current().id)
        except AppError as error:
            self.error.setText(str(error))
        self._show_key_state()

    def _save(self) -> None:
        provider = self._current()
        if provider is None:
            self._settings.ai_provider = ""
            self.accept()
            return
        connection = self._connection()
        if connection is None:
            return
        if not connection.model:
            self.error.setText("Choose a model. Load models shows what is available.")
            return
        try:
            if self.key.text().strip() and not provider.local:
                keys.store(provider.id, self.key.text())
        except AppError as error:
            self.error.setText(str(error))
            return
        self.key.clear()
        self._settings.ai_provider = provider.id
        self._settings.ai_models = {**self._settings.ai_models, provider.id: connection.model}
        if provider.local:
            self._settings.ollama_address = connection.address
        self.accept()


class AssistantPage(QWidget):
    settings_requested = Signal()
    task_requested = Signal(str, str)  # Project, task
    draft_requested = Signal(int)
    clear_requested = Signal()
    projects_requested = Signal()

    def __init__(self):
        super().__init__()
        layout, header = page_layout(self, "AI Assistant",
                                     "Optional. You see what is sent, and nothing is used before you approve it.")
        self.settings_button = button("AI settings…", self.settings_requested.emit)
        header.addWidget(self.settings_button)
        self._stack = QStackedWidget()
        layout.addWidget(self._stack, 1)
        self._stack.addWidget(EmptyState(
            "The assistant is off", "Connect Groq, Google Gemini, NVIDIA or a model on your own computer with Ollama. "
            "RepoBridge works fully without it.", "Set it up", self.settings_requested.emit))
        self._stack.addWidget(EmptyState("No projects yet", "Scan a folder first.", "Show projects",
                                         self.projects_requested.emit))
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        row = QHBoxLayout()
        row.addWidget(label("Project", "muted"))
        self.project = QComboBox()
        self.project.setAccessibleName("Project")
        self.project.setMinimumWidth(320)
        row.addWidget(self.project)
        self.state = label("", "muted")
        row.addWidget(self.state, 1)
        body.addLayout(row)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.task_buttons = {}
        for position, task in enumerate(TASKS.values()):
            frame, inner = card()
            inner.addWidget(label(task.about, "muted", wrap=True))
            inner.addStretch()
            choice = button(task.short, lambda t=task.id: self._ask(t))
            self.task_buttons[task.id] = choice
            inner.insertWidget(0, choice)
            grid.addWidget(frame, position // 4, position % 4)
        for column in range(4):
            grid.setColumnStretch(column, 1)
        body.addLayout(grid)

        row = QHBoxLayout()
        row.addWidget(label("Earlier answers", "heading"), 1)
        self.clear_button = button("Delete all", self.clear_requested.emit)
        row.addWidget(self.clear_button)
        body.addLayout(row)
        self.drafts = QListWidget()
        self.drafts.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.drafts.itemActivated.connect(self._open_draft)
        body.addWidget(self.drafts, 1)
        self._stack.addWidget(content)

    def _ask(self, task: str) -> None:
        if self.project.currentData():
            self.task_requested.emit(self.project.currentData(), task)

    def _open_draft(self, item: QListWidgetItem) -> None:
        if item.data(ID):
            self.draft_requested.emit(item.data(ID))

    def update_data(self, projects: list[Project], connection: Connection | None, drafts: list[Draft]) -> None:
        present = [p for p in projects if not p.missing]
        selected = self.project.currentData()
        self.project.clear()
        for project in present:
            self.project.addItem(project.name, project.key)
            self.project.setItemData(self.project.count() - 1, project.path, Qt.ItemDataRole.ToolTipRole)
        self.project.setCurrentIndex(max(0, self.project.findData(selected)))
        self._stack.setCurrentIndex(0 if connection is None else 2 if present else 1)
        if connection:
            self.state.setText(f"Uses {connection.description}"
                               + ("" if connection.leaves_computer else ", on this computer"))
        self.drafts.clear()
        self.clear_button.setVisible(bool(drafts))
        for draft in drafts:
            outcome = f"   ({draft.outcome})" if draft.outcome else ""
            item = QListWidgetItem(f"{format_date(draft.timestamp)}   {draft.project}   {task_title(draft.task)}"
                                   f"{outcome}")
            item.setData(ID, draft.id)
            item.setToolTip(f"Written by {draft.model}. Double-click to open.")
            self.drafts.addItem(item)
        if not drafts:
            self.drafts.addItem("Nothing yet")
