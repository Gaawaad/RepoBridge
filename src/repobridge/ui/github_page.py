"""Account connection and publishing history."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import Publication
from . import theme
from .repositories import RepositoriesTab
from .widgets import EmptyState, button, card, format_date, label, page_layout, plain_tooltip

TOKEN_PAGE = "https://github.com/settings/tokens/new?scopes=repo,workflow&description=RepoBridge"


class TokenDialog(QDialog):
    submitted = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect with a token")
        self.setModal(True)
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(label("Create a personal access token on GitHub with the \"repo\" and \"workflow\" "
                               "permissions, then paste it here. Git's credential store keeps it, not "
                               "RepoBridge.", wrap=True))
        self.token = QLineEdit(echoMode=QLineEdit.EchoMode.Password, placeholderText="Token")
        self.token.setAccessibleName("Token")
        layout.addWidget(self.token)
        row = QHBoxLayout()
        create = button("Create a token on GitHub", lambda: QDesktopServices.openUrl(QUrl(TOKEN_PAGE)))
        create.setAutoDefault(False)
        row.addWidget(create)
        row.addStretch()
        connect = button("Connect", self._submit, primary=True)
        connect.setDefault(True)
        row.addWidget(connect)
        layout.addLayout(row)

    def _submit(self) -> None:
        if self.token.text().strip():
            token = self.token.text()
            self.token.clear()
            self.accept()
            self.submitted.emit(token)


class GitHubPage(QWidget):
    sign_in_requested = Signal()
    token_submitted = Signal(str)
    disconnect_requested = Signal(bool)
    cancel_requested = Signal()

    def __init__(self):
        super().__init__()
        layout, _ = page_layout(self, "GitHub",
                                "Copy your repositories to this computer, or publish projects from All Projects.")
        frame, body = card()
        self.state = label("", "heading")
        self.note = label("", "muted", wrap=True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        body.addWidget(self.state)
        body.addWidget(self.note)
        body.addWidget(self.bar)
        row = QHBoxLayout()
        self.sign_in = button("Sign in with your browser", self.sign_in_requested.emit, primary=True)
        self.use_token = button("Use a token…", self._ask_token)
        self.disconnect_button = button("Disconnect", self._disconnect)
        self.sign_out_git = QCheckBox("Also sign Git out on this computer")
        self.cancel = button("Cancel", self.cancel_requested.emit)
        for widget in (self.sign_in, self.use_token, self.disconnect_button, self.sign_out_git, self.cancel):
            row.addWidget(widget)
        row.addStretch()
        body.addLayout(row)
        layout.addWidget(frame)

        self.repositories = RepositoriesTab()
        self.tabs = QTabWidget()
        self._stack = QStackedWidget()
        self._stack.addWidget(EmptyState("Nothing published yet",
                                         "Open a project in All Projects and choose Publish to GitHub."))
        self.history = QListWidget()
        self.history.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history.itemActivated.connect(
            lambda item: QDesktopServices.openUrl(QUrl(item.data(Qt.ItemDataRole.UserRole))))
        self._stack.addWidget(self.history)
        self.tabs.addTab(self.repositories, "Your repositories")
        self.tabs.addTab(self._stack, "Publishing history")
        layout.addWidget(self.tabs, 1)
        self._login = self._note = ""
        self.set_busy(False)

    def _ask_token(self) -> None:
        self.token_dialog = TokenDialog(self)
        self.token_dialog.submitted.connect(self.token_submitted)
        self.token_dialog.open()

    def _disconnect(self) -> None:
        self.disconnect_requested.emit(self.sign_out_git.isChecked())

    def show_account(self, login: str, note: str = "") -> None:
        self._login = login
        self.state.setText(f"Connected as {login}" if login else "Not connected")
        self._note = note or (
            "Git keeps your sign-in. RepoBridge stores only your user name." if login else
            "Signing in opens your browser through Git for Windows. RepoBridge never sees your password, and it "
            "publishes nothing until you approve it.")
        self.sign_out_git.setChecked(False)
        self.set_busy(False)

    def set_busy(self, busy: bool, message: str = "") -> None:
        connected = bool(self._login)
        self.repositories.set_busy(busy)
        self.bar.setVisible(busy)
        self.cancel.setVisible(busy)
        self.sign_in.setVisible(not busy and not connected)
        self.use_token.setVisible(not busy and not connected)
        self.disconnect_button.setVisible(not busy and connected)
        self.sign_out_git.setVisible(not busy and connected)
        self.note.setText(message if busy else self._note)

    def update_data(self, publications: list[Publication]) -> None:
        self._stack.setCurrentIndex(1 if publications else 0)
        self.history.clear()
        for entry in publications:
            visibility = "private" if entry.private else "public"
            text = f"{format_date(entry.timestamp)}   {entry.project}   {entry.repository} ({visibility})   "
            text += f"{entry.files:,} file{'s' * (entry.files != 1)} committed" if entry.succeeded \
                else f"Failed: {entry.message.splitlines()[0]}"
            item = QListWidgetItem(theme.dot(theme.STATUS_COLOURS[
                theme.Status.UP_TO_DATE if entry.succeeded else theme.Status.CHECK_FAILED]), text)
            item.setData(Qt.ItemDataRole.UserRole, f"https://github.com/{entry.repository}")
            item.setToolTip(plain_tooltip(entry.message or entry.commit_sha))
            self.history.addItem(item)
