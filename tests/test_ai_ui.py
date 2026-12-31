"""Clicks through the assistant, against the pretend service."""

from dataclasses import replace

import pytest
from fake_ai import KEY, FakeAI
from fake_github import TOKEN
from PySide6.QtWidgets import QMessageBox

from repobridge import paths
from repobridge.ai import keys, providers
from repobridge.ai.tasks import TASKS
from repobridge.database import Database
from repobridge.github import Account, GitHubClient
from repobridge.ui import ask_dialog, assistant_page, main_window, theme
from repobridge.ui.ask_dialog import ANSWER, PREVIEW, RESULT, AskDialog
from repobridge.ui.assistant import PROBLEM
from repobridge.ui.main_window import ASSISTANT, MainWindow
from repobridge.ui.sync_dialog import SyncDialog


@pytest.fixture
def ai(monkeypatch):
    """Every provider leads to the pretend service, and keys stay in memory."""
    fake = FakeAI()
    for name, provider in list(providers.PROVIDERS.items()):
        monkeypatch.setitem(providers.PROVIDERS, name, replace(provider, base=fake.base))
    stored: dict[str, str] = {}
    monkeypatch.setattr(keys, "_write", stored.__setitem__)
    monkeypatch.setattr(keys, "_read", lambda target: stored.get(target, ""))
    monkeypatch.setattr(keys, "_delete", lambda target: stored.pop(target, None))
    yield fake
    fake.close()


@pytest.fixture
def window(qtbot, qapp, ai):
    theme.apply(qapp)
    window = MainWindow(Database(paths.database_path()))
    window.timer.stop()
    qtbot.addWidget(window)
    window.show()
    window.go_to(ASSISTANT)
    yield window
    window.close()
    window.db.close()


@pytest.fixture
def connected(window):
    keys.store("groq", KEY)
    window.inventory.settings.ai_provider = "groq"
    window.inventory.settings.ai_models = {"groq": "openai/gpt-oss-120b"}


@pytest.fixture
def root(window, connected, tree):
    root = tree({"p/requirements.txt": "flask\n", "p/app.py": "SOURCE_CODE = 1\n"}) / "p"
    window.inventory.register(str(root))
    window.reload()
    return root


def settle(qtbot, dialog):
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=20_000)


def ask(qtbot, window, task) -> AskDialog:
    window.assistant.task_buttons[task].click()
    settle(qtbot, window.dialog)
    return window.dialog


def test_set_up(qtbot, window, ai):
    assert window.assistant._stack.currentIndex() == 0 and window.inventory.ai_connection() is None
    window.assistant.settings_button.click()
    dialog = window.dialog
    assert dialog.provider.currentText() == "Off" and dialog.key.isHidden()
    dialog.provider.setCurrentIndex(dialog.provider.findData("gemini"))
    assert "free tier" in dialog.note.text() and not dialog.key.isHidden() and dialog.address.isHidden()
    dialog.load_button.click()
    assert "Enter an API key" in dialog.error.text() and ai.requests == []
    dialog.key.setText("wrong")
    dialog.load_button.click()
    settle(qtbot, dialog)
    assert "did not accept" in dialog.error.text()
    dialog.provider.setCurrentIndex(dialog.provider.findData("groq"))
    dialog.key.setText(KEY)
    dialog.load_button.click()
    settle(qtbot, dialog)
    assert dialog.model.currentText() == "openai/gpt-oss-120b" and keys.load("groq") == ""  # Not before Save
    dialog.save_button.click()
    assert window.dialog is None and keys.load("groq") == KEY
    assert window.inventory.ai_connection().description == "Groq, openai/gpt-oss-120b"
    with open(window.db.path, "rb") as handle:
        assert KEY.encode() not in handle.read()

    window.assistant.settings_button.click()
    assert "Stored" in window.dialog.key.placeholderText()
    window.dialog.forget_button.click()
    assert keys.load("groq") == "" and window.dialog.forget_button.isHidden()
    window.dialog.provider.setCurrentIndex(0)
    window.dialog.save_button.click()
    assert window.inventory.ai_connection() is None and window.assistant._stack.currentIndex() == 0


def test_set_up_ollama(qtbot, window, ai):
    window.assistant.settings_button.click()
    dialog = window.dialog
    dialog.provider.setCurrentIndex(dialog.provider.findData("ollama"))
    assert dialog.key.isHidden() and not dialog.address.isHidden()
    dialog.address.setText("nonsense")
    dialog.save_button.click()
    assert "Enter an address" in dialog.error.text()
    ai.models = ["gemma3:latest"]
    dialog.address.setText(ai.base)
    dialog.load_button.click()
    settle(qtbot, dialog)
    dialog.save_button.click()
    assert window.inventory.ai_connection().model == "gemma3:latest"
    assert "this computer" in window.assistant.state.text()


def test_nothing_is_sent_or_saved_without_a_click(qtbot, window, root, ai):
    ai.answer = "# Shop\n\nA web shop."
    dialog = ask(qtbot, window, "readme")
    assert dialog.pages.currentIndex() == PREVIEW and ai.requests == []
    assert "flask" in dialog.preview.toPlainText() and "SOURCE_CODE" not in dialog.preview.toPlainText()
    dialog.sources.click()
    settle(qtbot, dialog)
    assert "SOURCE_CODE" in dialog.preview.toPlainText() and ai.requests == []
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.pages.currentIndex() == ANSWER and not (root / "README.md").exists()
    assert dialog.preview.toPlainText() == "\n\n".join(m["content"] for m in ai.requests[0][1]["messages"])
    dialog.answer.setPlainText("# Shop\n\nEdited.\n")
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.pages.currentIndex() == RESULT and (root / "README.md").read_text() == "# Shop\n\nEdited.\n"
    dialog.close_button.click()
    assert "Saved as README.md" in window.assistant.drafts.item(0).text()


def test_replacing_asks_first(qtbot, window, root, ai):
    (root / "README.md").write_text("mine\n")
    dialog = ask(qtbot, window, "readme")
    dialog.next_button.click()
    settle(qtbot, dialog)
    dialog.next_button.click()
    dialog.question.button(QMessageBox.StandardButton.Cancel).click()
    assert (root / "README.md").read_text() == "mine\n" and dialog.pages.currentIndex() == ANSWER
    dialog.next_button.click()
    next(b for b in dialog.question.buttons() if b.text() == "Replace").click()
    settle(qtbot, dialog)
    assert (root / "README.md").read_text() == "An answer\n" and "backups" in dialog.result_text.text()


def test_gitignore_is_extended(qtbot, window, root, ai):
    (root / ".gitignore").write_text("*.log\n")
    ai.answer = "*.log\n__pycache__/\n*"
    dialog = ask(qtbot, window, "gitignore")
    dialog.next_button.click()
    settle(qtbot, dialog)
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert (root / ".gitignore").read_text() == "*.log\n\n__pycache__/\n"


def test_failure_and_problem(qtbot, window, root, ai):
    dialog = ask(qtbot, window, "commit")
    assert dialog.pages.currentIndex() == PROBLEM and "no Git repository" in dialog.problem.text()
    dialog.close_button.click()
    ai.failure = (429, {})
    dialog = ask(qtbot, window, "name")
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.pages.currentIndex() == PREVIEW and "limit" in dialog.error.text()
    ai.failure, ai.answer = None, "shop\norders"
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.next_button.isHidden()  # Names can only be copied
    dialog.copy_button.click()
    assert dialog.copy_button.text() == "Copied"


def test_cancel_while_waiting(qtbot, window, root, ai):
    ai.delay = 3
    dialog = ask(qtbot, window, "name")
    dialog.next_button.click()
    dialog.close_button.click()
    settle(qtbot, dialog)
    assert dialog.pages.currentIndex() == PREVIEW and window.db.drafts() == []


def test_open_an_earlier_answer(qtbot, window, root, ai):
    dialog = ask(qtbot, window, "docs")
    dialog.next_button.click()
    settle(qtbot, dialog)
    dialog.close_button.click()
    window.assistant.drafts.itemActivated.emit(window.assistant.drafts.item(0))
    assert window.dialog.answer.toPlainText() == "An answer\n" and window.dialog.target.text() == "docs/OVERVIEW.md"
    window.dialog.next_button.click()
    settle(qtbot, window.dialog)
    assert (root / "docs/OVERVIEW.md").exists()
    window.dialog.close_button.click()
    window.assistant.clear_button.click()
    assert window.db.drafts() == [] and window.assistant.clear_button.isHidden()


def test_topics(qtbot, window, root, ai, github, git, monkeypatch):
    git(root, "init", "-q")
    git(root, "remote", "add", "origin", "https://github.com/me/p.git")
    github.add("me/p", topics=["old"])
    monkeypatch.setattr(ask_dialog, "GitHubClient", lambda token: GitHubClient(token, github.base))
    window.inventory.refresh(window.db.projects()[0].key)
    window.reload()
    window.account = Account("me", TOKEN, 42)
    window.inventory.settings.github_login = "me"
    ai.answer = "Flask\nWeb Shop"
    dialog = ask(qtbot, window, "topics")
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.next_button.text() == "Add to me/p" and github.repos["me/p"]["topics"] == ["old"]
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert github.repos["me/p"]["topics"] == ["old", "flask", "web-shop"]


def published(window, root, github):
    from repobridge.publishing import Approval, Destination, prepare
    project = window.db.projects()[0]
    prepared = prepare(project)
    options = {"client": GitHubClient(TOKEN, github.base), "url_for": github.url, "protocol": "http"}
    account = Account("me", TOKEN, 42)
    window.inventory.publish(prepared, Approval(Destination("me", "p", True, True), {f.path for f in prepared.files},
                                                "First"), account, **options)
    return window.db.projects()[0], account, options


def test_commit_message_in_synchronization(qtbot, window, root, ai, github, git):
    project, account, options = published(window, root, github)
    (root / "app.py").write_text("SOURCE_CODE = 2\n")
    (root / "other.py").write_text("OTHER = 1\n")
    dialog = SyncDialog(project, window.db.path, account, window, **options)
    qtbot.addWidget(dialog)
    dialog.open()
    settle(qtbot, dialog)
    dialog.tree.items()[1].setCheckState(0, main_window_unchecked())
    ai.answer = "Change the code\n\n- Because of tests"
    dialog.suggest_button.click()
    settle(qtbot, dialog.assistant)
    assert "SOURCE_CODE = 2" in dialog.assistant.preview.toPlainText()
    assert "OTHER" not in dialog.assistant.preview.toPlainText()  # Only what is selected
    dialog.assistant.next_button.click()
    settle(qtbot, dialog.assistant)
    dialog.assistant.next_button.click()
    assert dialog.message.text() == "Change the code" and "Because of tests" in dialog.message_body.text()
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert github.git("me/p", "log", "-1", "--format=%B") == "Change the code\n\n- Because of tests"


def main_window_unchecked():
    from PySide6.QtCore import Qt
    return Qt.CheckState.Unchecked


def test_synchronization_without_assistant(qtbot, window, root, github):
    project, account, options = published(window, root, github)
    window.inventory.settings.ai_provider = ""
    dialog = SyncDialog(project, window.db.path, account, window, **options)
    qtbot.addWidget(dialog)
    settle(qtbot, dialog)
    assert dialog.suggest_button.isHidden()


def test_every_task_has_a_button(window):
    assert set(window.assistant.task_buttons) == set(TASKS) and main_window.TASKS is TASKS
    assert assistant_page.PROVIDERS is providers.PROVIDERS
