"""One request to the assistant: see what is sent, send it, edit the answer, decide what happens with it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai import apply
from ..ai.providers import Connection
from ..ai.tasks import TASKS, Request, Task, topics
from ..errors import AppError
from ..github import Account, GitHubClient
from ..models import Draft, Project
from . import theme
from .assistant import PROBLEM, WAIT, TaskDialog, new_page
from .widgets import button, label

PREVIEW, ANSWER, RESULT = range(2, 5)
MONO = 'font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace'


@dataclass
class Use:
    """Lets another window take the answer, such as the commit message field."""

    text: str
    take: Callable[[str], None]


class AskDialog(TaskDialog):
    def __init__(self, project: Project, task: Task, database_path: str, connection: Connection | None, parent=None,
                 account: Account | None = None, draft: Draft | None = None, selected: set[str] | None = None,
                 use: Use | None = None, client: GitHubClient | None = None):
        super().__init__(database_path, parent)
        self.project, self.task, self.connection, self.account = project, task, connection, account
        self.draft, self._selected, self._use = draft, selected, use
        self._client = client
        self.request: Request | None = None

        self.setWindowTitle("AI Assistant")
        self.setModal(True)
        self.resize(840, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(label(f"{task.title}: {project.name}", "title", wrap=True))
        self.subtitle = label("", "muted", wrap=True)
        layout.addWidget(self.subtitle)
        self.pages = QStackedWidget()
        for page in (self._wait_page(), self._problem_page(), self._preview_page(), self._answer_page(),
                     self._result_page()):
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)
        self.error = label("", wrap=True)
        self.error.setStyleSheet(f"color: {theme.LEVEL_COLOURS['error']}")
        layout.addWidget(self.error)
        row = QHBoxLayout()
        self.again_button = button("Ask again…", self._prepare)
        self.copy_button = button("Copy", self._copy)
        self.close_button = button("Cancel", self.reject)
        self.next_button = button("Send", self._next, primary=True)
        for widget in (self.again_button, self.copy_button, self.close_button, self.next_button):
            widget.setAutoDefault(False)  # Enter must neither send nor save by accident
        row.addWidget(self.again_button)
        row.addWidget(self.copy_button)
        row.addStretch()
        row.addWidget(self.close_button)
        row.addWidget(self.next_button)
        layout.addLayout(row)
        if draft:
            self.answer.setPlainText(draft.text)
            self._show(ANSWER)
        else:
            self._prepare()

    # --- Pages ----------------------------------------------------------------------------

    def _preview_page(self) -> QWidget:
        page, layout = new_page()
        self.withheld = label("", wrap=True)
        self.withheld.setStyleSheet(f"color: {theme.LEVEL_COLOURS['warning']}")
        layout.addWidget(self.withheld)
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setAccessibleName("Text that will be sent")
        self.preview.setStyleSheet(MONO)
        layout.addWidget(self.preview, 1)
        self.sources = QCheckBox("Include the beginning of up to five source files, for a better result")
        self.sources.setVisible(self.task.offers_sources)
        self.sources.clicked.connect(self._prepare)
        layout.addWidget(self.sources)
        return page

    def _answer_page(self) -> QWidget:
        page, layout = new_page()
        self.answer = QPlainTextEdit()
        self.answer.setAccessibleName("Suggestion")
        self.answer.setStyleSheet(MONO)
        layout.addWidget(self.answer, 1)
        self.target_row = QWidget()
        row = QHBoxLayout(self.target_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(label("Save as", "muted"))
        self.target = QLineEdit(self.task.target)
        self.target.setAccessibleName("File name in the project")
        self.target.setReadOnly(self.task.id == "gitignore")
        row.addWidget(self.target, 1)
        self.target_row.setVisible(bool(self.task.target) and self._use is None)
        layout.addWidget(self.target_row)
        return page

    def _result_page(self) -> QWidget:
        page, layout = new_page()
        layout.addStretch()
        layout.addWidget(label("Done", "title"))
        self.result_text = label("", wrap=True)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result_text)
        layout.addStretch()
        return page

    def _show(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.error.setText("")
        where = ""
        if self.connection:
            where = f"This text goes to {self.connection.description}. " if self.connection.leaves_computer \
                else f"This text goes to {self.connection.description}, on this computer. "
        self.subtitle.setText({
            WAIT: "", PROBLEM: "", RESULT: "",
            PREVIEW: where + "Nothing has been sent yet.",
            ANSWER: "Check it before you use it, because AI can be wrong. You can edit it here. Nothing has been "
                    "changed in your project.",
        }[index])
        self.next_button.setVisible(index == PREVIEW or (index == ANSWER and bool(self._action())))
        self.next_button.setText(f"Send to {self.connection.provider.name.split(' (')[0]}"
                                 if index == PREVIEW else self._action())
        self.again_button.setVisible(index in (ANSWER, PROBLEM) and self.connection is not None)
        self.copy_button.setVisible(index == ANSWER)
        self.copy_button.setText("Copy")
        self.close_button.setEnabled(True)
        self.close_button.setText("Cancel" if index in (WAIT, PREVIEW) else "Close")

    def _action(self) -> str:
        """What the main button does with an answer; empty if copying is all there is."""
        if self._use:
            return self._use.text
        if self.task.id == "topics":
            slug = self.project.git.github_slug
            return f"Add to {slug}" if slug and self.account else ""
        if self.task.id == "gitignore":
            return "Add to .gitignore…"
        return "Save to project…" if self.task.target else ""

    def _nothing_loaded(self) -> bool:
        return self.request is None and self.draft is None

    # --- Asking ---------------------------------------------------------------------------

    def _prepare(self) -> None:
        project, task, sources, selected = self.project, self.task, self.sources.isChecked(), self._selected

        def loaded(request: Request) -> None:
            self.request = request
            self.preview.setPlainText(request.preview)
            names = request.withheld
            more = f" and {len(names) - 5} more" if len(names) > 5 else ""
            self.withheld.setText(f"Left out, because they may hold secrets: {', '.join(names[:5])}{more}")
            self.withheld.setVisible(bool(names))
            self._show(PREVIEW)

        self._run(lambda inventory, _report, _cancelled: inventory.build_request(project, task, sources, selected),
                  loaded, self._cannot)
        self.progress_text.setText("Reading the project")

    def _send(self) -> None:
        project, request, connection = self.project, self.request, self.connection

        def answered(draft: Draft) -> None:
            self.draft = draft
            self.answer.setPlainText(draft.text)
            self._show(ANSWER)

        def failed(text: str) -> None:
            self._show(PREVIEW)
            self.error.setText(text)

        self._run(lambda inventory, _report, cancelled: inventory.ask_ai(project, request, connection, cancelled),
                  answered, failed)
        self.progress_text.setText(f"Waiting for {connection.description}")

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.answer.toPlainText().strip())
        self.copy_button.setText("Copied")

    # --- Using the answer -----------------------------------------------------------------

    def _next(self) -> None:
        if self.pages.currentIndex() == PREVIEW:
            self._send()
            return
        text = self.answer.toPlainText()
        if not text.strip():
            self.error.setText("There is no text to use.")
        elif self._use:
            self._use.take(text.strip())
            self.accept()
        elif self.task.id == "topics":
            self._save_topics(topics(text))
        else:
            self._confirm_file(text)

    def _confirm_file(self, text: str) -> None:
        name = self.target.text().strip().replace("\\", "/")
        try:
            before = apply.current(self.project, name)
            if self.task.id == "gitignore":
                text = apply.append_rules(before, text)
        except AppError as error:
            self.error.setText(str(error))
            return
        if before is None or self.task.id == "gitignore":
            self._save_file(name, text, before)  # Nothing is lost, and the button said what happens
            return
        box = QMessageBox(QMessageBox.Icon.Question, "Replace the file?",
                          f"{self.project.name} already has {name}. Replace it with this text?", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText("RepoBridge keeps a copy of the present file and tells you where.")
        box.addButton("Replace", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))

        def answered(_code: int) -> None:
            if box.buttonRole(box.clickedButton()) == QMessageBox.ButtonRole.AcceptRole:
                self._save_file(name, text, before)

        self.question = box
        box.finished.connect(answered)
        box.open()

    def _save_file(self, name: str, text: str, before: bytes | None) -> None:
        project, draft = self.project, self.draft
        self._apply(lambda inventory, _report, _cancelled: inventory.save_suggestion(
            project, draft, name, text, before))

    def _save_topics(self, names: list[str]) -> None:
        project, draft = self.project, self.draft
        if not names:
            self.error.setText("There is no topic that GitHub accepts. Use lower case letters, digits and hyphens.")
            return
        client = self._client or GitHubClient(self.account.token)
        self._apply(lambda inventory, _report, _cancelled: inventory.save_topics(project, draft, names, client))

    def _apply(self, action) -> None:
        def done(text: str) -> None:
            self.result_text.setText(f"{text}.")
            self._show(RESULT)

        def failed(text: str) -> None:
            self._show(ANSWER)
            self.error.setText(text)

        self._run(action, done, failed)
        self.progress_text.setText("Saving")


def task_title(task_id: str) -> str:
    return TASKS[task_id].title if task_id in TASKS else task_id
