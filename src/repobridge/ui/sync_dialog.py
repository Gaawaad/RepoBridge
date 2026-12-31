"""The synchronization window: review both directions, settle conflicts, see the outcome."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QRadioButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai.tasks import TASKS
from ..database import Database
from ..github import Account, GitHubClient
from ..inventory import Inventory
from ..models import Project
from ..syncing import Conflict, ConflictsFound, Resolution, SyncPlan, SyncResult, has_markers, suggest_message
from . import theme
from .ask_dialog import AskDialog, Use
from .assistant import PROBLEM, WAIT, FileTree, TaskDialog, new_page
from .widgets import button, clear_layout, format_date, format_size, label

REVIEW, CONFLICTS, RESULT = range(2, 5)
MAX_LISTED = 2000
MONO = 'font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace'


class SyncDialog(TaskDialog):
    """``options`` reach the synchronization code; tests use them to replace GitHub."""

    def __init__(self, project: Project, database_path: str, account: Account, parent=None,
                 client: GitHubClient | None = None, **options):
        super().__init__(database_path, parent)
        self.project, self.account = project, account
        self._options = {"client": client, **options}
        with Database(database_path) as database:
            self.connection = Inventory(database).ai_connection()  # None while the assistant is off
        self.assistant: AskDialog | None = None
        self.plan: SyncPlan | None = None
        self.conflicts: list[Conflict] = []
        self._decided_on = ("", "")
        self._decisions: dict[str, str] = {}
        self._texts: dict[str, str] = {}

        self.setWindowTitle("Synchronize with GitHub")
        self.setModal(True)
        self.resize(900, 660)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(label(f"Synchronize {project.name}", "title"))
        self.subtitle = label("", "muted", wrap=True)
        layout.addWidget(self.subtitle)
        self.pages = QStackedWidget()
        for page in (self._wait_page(), self._problem_page(), self._review_page(), self._conflict_page(),
                     self._result_page()):
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)
        self.error = label("", wrap=True)
        self.error.setStyleSheet(f"color: {theme.LEVEL_COLOURS['error']}")
        layout.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch()
        self.close_button = button("Cancel", self.reject)
        self.close_button.setAutoDefault(False)
        self.next_button = button("Synchronize", self._next, primary=True)
        self.next_button.setAutoDefault(False)  # Enter must not upload by accident
        row.addWidget(self.close_button)
        row.addWidget(self.next_button)
        layout.addLayout(row)
        self._load()

    # --- Pages ----------------------------------------------------------------------------

    def _review_page(self) -> QWidget:
        page, layout = new_page()
        self.summary = QGridLayout()
        self.summary.setColumnStretch(1, 1)
        self.summary.setHorizontalSpacing(16)
        layout.addLayout(self.summary)
        self.tabs = QTabWidget()

        outgoing, body = new_page()
        body.setContentsMargins(0, 10, 0, 0)
        self.tree = FileTree()
        self.tree.changed.connect(self._update_review)
        body.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.count = label("", "muted")
        row.addWidget(self.count, 1)
        for text, checked in (("Select all unflagged", True), ("Select none", False)):
            choice = button(text, lambda c=checked: self.tree.select_all(c))
            choice.setAutoDefault(False)
            row.addWidget(choice)
        body.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(label("Commit message", "muted"))
        self.message = QLineEdit()
        self.message.setAccessibleName("Commit message")
        self.message.textEdited.connect(lambda _text: setattr(self, "_own_message", True))
        self._own_message = False
        row.addWidget(self.message, 1)
        self.suggest_button = button("Suggest…", self._suggest)
        self.suggest_button.setAutoDefault(False)
        self.suggest_button.setToolTip("Ask the AI assistant. You see what is sent first.")
        self.suggest_button.setVisible(self.connection is not None)
        row.addWidget(self.suggest_button)
        body.addLayout(row)
        self._body = ""
        self.message_body = label("", "muted", wrap=True)
        self.message_body.setVisible(False)
        body.addWidget(self.message_body)
        self.tabs.addTab(outgoing, "To upload")

        self.incoming = QPlainTextEdit(readOnly=True)
        self.incoming.setAccessibleName("Changes from GitHub")
        self.tabs.addTab(self.incoming, "To receive")
        self.ignored = QPlainTextEdit(readOnly=True)
        self.ignored.setAccessibleName("Files left out")
        self.tabs.addTab(self.ignored, "Left out")
        layout.addWidget(self.tabs, 1)
        self.confirm_flagged = QCheckBox()
        self.confirm_flagged.toggled.connect(self._update_button)
        layout.addWidget(self.confirm_flagged)
        return page

    def _conflict_page(self) -> QWidget:
        page, layout = new_page()
        row = QHBoxLayout()
        self.conflict_list = QListWidget()
        self.conflict_list.setAccessibleName("Files in conflict")
        self.conflict_list.setMaximumWidth(260)
        self.conflict_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.conflict_list.currentRowChanged.connect(self._show_conflict)
        row.addWidget(self.conflict_list)
        side = QVBoxLayout()
        self.explanation = label("", wrap=True)
        side.addWidget(self.explanation)
        self.choices = QButtonGroup(self)
        self.keep_mine, self.keep_theirs, self.keep_text = (QRadioButton() for _ in range(3))
        for number, choice in enumerate((self.keep_mine, self.keep_theirs, self.keep_text)):
            self.choices.addButton(choice, number)
            side.addWidget(choice)
        self.choices.idClicked.connect(self._decide)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("Combined version")
        self.editor.setStyleSheet(MONO)
        self.editor.textChanged.connect(self._on_edited)
        side.addWidget(self.editor, 1)
        self.no_editor = label("", "muted")
        side.addWidget(self.no_editor)
        side.addStretch()
        row.addLayout(side, 1)
        layout.addLayout(row, 1)
        return page

    def _result_page(self) -> QWidget:
        page, layout = new_page()
        layout.addStretch()
        self.result_title = label("", "title")
        self.result_text = label("", wrap=True)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result_title)
        layout.addWidget(self.result_text)
        layout.addStretch()
        return page

    def _show(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.error.setText("")
        self.subtitle.setText({
            WAIT: "", PROBLEM: "This project cannot be synchronized yet.", RESULT: "",
            REVIEW: "Nothing has been changed yet, here or on GitHub. Check both directions.",
            CONFLICTS: "Both sides changed these files. Decide for each one. Your files and GitHub stay as they "
                       "are until you finish.",
        }[index])
        self.next_button.setVisible(index in (REVIEW, CONFLICTS))
        self.close_button.setEnabled(True)
        self.close_button.setText("Close" if index in (PROBLEM, RESULT) else "Cancel")
        self._update_button()

    def _nothing_loaded(self) -> bool:
        return self.plan is None

    # --- Loading and review ---------------------------------------------------------------

    def _load(self) -> None:
        project, account, options = self.project, self.account, self._options
        self._run(lambda inventory, report, cancelled: inventory.prepare_sync(
            project, account, report, cancelled, **options), self._loaded, self._cannot)

    def _loaded(self, plan: SyncPlan) -> None:
        prepared = plan.prepared
        if prepared.problems:
            self._cannot("\n\n".join(prepared.problems))
            return
        self.plan = plan
        if plan.nothing_to_do:
            self._finished("Already up to date", f"{self.project.name} matches {plan.repository.slug}.")
            return
        self.tree.fill(prepared.files)
        lines = []
        both = set(plan.changed_on_both_sides)
        if plan.incoming_commits:
            lines += ["COMMITS"] + [f"  {format_date(c.timestamp)}  {c.author}: {c.subject}"
                                    for c in plan.incoming_commits]
            lines += ["", "FILES"] + [f"  {change}: {path}" + ("  (you changed it too)" if path in both else "")
                                      for change, path in plan.incoming[:MAX_LISTED]]
            if len(plan.incoming) > MAX_LISTED:
                lines.append(f"  and {len(plan.incoming) - MAX_LISTED:,} more")
        self.incoming.setPlainText("\n".join(lines) or "Nothing new on GitHub")
        self.ignored.setPlainText("\n".join(prepared.left_out[:MAX_LISTED]) or "Nothing")
        self.tabs.setTabText(1, f"To receive ({len(plan.incoming):,})")
        self.tabs.setTabText(2, f"Left out ({len(prepared.left_out):,})")
        self.tabs.setCurrentIndex(1 if plan.incoming and not prepared.files else 0)
        self._fill_summary()
        self._update_review()
        self._show(REVIEW)

    def _fill_summary(self) -> None:
        plan, prepared = self.plan, self.plan.prepared
        both = plan.changed_on_both_sides
        rows = [("Repository", f"{plan.repository.slug}, branch {prepared.branch}"
                               + ("" if plan.remote_sha else " (new on GitHub)")),
                ("Visibility", "Private" if plan.repository.private else "Public: visible to everyone"),
                ("Not uploaded yet", f"{plan.ahead:,} commit{'s' * (plan.ahead != 1)} made earlier"
                 if plan.ahead else ""),
                ("From GitHub", f"{plan.behind:,} commit{'s' * (plan.behind != 1)}" if plan.behind else ""),
                ("Changed on both sides", f"{len(both)} file{'s' * (len(both) != 1)}. If the same lines differ, "
                                          "you decide next." if both else ""),
                ("Please note", "\n".join(prepared.notes))]
        clear_layout(self.summary)
        for row, (name, value) in enumerate((n, v) for n, v in rows if v):
            self.summary.addWidget(label(name, "muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            text = label(value, wrap=True)
            if name == "Visibility" and not plan.repository.private:
                text.setStyleSheet(f"color: {theme.LEVEL_COLOURS['warning']}; font-weight: 600")
            self.summary.addWidget(text, row, 1)

    def _update_review(self) -> None:
        chosen = self.tree.selected()
        self.count.setText(f"{len(chosen):,} of {self.tree.topLevelItemCount():,} changed files selected, "
                           f"{format_size(sum(f.size for f in chosen))}")
        self.tabs.setTabText(0, f"To upload ({len(chosen):,})")
        if not self._own_message:
            self.message.setText(suggest_message([f.path for f in chosen]))
        flagged = [f.path for f in chosen if f.finding] \
            + [f"{name} (in earlier commits)" for name, _ in self.plan.prepared.history]
        shown = ", ".join(flagged[:3]) + (f" and {len(flagged) - 3} more" if len(flagged) > 3 else "")
        self.confirm_flagged.setText(f"I checked {shown}, and there are no secrets in it")
        self.confirm_flagged.setChecked(False)
        self.confirm_flagged.setVisible(bool(flagged))
        self._update_button()

    def _suggest(self) -> None:
        chosen = {f.path for f in self.tree.selected()}
        if not chosen:
            self.error.setText("Select the files to describe first.")
            return

        def take(text: str) -> None:
            self._own_message = True
            subject, _, body = text.partition("\n")
            self._body = body.strip()  # The field holds one line; the rest is shown below it
            self.message.setText(subject.strip())
            self.message_body.setText(self._body)
            self.message_body.setVisible(bool(self._body))

        self.assistant = AskDialog(self.project, TASKS["commit"], self._database_path, self.connection, self,
                                   selected=chosen, use=Use("Use this message", take))
        self.assistant.open()

    def _update_button(self) -> None:
        page = self.pages.currentIndex()
        if page == REVIEW:
            plan = self.plan
            self.next_button.setText("Synchronize" if plan.behind else "Upload")
            self.next_button.setEnabled((self.confirm_flagged.isHidden() or self.confirm_flagged.isChecked())
                                        and bool(self.tree.selected() or plan.ahead or plan.behind))
        elif page == CONFLICTS:
            left = [c.path for c in self.conflicts if not self._settled(c)]
            self.next_button.setText(f"{len(left)} left to decide" if left else "Finish and upload")
            self.next_button.setEnabled(not left)

    def _next(self) -> None:
        if self.pages.currentIndex() == CONFLICTS:
            self._apply_decisions()
            return
        chosen = {f.path for f in self.tree.selected()}
        if chosen and not self.message.text().strip():
            self.error.setText("Enter a commit message.")
            return
        message = self.message.text().strip() + (f"\n\n{self._body}" if self._body else "")
        self._synchronize(self.plan, chosen, message)

    def _synchronize(self, plan: SyncPlan, chosen: set[str], message: str) -> None:
        account, options = self.account, self._options

        def action(inventory, report, cancelled):
            try:
                return inventory.synchronize(plan, chosen, message, account, report, cancelled, **options)
            except ConflictsFound as found:
                return found

        self._run(action, self._done, lambda text: self._finished("Not synchronized", text))

    def _done(self, outcome: SyncResult | ConflictsFound) -> None:
        if isinstance(outcome, ConflictsFound):
            self._ask(outcome)
        else:
            self._finished("Synchronized", f"{outcome.describe()}. {self.project.name} now matches "
                                           f"{outcome.repository.slug}.")

    def _finished(self, title: str, text: str) -> None:
        self.result_title.setText(title)
        self.result_text.setText(text)
        self._show(RESULT)

    # --- Conflicts ------------------------------------------------------------------------

    def _ask(self, found: ConflictsFound) -> None:
        self.conflicts, self._decided_on = found.conflicts, (found.head, found.remote_sha)
        self._decisions, self._texts = {}, {c.path: c.text for c in found.conflicts if c.text is not None}
        self.conflict_list.clear()
        for conflict in found.conflicts:
            self.conflict_list.addItem(QListWidgetItem(conflict.path))
        self._mark()
        self.conflict_list.setCurrentRow(0)
        self._show(CONFLICTS)

    def _settled(self, conflict: Conflict) -> bool:
        choice = self._decisions.get(conflict.path)
        return bool(choice) and (choice != "text" or not has_markers(self._texts[conflict.path]))

    def _mark(self) -> None:
        for row, conflict in enumerate(self.conflicts):
            colour = theme.STATUS_COLOURS[theme.Status.UP_TO_DATE] if self._settled(conflict) \
                else theme.LEVEL_COLOURS["warning"]
            self.conflict_list.item(row).setIcon(theme.dot(colour))
        self._update_button()

    def _show_conflict(self, row: int) -> None:
        if row < 0:
            return
        conflict = self.conflicts[row]
        self.explanation.setText(conflict.explanation)
        self.keep_mine.setText("Keep my version" if conflict.mine else "Keep it deleted")
        self.keep_theirs.setText("Keep the version from GitHub" if conflict.theirs else "Delete it, as on GitHub")
        self.keep_text.setText("Combine both: edit below, and remove the lines with <<<<<<<, ======= and >>>>>>>")
        editable = conflict.text is not None
        self.keep_text.setVisible(editable)
        self.editor.setVisible(editable)
        self.no_editor.setVisible(not editable)
        self.no_editor.setText("This file cannot be combined here. The other version stays in the history.")
        self.editor.blockSignals(True)
        self.editor.setPlainText(self._texts.get(conflict.path, ""))
        self.editor.blockSignals(False)
        self._show_choice(self._decisions.get(conflict.path))

    def _show_choice(self, choice: str | None) -> None:
        self.choices.setExclusive(False)
        for name, widget in (("mine", self.keep_mine), ("theirs", self.keep_theirs), ("text", self.keep_text)):
            widget.setChecked(choice == name)
        self.choices.setExclusive(True)

    def _current(self) -> Conflict:
        return self.conflicts[self.conflict_list.currentRow()]

    def _decide(self, number: int) -> None:
        self._decisions[self._current().path] = ("mine", "theirs", "text")[number]
        self._mark()

    def _on_edited(self) -> None:
        path = self._current().path
        self._texts[path] = self.editor.toPlainText()
        self._decisions[path] = "text"
        self._show_choice("text")
        self._mark()

    def _apply_decisions(self) -> None:
        """Files were committed before the merge, so the project is read again first.

        The decisions only count if neither side has moved since they were made.
        """
        resolutions = {}
        for conflict in self.conflicts:
            choice = self._decisions[conflict.path]
            text = self._texts.get(conflict.path, "") if choice == "text" else ""
            if text and "\r\n" in (conflict.text or ""):
                text = text.replace("\r\n", "\n").replace("\n", "\r\n")
            resolutions[conflict.path] = Resolution(choice, text)
        project, account, options, decided_on = self.project, self.account, self._options, self._decided_on

        def action(inventory, report, cancelled):
            plan = inventory.prepare_sync(project, account, report, cancelled, **options)
            try:
                return inventory.synchronize(plan, set(), "", account, report, cancelled, resolutions=resolutions,
                                             decided_on=decided_on, **options)
            except ConflictsFound as found:
                return found

        def failed(text: str) -> None:
            self._show(CONFLICTS)  # Nothing is lost: the decisions are still there
            self.error.setText(text)

        self._run(action, self._done, failed)
