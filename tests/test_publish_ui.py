"""Clicks through the publishing assistant, against the pretend GitHub."""

import pytest
from fake_github import TOKEN, FakeGitHub
from PySide6.QtCore import Qt

from repobridge import paths
from repobridge.database import Database
from repobridge.errors import Cancelled
from repobridge.github import Account, GitHubClient
from repobridge.models import Status
from repobridge.ui import main_window, publish, theme
from repobridge.ui.github_page import TokenDialog
from repobridge.ui.main_window import MainWindow
from repobridge.ui.publish import DESTINATION, FILES, PROBLEM, RESULT, REVIEW, PublishDialog

ACCOUNT = Account("me", TOKEN, 42)


@pytest.fixture
def github(tmp_path):
    fake = FakeGitHub(tmp_path / "remote")
    yield fake
    fake.close()


@pytest.fixture
def window(qtbot, qapp):
    theme.apply(qapp)
    window = MainWindow(Database(paths.database_path()))
    qtbot.addWidget(window)
    window.show()
    yield window
    window.close()
    window.db.close()


@pytest.fixture
def start(qtbot, window, tree, github):
    """Open the assistant for a project with the given files."""

    def begin(files):
        root = tree({f"p/{name}": text for name, text in files.items()}) / "p"
        project = window.inventory.register(str(root))
        dialog = PublishDialog(project, window.db.path, ACCOUNT, window, GitHubClient(TOKEN, github.base),
                               url_for=github.url, protocol="http")
        qtbot.addWidget(dialog)
        dialog.open()
        settle(qtbot, dialog)
        return dialog

    return begin


def settle(qtbot, dialog):
    qtbot.waitUntil(lambda: dialog._worker is None, timeout=30_000)


def go(dialog, page):
    dialog.next_button.click()
    assert dialog.pages.currentIndex() == page, dialog.error.text()


def test_publish_private(qtbot, window, start, github):
    dialog = start({"requirements.txt": "flask", "app.py": "x"})
    assert dialog.private.isChecked() and dialog.name.text() == "p"  # Private unless changed
    dialog.name.setText("web app")
    dialog.next_button.click()
    assert "may only contain" in dialog.error.text() and dialog.pages.currentIndex() == DESTINATION
    dialog.name.setText("web-app")
    go(dialog, FILES)
    go(dialog, REVIEW)
    text = dialog.review_list.toPlainText()
    assert all(name in text for name in ("app.py", "requirements.txt", ".gitignore", "README.md"))
    assert dialog.next_button.text() == "Publish to me/web-app" and not github.repos
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.pages.currentIndex() == RESULT and dialog.result_title.text() == "Published"
    assert github.repos["me/web-app"]["private"]
    assert github.files("me/web-app") == {"app.py", "requirements.txt", ".gitignore", "README.md"}
    window.reload()
    assert window.projects.model.projects[0].status == Status.UP_TO_DATE
    assert "me/web-app (private)" in window.github.history.item(0).text()
    window._show_project(window.projects.model.projects[0].key)
    assert window.projects.details.publish_button.isHidden()


def test_public_needs_a_second_confirmation(qtbot, start, github):
    dialog = start({"app.py": "x"})
    dialog.public.setChecked(True)
    go(dialog, FILES)
    go(dialog, REVIEW)
    assert not dialog.next_button.isEnabled()
    dialog.confirm_public.setChecked(True)
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert github.repos["me/p"]["private"] is False


def test_flagged_files(qtbot, start, github):
    dialog = start({"app.py": "x", "wifi.ino": 'const char* password = "MyHomeWifi1";', "prod.env": "A=1"})
    go(dialog, FILES)
    items = {i.text(0): i for i in dialog._items()}
    assert "Blocked" in items["prod.env"].text(3)
    assert not items["prod.env"].flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert not dialog.next_button.autoDefault() or dialog.next_button.isDefault()
    assert items["wifi.ino"].checkState(0) == Qt.CheckState.Unchecked
    dialog._select_all(True)
    assert [f.path for f in dialog.selected()] == ["app.py"]
    items["wifi.ino"].setCheckState(0, Qt.CheckState.Checked)
    go(dialog, REVIEW)
    assert "wifi.ino: Possible password" in dialog.review_list.toPlainText()
    assert not dialog.next_button.isEnabled()
    dialog.confirm_flagged.setChecked(True)
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert "wifi.ino" in github.files("me/p") and "prod.env" not in github.files("me/p")


def test_edited_rules_update_the_list_before_review(qtbot, start):
    dialog = start({"app.py": "x", "data/big.csv": "1", "keep.csv": "2"})
    go(dialog, FILES)
    items = {i.text(0): i for i in dialog._items()}
    items["keep.csv"].setCheckState(0, Qt.CheckState.Unchecked)
    dialog.rules.setPlainText("data/\n")
    dialog.next_button.click()
    settle(qtbot, dialog)
    qtbot.waitUntil(lambda: dialog.pages.currentIndex() == REVIEW)
    text = dialog.review_list.toPlainText()
    assert "big.csv" not in text and "keep.csv" not in text and "app.py" in text  # Choices survive


def test_link_existing_repository(qtbot, start, github):
    github.add("team/tools")
    github.add("team/readonly", permissions={"push": False})
    dialog = start({"app.py": "x"})
    assert dialog.repository.count() == 1
    dialog.existing_choice.setChecked(True)
    go(dialog, FILES)
    go(dialog, REVIEW)
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert "app.py" in github.files("team/tools")


def test_failure_and_problem_are_shown(qtbot, start, github):
    github.refuse_push = True
    dialog = start({"app.py": "x", ".gitattributes": "* text=auto\n"})
    go(dialog, FILES)
    go(dialog, REVIEW)
    dialog.next_button.click()
    settle(qtbot, dialog)
    assert dialog.result_title.text() == "Not published" and dialog.open_button.isHidden()
    assert "created me/p on GitHub" in dialog.result_text.text()
    lfs = start({".gitattributes": "*.bin filter=lfs\n"})
    assert lfs.pages.currentIndex() == PROBLEM and "Git LFS" in lfs.problem.text()


def test_cancel_while_loading_closes(qtbot, window, tree, github, monkeypatch):
    import time

    def slow(_project, _rules, _report, cancelled):
        while not cancelled():
            time.sleep(0.01)
        raise Cancelled("Cancelled")

    monkeypatch.setattr(publish, "prepare", slow)
    project = window.inventory.register(str(tree({"p/a.txt": "x"}) / "p"))
    dialog = PublishDialog(project, window.db.path, ACCOUNT, window, GitHubClient(TOKEN, github.base))
    dialog.open()
    dialog.close_button.click()
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=10_000)


def test_publish_without_account_leads_to_the_github_page(window, tree):
    project = window.inventory.register(str(tree({"p/go.mod": "module p"}) / "p"))
    window.reload()
    window._show_project(project.key)
    assert not window.projects.details.publish_button.isHidden()
    window.projects.details.publish_button.click()
    assert window.pages.currentIndex() == main_window.GITHUB
    assert "Connect to GitHub first" in window.github.note.text()


def test_connect_with_token_then_publish(qtbot, window, tree, github, monkeypatch):
    monkeypatch.setattr(main_window.auth, "use_token", lambda token: Account("me", token, 42, stored=False))
    opened = []
    monkeypatch.setattr(main_window.MainWindow, "_open_publish", lambda _self, key: opened.append(key))
    tokens = TokenDialog(window)
    tokens.submitted.connect(window.github.token_submitted)
    tokens.token.setText(TOKEN)
    tokens._submit()
    qtbot.waitUntil(lambda: window.worker is None and window.account is not None, timeout=10_000)
    assert "Connected as me" in window.github.state.text() and "forgotten" in window.github.note.text()
    assert window.inventory.settings.github_login == "me" and tokens.token.text() == ""
    project = window.inventory.register(str(tree({"p/go.mod": "module p"}) / "p"))
    window.publish(project.key)
    assert opened == [project.key]
    window.github.disconnect_button.click()
    qtbot.waitUntil(lambda: window.worker is None and window.account is None, timeout=10_000)
    assert window.inventory.settings.github_login == ""


def test_expired_sign_in_is_explained(qtbot, window, tree, monkeypatch):
    from repobridge.github import GitHubError

    def fail(*_args):
        raise GitHubError("Connect to GitHub again.")

    monkeypatch.setattr(main_window.auth, "connect", fail)
    window.inventory.settings.github_login = "me"
    project = window.inventory.register(str(tree({"p/go.mod": "module p"}) / "p"))
    window.publish(project.key)
    qtbot.waitUntil(lambda: window.worker is None, timeout=10_000)
    assert window.pages.currentIndex() == main_window.GITHUB
    assert window.github.note.text() == "Connect to GitHub again."
    assert not window.github.sign_in.isHidden()
