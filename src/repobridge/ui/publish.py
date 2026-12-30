"""The publishing assistant: destination, files, review, upload."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QRadioButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import templates
from ..github import Account, GitHubClient, suggest_name, valid_name
from ..github.client import Repository
from ..models import Project
from ..publishing import Approval, Destination, Preparation, PublishResult, prepare
from . import theme
from .assistant import PROBLEM, WAIT, FileTree, TaskDialog, new_page
from .widgets import button, clear_layout, format_size, label

DESTINATION, FILES, REVIEW, RESULT = range(2, 6)
MAX_LISTED = 2000  # Rows in read-only lists
class PublishDialog(TaskDialog):
    """``options`` reach the publishing code; tests use them to replace GitHub."""

    def __init__(self, project: Project, database_path: str, account: Account, parent=None,
                 client: GitHubClient | None = None, **options):
        super().__init__(database_path, parent)
        self.project, self.account = project, account
        self.client = client or GitHubClient(account.token)
        self._options = options
        self.prepared: Preparation | None = None
        self.result_info: PublishResult | None = None
        self._linked: Repository | None = None
        self._repositories: list[Repository] | None = None
        self._reviewed_rules = ""

        self.setWindowTitle("Publish to GitHub")
        self.setModal(True)
        self.resize(860, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        self.title = label(f"Publish {project.name}", "title")
        self.subtitle = label("", "muted", wrap=True)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        self.pages = QStackedWidget()
        for page in (self._wait_page(), self._problem_page(), self._destination_page(), self._files_page(),
                     self._review_page(), self._result_page()):
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)
        self.error = label("", wrap=True)
        self.error.setStyleSheet(f"color: {theme.LEVEL_COLOURS['error']}")
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        self.back_button = button("Back", self._back)
        self.close_button = button("Cancel", self.reject)
        self.next_button = button("Next", self._next, primary=True)
        self.next_button.setDefault(True)
        self.back_button.setAutoDefault(False)
        self.close_button.setAutoDefault(False)
        buttons.addWidget(self.back_button)
        buttons.addStretch()
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.next_button)
        layout.addLayout(buttons)
        self._load()

    # --- Pages ----------------------------------------------------------------------------

    def _destination_page(self) -> QWidget:
        page, layout = new_page()
        self.new_choice = QRadioButton("Create a new repository")
        self.new_choice.setChecked(True)
        self.existing_choice = QRadioButton("Use a repository I already have")
        layout.addWidget(self.new_choice)
        self.new_panel = QWidget()
        grid = QGridLayout(self.new_panel)
        grid.setContentsMargins(26, 0, 0, 8)
        grid.setColumnStretch(1, 1)
        self.owner = QComboBox()
        self.owner.setAccessibleName("Owner")
        self.name = QLineEdit(suggest_name(self.project.name))
        self.name.setAccessibleName("Repository name")
        self.description = QLineEdit(placeholderText="Optional, shown on GitHub")
        self.description.setMaxLength(350)
        self.private = QRadioButton("Private: only you and people you invite can see it")
        self.public = QRadioButton("Public: everyone on the internet can see it")
        self.private.setChecked(True)
        visibility = QWidget()
        column = QVBoxLayout(visibility)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.private)
        column.addWidget(self.public)
        for row, (text, widget) in enumerate((("Owner", self.owner), ("Name", self.name),
                                              ("Description", self.description), ("Visibility", visibility))):
            grid.addWidget(label(text, "muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(widget, row, 1)
        layout.addWidget(self.new_panel)
        layout.addWidget(self.existing_choice)
        self.existing_panel = QWidget()
        inner = QVBoxLayout(self.existing_panel)
        inner.setContentsMargins(26, 0, 0, 0)
        self.repository = QComboBox()
        self.repository.setAccessibleName("Repository")
        inner.addWidget(self.repository)
        inner.addWidget(label("RepoBridge only adds to it. If the branch already holds other work, it stops and "
                              "changes nothing.", "muted", wrap=True))
        layout.addWidget(self.existing_panel)
        layout.addStretch()
        self.new_choice.toggled.connect(self._on_destination_kind)
        self._on_destination_kind()
        return page

    def _files_page(self) -> QWidget:
        page, layout = new_page()
        self.tabs = QTabWidget()
        files, files_layout = new_page()
        files_layout.setContentsMargins(0, 10, 0, 0)
        self.tree = FileTree()
        self.tree.changed.connect(self._update_count)
        files_layout.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.count = label("", "muted")
        row.addWidget(self.count, 1)
        for text, checked in (("Select all unflagged", True), ("Select none", False)):
            choice = button(text, lambda c=checked: self.tree.select_all(c))
            choice.setAutoDefault(False)
            row.addWidget(choice)
        files_layout.addLayout(row)
        self.tabs.addTab(files, "Files")

        rules, rules_layout = new_page()
        rules_layout.setContentsMargins(0, 10, 0, 0)
        self.write_rules = QCheckBox("Save these rules as .gitignore in the project")
        self.rules = QPlainTextEdit()
        self.rules.setAccessibleName(".gitignore content")
        self.rules.setStyleSheet('font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace')
        rules_layout.addWidget(label("Files that match these rules are left out.", "muted"))
        rules_layout.addWidget(self.rules, 1)
        row = QHBoxLayout()
        row.addWidget(self.write_rules, 1)
        update = button("Update file list", self._update_files)
        update.setAutoDefault(False)
        row.addWidget(update)
        rules_layout.addLayout(row)
        self.tabs.addTab(rules, ".gitignore")

        readme, readme_layout = new_page()
        readme_layout.setContentsMargins(0, 10, 0, 0)
        self.write_readme = QCheckBox("Add this README.md to the project")
        self.readme = QPlainTextEdit()
        self.readme.setAccessibleName("README.md content")
        self.readme.setStyleSheet(self.rules.styleSheet())
        readme_layout.addWidget(self.readme, 1)
        readme_layout.addWidget(self.write_readme)
        self._readme_tab = self.tabs.addTab(readme, "README.md")

        ignored, ignored_layout = new_page()
        ignored_layout.setContentsMargins(0, 10, 0, 0)
        ignored_layout.addWidget(label("Left out by ignore rules. These are never uploaded.", "muted"))
        self.ignored = QPlainTextEdit(readOnly=True)
        ignored_layout.addWidget(self.ignored)
        self._ignored_tab = self.tabs.addTab(ignored, "Left out")
        layout.addWidget(self.tabs, 1)

        row = QHBoxLayout()
        row.addWidget(label("Commit message", "muted"))
        self.message = QLineEdit()
        self.message.setAccessibleName("Commit message")
        row.addWidget(self.message, 1)
        layout.addLayout(row)
        return page

    def _review_page(self) -> QWidget:
        page, layout = new_page()
        self.summary = QGridLayout()
        self.summary.setColumnStretch(1, 1)
        self.summary.setHorizontalSpacing(16)
        layout.addLayout(self.summary)
        self.review_list = QPlainTextEdit(readOnly=True)
        self.review_list.setAccessibleName("Files that will be uploaded")
        layout.addWidget(self.review_list, 1)
        self.confirm_flagged = QCheckBox()
        self.confirm_public = QCheckBox("I understand that everyone on the internet will see these files "
                                        "and their history")
        for box in (self.confirm_flagged, self.confirm_public):
            box.toggled.connect(self._update_publish_button)
            layout.addWidget(box)
        return page

    def _result_page(self) -> QWidget:
        page, layout = new_page()
        layout.addStretch()
        self.result_title = label("", "title")
        self.result_text = label("", wrap=True)
        self.result_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result_title)
        layout.addWidget(self.result_text)
        self.open_button = button("Open on GitHub", self._open_repository, primary=True)
        layout.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        return page

    # --- Navigation -----------------------------------------------------------------------

    def _show(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.error.setText("")
        self.subtitle.setText({
            WAIT: "", PROBLEM: "This project cannot be published yet.", RESULT: "",
            DESTINATION: f"Step 1 of 3: where should it go? Signed in as {self.account.login}.",
            FILES: "Step 2 of 3: choose what to include. Flagged files start unticked.",
            REVIEW: "Step 3 of 3: nothing has been uploaded yet. Check this carefully.",
        }[index])
        self.back_button.setVisible(index in (FILES, REVIEW))
        self.next_button.setVisible(index in (DESTINATION, FILES, REVIEW))
        self.next_button.setEnabled(True)
        self.next_button.setText("Publish" if index == REVIEW else "Next")
        self.next_button.setDefault(index != REVIEW)  # Enter must not publish by accident
        self.next_button.setAutoDefault(index != REVIEW)
        self.close_button.setEnabled(True)
        self.close_button.setText("Close" if index in (PROBLEM, RESULT) else "Cancel")
        if index == REVIEW:
            self._fill_review()

    def _back(self) -> None:
        self._show(self.pages.currentIndex() - 1)

    def _next(self) -> None:
        current = self.pages.currentIndex()
        if current == DESTINATION:
            if problem := self._destination_problem():
                self.error.setText(problem)
            else:
                self._show(FILES)
        elif current == FILES:
            if self.rules.toPlainText() != self._reviewed_rules:
                self._update_files(then=REVIEW)  # The list must match the rules before a review
            elif problem := self._files_problem():
                self.error.setText(problem)
            else:
                self._show(REVIEW)
        elif current == REVIEW:
            self._publish()

    def _load(self) -> None:
        project, client = self.project, self.client

        def action(_inventory, report, cancelled):
            prepared = prepare(project, None, report, cancelled)
            if prepared.problems:
                return prepared, [], None, []
            report("Asking GitHub about your repositories", -1)
            if prepared.linked_slug:
                return prepared, [], client.repository(prepared.linked_slug), []
            return prepared, client.owners(), None, client.repositories()

        self._run(action, self._loaded, self._cannot)

    def _loaded(self, loaded) -> None:
        self.prepared, owners, self._linked, self._repositories = loaded
        prepared = self.prepared
        if prepared.problems:
            self._cannot("\n\n".join(prepared.problems))
            return
        self.owner.addItems(owners)
        for repo in [self._linked] if self._linked else self._repositories:
            self.repository.addItem(f"{repo.slug}   ({repo.visibility.lower()})", repo)
        if self._linked:
            self.existing_choice.setChecked(True)
            self.new_choice.setEnabled(False)
            self.repository.setEnabled(False)
        self.existing_choice.setEnabled(self.repository.count() > 0)
        self.rules.setPlainText(prepared.gitignore if prepared.has_gitignore
                                else templates.gitignore(self.project))
        self.write_rules.setChecked(not prepared.has_gitignore)
        self.message.setText("Initial commit" if not prepared.head else "Update project files")
        self._reviewed_rules = self.rules.toPlainText()
        self.tabs.setTabVisible(self._readme_tab, not prepared.has_readme)
        self.write_readme.setChecked(not prepared.has_readme)
        self.readme.setPlainText(templates.readme(self.project))
        self._fill_files()
        self._show(DESTINATION)

    def _update_files(self, then: int = FILES) -> None:
        rules, project = self.rules.toPlainText(), self.project
        if rules != self.prepared.gitignore:
            self.write_rules.setChecked(True)

        def loaded(prepared: Preparation) -> None:
            if prepared.problems:
                self._cannot("\n\n".join(prepared.problems))
                return
            self.prepared, self._reviewed_rules = prepared, rules
            self._fill_files()
            self._show(FILES)
            if then == REVIEW:
                self._next()

        def failed(text: str) -> None:
            self._show(FILES)
            self.error.setText(text)

        self._run(lambda _inv, report, cancelled: prepare(project, rules, report, cancelled), loaded, failed)

    # --- Step 1 ---------------------------------------------------------------------------

    def _on_destination_kind(self) -> None:
        self.new_panel.setEnabled(self.new_choice.isChecked())
        self.existing_panel.setEnabled(self.existing_choice.isChecked())

    def _destination_problem(self) -> str:
        if self.existing_choice.isChecked():
            return "" if self.repository.currentData() else "Choose a repository."
        name = self.name.text().strip()
        if not valid_name(name):
            return "The repository name may only contain letters, digits, '.', '-' and '_', up to 100 characters."
        slug = f"{self.owner.currentText()}/{name}".lower()
        if any(repo.slug.lower() == slug for repo in self._repositories or []):
            return f"You already have a repository named {name}. Choose another name, or use the existing one."
        return ""

    def destination(self) -> Destination:
        if self.existing_choice.isChecked():
            repo: Repository = self.repository.currentData()
            owner, _, name = repo.slug.partition("/")
            return Destination(owner, name, repo.private, False)
        return Destination(self.owner.currentText(), self.name.text().strip(), self.private.isChecked(), True,
                           self.description.text().strip())

    # --- Step 2 ---------------------------------------------------------------------------

    def _fill_files(self) -> None:
        self.tree.fill(self.prepared.files)
        left_out = self.prepared.left_out
        self.ignored.setPlainText("\n".join(left_out[:MAX_LISTED]) or "Nothing")
        self.tabs.setTabText(self._ignored_tab, f"Left out ({len(left_out):,})")
        self._update_count()

    def _update_count(self) -> None:
        chosen = self.tree.selected()
        self.count.setText(f"{len(chosen):,} of {self.tree.topLevelItemCount():,} files selected, "
                           f"{format_size(sum(f.size for f in chosen))}")
        self.tabs.setTabText(0, f"Files ({len(chosen):,})")

    def _new_texts(self) -> tuple[str | None, str | None]:
        rules = self.rules.toPlainText()
        if rules and not rules.endswith("\n"):
            rules += "\n"
        gitignore = rules if self.write_rules.isChecked() and rules != self.prepared.gitignore else None
        readme = self.readme.toPlainText().rstrip() + "\n" \
            if self.write_readme.isChecked() and not self.prepared.has_readme else None
        return gitignore, readme

    def _files_problem(self) -> str:
        chosen = self.tree.selected()
        if not chosen and not self.prepared.head:
            return "Select at least one file."
        if (chosen or any(self._new_texts())) and not self.message.text().strip():
            return "Enter a commit message."
        return ""

    # --- Step 3 ---------------------------------------------------------------------------

    def _fill_review(self) -> None:
        prepared, destination, chosen = self.prepared, self.destination(), self.tree.selected()
        gitignore, readme = self._new_texts()
        written = [name for name, text in ((".gitignore", gitignore), ("README.md", readme)) if text is not None]
        author = f"{prepared.author_name or self.account.login} " \
                 f"<{prepared.author_email or self.account.private_email}>"
        history = f"{prepared.commits:,} existing commit{'s' * (prepared.commits != 1)}" if prepared.head else ""
        rows = [("Repository", destination.slug + (" (new)" if destination.create else " (existing)")),
                ("Visibility", "Private" if destination.private else "Public: visible to everyone"),
                ("Branch", prepared.branch), ("Files", f"{len(chosen):,} selected, "
                                              f"{format_size(sum(f.size for f in chosen))}"),
                ("Written for you", ", ".join(written)), ("History", history),
                ("Commit author", author if chosen or written else ""),
                ("Please note", "\n".join(prepared.notes))]
        clear_layout(self.summary)
        for row, (name, value) in enumerate((n, v) for n, v in rows if v):
            self.summary.addWidget(label(name, "muted"), row, 0, Qt.AlignmentFlag.AlignTop)
            text = label(value, wrap=True)
            if name == "Visibility" and not destination.private:
                text.setStyleSheet(f"color: {theme.LEVEL_COLOURS['warning']}; font-weight: 600")
            self.summary.addWidget(text, row, 1)

        flagged = [(f.path, f.finding) for f in chosen if f.finding]
        flagged += [(f"{name} (in earlier commits)", finding) for name, finding in prepared.history]
        lines = []
        if flagged:
            lines += ["CHECK THESE"] + [f"  {name}: {finding.reason}" for name, finding in flagged[:MAX_LISTED]]
            lines += [""]
        names = written + [f.path + ("  (deleted)" if f.change == "Deleted" else "") for f in chosen
                           if f.path not in written]
        lines += ["TO BE UPLOADED"] + [f"  {name}" for name in names[:MAX_LISTED]]
        if len(names) > MAX_LISTED:
            lines.append(f"  and {len(names) - MAX_LISTED:,} more, listed in step 2")
        if prepared.head:
            lines.append(f"  and everything in the {history} of branch {prepared.branch}")
        self.review_list.setPlainText("\n".join(lines))
        self.confirm_flagged.setText(f"I looked at everything flagged above ({len(flagged):,}), and it holds "
                                     "no secrets")
        for box, needed in ((self.confirm_flagged, bool(flagged)),
                            (self.confirm_public, not destination.private)):
            box.setVisible(needed)
            box.setChecked(False)
        self.next_button.setText(f"Publish to {destination.slug}")
        self._update_publish_button()

    def _update_publish_button(self) -> None:
        if self.pages.currentIndex() == REVIEW:
            self.next_button.setEnabled(all(
                box.isChecked() for box in (self.confirm_flagged, self.confirm_public)
                if not box.isHidden()))

    def _publish(self) -> None:
        gitignore, readme = self._new_texts()
        approval = Approval(self.destination(), {f.path for f in self.tree.selected()}, self.message.text(),
                            gitignore, readme)
        prepared, account, client, options = self.prepared, self.account, self.client, self._options
        self._run(lambda inventory, report, cancelled: inventory.publish(
            prepared, approval, account, report, cancelled, client=client, **options),
            self._published, self._not_published)

    def _published(self, result: PublishResult) -> None:
        self.result_info = result
        self.result_title.setText("Published")
        self.result_text.setText(f"{self.project.name} is now at {result.repository.slug} "
                                 f"({result.repository.visibility.lower()}), branch {result.branch}.")
        self.open_button.show()
        self._show(RESULT)

    def _not_published(self, text: str) -> None:
        self.result_title.setText("Not published")
        self.result_text.setText(text)
        self.open_button.hide()
        self._show(RESULT)

    def _open_repository(self) -> None:
        if self.result_info:
            QDesktopServices.openUrl(QUrl(f"https://github.com/{self.result_info.repository.slug}"))
