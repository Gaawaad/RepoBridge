"""Clicks through the synchronization page and window, against the pretend GitHub."""

import subprocess

import pytest
from fake_github import TOKEN
from PySide6.QtWidgets import QMessageBox

from repobridge import paths
from repobridge.database import Database
from repobridge.github import Account, GitHubClient
from repobridge.models import Status
from repobridge.publishing import Approval, Destination, prepare
from repobridge.ui import main_window, sync_dialog, theme
from repobridge.ui.assistant import PROBLEM
from repobridge.ui.main_window import SYNC, MainWindow
from repobridge.ui.sync_dialog import CONFLICTS, RESULT, REVIEW, SyncDialog
from repobridge.ui.sync_page import MODES

ACCOUNT = Account("me", TOKEN, 42)


@pytest.fixture
def window(qtbot, qapp, github, monkeypatch):
    """The real window. Everything it would send to GitHub goes to the pretend one."""
    theme.apply(qapp)
    options = {"client": GitHubClient(TOKEN, github.base), "url_for": github.url, "protocol": "http"}
    for name in ("prepare_sync", "synchronize", "synchronize_unattended", "check_for_changes"):
        original = getattr(main_window.Inventory, name)

        def redirected(self, *args, _original=original, **kwargs):
            return _original(self, *args, **{**kwargs, **options})

        monkeypatch.setattr(main_window.Inventory, name, redirected)
    monkeypatch.setattr(main_window, "GitHubClient", lambda token: GitHubClient(token, github.base))
    window = MainWindow(Database(paths.database_path()))
    window.timer.stop()
    window.account = ACCOUNT
    window.inventory.settings.github_login = "me"
    qtbot.addWidget(window)
    window.show()
    yield window
    window.close()
    window.db.close()


@pytest.fixture
def root(window, tree, github):
    """A published project, shown on the synchronization page."""
    root = tree({"p/app.py": "start\n", "p/.gitignore": "*.log\n"}) / "p"
    project = window.inventory.register(str(root))
    prepared = prepare(project)
    window.inventory.publish(
        prepared, Approval(Destination("me", "p", True, True), {f.path for f in prepared.files}, "First"), ACCOUNT,
        client=GitHubClient(TOKEN, github.base), url_for=github.url, protocol="http")
    window.reload()
    window.go_to(SYNC)
    return root


@pytest.fixture
def elsewhere(root, github, git, tmp_path):
    def change(files):
        other = tmp_path / "other"
        if not other.exists():
            subprocess.run(["git", "clone", "-q", str(github.path("me/p")), str(other)], check=True)
        for name, text in files.items():
            (other / name).write_text(text, encoding="utf-8", newline="\n")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "from elsewhere")
        git(other, "push", "-q")

    return change


def settle(qtbot, window):
    qtbot.waitUntil(lambda: window.worker is None and window.background is None and window.reader is None
                    and (window.dialog is None or window.dialog._worker is None), timeout=30_000)


def open_dialog(qtbot, window) -> SyncDialog:
    window.sync.sync.click()
    settle(qtbot, window)
    return window.dialog


def status(window):
    return window.db.projects()[0].status


def test_upload_and_receive(qtbot, window, root, elsewhere, github):
    (root / "app.py").write_text("mine\n")
    elsewhere({"new.py": "n\n"})
    dialog = open_dialog(qtbot, window)
    assert dialog.pages.currentIndex() == REVIEW
    assert [f.path for f in dialog.tree.selected()] == ["app.py"] and dialog.message.text() == "Update app.py"
    assert "from elsewhere" in dialog.incoming.toPlainText() and "New: new.py" in dialog.incoming.toPlainText()
    assert not (root / "new.py").exists() and github.git("me/p", "show", "main:app.py") == "start"
    assert not dialog.next_button.autoDefault() and not dialog.next_button.isDefault()
    dialog.next_button.click()
    settle(qtbot, window)
    assert dialog.result_title.text() == "Synchronized", dialog.result_text.text()
    assert (root / "new.py").exists() and github.git("me/p", "show", "main:app.py") == "mine"
    dialog.close_button.click()
    settle(qtbot, window)
    assert status(window) is Status.UP_TO_DATE
    texts = [window.sync.commits.item(i).text() for i in range(window.sync.commits.count())]
    assert len(texts) == 4 and "Merge changes" in texts[0] and "not on GitHub" not in "".join(texts)
    assert "Manual" in window.sync.runs.item(0).text()


def test_up_to_date(qtbot, window, root):
    dialog = open_dialog(qtbot, window)
    assert dialog.pages.currentIndex() == RESULT and dialog.result_title.text() == "Already up to date"


def test_conflict_is_decided_by_the_user(qtbot, window, root, elsewhere, github):
    (root / "app.py").write_text("mine\n")
    (root / "b.py").write_text("my b\n")
    elsewhere({"app.py": "theirs\n", "b.py": "their b\n"})
    dialog = open_dialog(qtbot, window)
    assert "you changed it too" in dialog.incoming.toPlainText()
    dialog.next_button.click()
    settle(qtbot, window)
    assert dialog.pages.currentIndex() == CONFLICTS and not dialog.next_button.isEnabled()
    assert (root / "app.py").read_text() == "mine\n"
    dialog.keep_text.click()
    assert not dialog.next_button.isEnabled()  # The markers are still there
    dialog.editor.setPlainText("combined\n")
    assert dialog.next_button.text() == "1 left to decide"
    dialog.conflict_list.setCurrentRow(1)
    assert not any(c.isChecked() for c in (dialog.keep_mine, dialog.keep_theirs, dialog.keep_text))
    dialog.keep_theirs.click()
    dialog.conflict_list.setCurrentRow(0)
    assert dialog.keep_text.isChecked() and dialog.editor.toPlainText() == "combined\n"
    dialog.next_button.click()
    settle(qtbot, window)
    assert dialog.result_title.text() == "Synchronized", dialog.result_text.text()
    assert (root / "app.py").read_text() == "combined\n" and (root / "b.py").read_text() == "their b\n"
    assert github.git("me/p", "show", "main:app.py") == "combined"


def test_flagged_file_needs_confirmation(qtbot, window, root, github):
    (root / "wifi.ino").write_text('const char* password = "MyHomeWifi1";')
    dialog = open_dialog(qtbot, window)
    assert dialog.tree.selected() == [] and not dialog.next_button.isEnabled()
    dialog.tree.items()[0].setCheckState(0, sync_dialog.Qt.CheckState.Checked)
    assert not dialog.next_button.isEnabled()
    dialog.confirm_flagged.setChecked(True)
    dialog.next_button.click()
    settle(qtbot, window)
    assert "wifi.ino" in github.files("me/p")


def test_failure_and_problem(qtbot, window, root, github):
    (root / "app.py").write_text("mine\n")
    dialog = open_dialog(qtbot, window)
    github.refuse_push = True
    dialog.next_button.click()
    settle(qtbot, window)
    assert dialog.result_title.text() == "Not synchronized"
    dialog.close_button.click()
    assert status(window) is Status.SYNC_FAILED and not window.sync.problem.isHidden()
    github.refuse_push = False
    github.repos["me/p"]["archived"] = True
    assert open_dialog(qtbot, window).pages.currentIndex() == PROBLEM


def test_check_for_changes(qtbot, window, root, elsewhere):
    elsewhere({"new.py": "n\n"})
    assert status(window) is Status.UP_TO_DATE
    window.sync.check.click()
    settle(qtbot, window)
    assert status(window) is Status.CHANGES_PENDING and "Checked" in window.sync.note.text()


def choose_mode(qtbot, window, mode):
    index = next(i for i, m in enumerate(MODES) if m[1] == mode)
    window.sync.mode.setCurrentIndex(index)
    window.sync.mode.activated.emit(index)
    settle(qtbot, window)


def press(box, role):
    next(b for b in box.buttons() if box.buttonRole(b) == role).click()


def test_automatic_needs_approval(qtbot, window, root, github):
    choose_mode(qtbot, window, "automatic")
    assert "me/p" in window.approval.text() and "private" in window.approval.text()
    press(window.approval, QMessageBox.ButtonRole.RejectRole)
    assert window.db.sync_rules().get(window.db.projects()[0].key, None) is None \
        or window.db.sync_rules()[window.db.projects()[0].key].mode == "manual"
    (root / "app.py").write_text("mine\n")
    window.run_due()
    settle(qtbot, window)
    assert github.git("me/p", "show", "main:app.py") == "start"  # Refused, so nothing happens

    choose_mode(qtbot, window, "automatic")
    press(window.approval, QMessageBox.ButtonRole.AcceptRole)
    assert window.sync.mode.currentText().startswith("Automatically")
    window.run_due()
    settle(qtbot, window)
    assert github.git("me/p", "show", "main:app.py") == "mine" and status(window) is Status.UP_TO_DATE

    choose_mode(qtbot, window, "manual")
    assert window.db.sync_rules()[window.db.projects()[0].key].mode == "manual"


def test_schedule_waits_when_signed_out(qtbot, window, root, monkeypatch):
    choose_mode(qtbot, window, "scheduled")
    press(window.approval, QMessageBox.ButtonRole.AcceptRole)
    window.account = None
    calls = []

    def refuse(*args):
        calls.append(args)
        raise main_window.auth.GitHubError("Connect again.")

    monkeypatch.setattr(main_window.auth, "connect", refuse)
    for _ in range(2):
        window.run_due()
        settle(qtbot, window)
    assert len(calls) == 1 and calls[0][0] is False  # Never opens a sign-in window by itself
    assert "waiting" in window.sync.note.text()


def test_closing_during_background_work(qtbot, window, root):
    choose_mode(qtbot, window, "automatic")
    press(window.approval, QMessageBox.ButtonRole.AcceptRole)
    window.run_due()
    window.close()
    assert window.background is None and window.reader is None
