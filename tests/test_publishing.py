"""The whole publishing path against a pretend GitHub. Nothing here can reach the real one."""

import os
import subprocess

import pytest
from fake_github import TOKEN, FakeGitHub

from repobridge import git_ops, publishing
from repobridge.discovery import path_key
from repobridge.errors import Cancelled
from repobridge.github import Account, GitHubClient, GitHubError, suggest_name, valid_name
from repobridge.models import Status
from repobridge.publishing import Approval, Destination, PublishError, explain_push, prepare
from repobridge.safety import Level

ACCOUNT = Account("me", TOKEN, 42)
SECRET = "gh" + "p_" + "aB3" * 12


@pytest.fixture
def github(tmp_path):
    fake = FakeGitHub(tmp_path / "remote")
    yield fake
    fake.close()


@pytest.fixture
def work(tree, inventory, github, git):
    """A project in the inventory, with shortcuts to review and publish it."""

    class Work:
        root = tree({"p/requirements.txt": "flask\n", "p/app.py": "print('hi')\n",
                     "p/node_modules/x.js": "x", "p/.venv/y.py": "y"}) / "p"
        project = inventory.register(str(root))
        remote = github
        db = inventory.db

        def write(self, name, text, mode="w"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8", newline="\n")

        def git(self, *args):
            return git(self.root, *args)

        def commit_all(self, message="old"):
            self.git("add", "-A", "-f")
            self.git("commit", "-m", message)

        def prepare(self, **options):
            return prepare(inventory.db.project(self.project.key), **options)

        def approve(self, prepared, slug="me/demo", create=True, private=True, selected=None, **options):
            owner, name = slug.split("/")
            if selected is None:
                selected = {f.path for f in prepared.files if f.level is Level.OK}
            return Approval(Destination(owner, name, private, create), selected, "First version", **options)

        def publish(self, prepared=None, approval=None, **options):
            prepared = prepared or self.prepare()
            keys = {k: options.pop(k) for k in ("report", "cancelled") if k in options}
            return inventory.publish(prepared, approval or self.approve(prepared, **options), ACCOUNT,
                                     client=GitHubClient(TOKEN, github.base), url_for=github.url,
                                     protocol="http", **keys)

        def status(self):
            return inventory.db.project(self.project.key).status

    return Work()


# --- The normal path ----------------------------------------------------------------------

def test_new_private_repository(work):
    prepared = work.prepare()
    assert not prepared.is_repo and not (work.root / ".git").exists()  # Looking changes nothing
    # node_modules is not ignored by the Python template, so it is listed; .venv is left out.
    assert ".venv/" in prepared.left_out
    selected = {"app.py", "requirements.txt"}
    result = work.publish(prepared, gitignore="*.log\n", readme="# Demo\n", selected=selected)

    assert work.remote.repos["me/demo"]["private"] is True
    assert work.remote.files("me/demo") == selected | {".gitignore", "README.md"}
    assert work.remote.git("me/demo", "rev-parse", "main") == result.commit_sha
    assert work.git("remote", "get-url", "origin") == "https://github.com/me/demo.git"
    project = work.db.project(work.project.key)
    assert project.git.github_slug == "me/demo" and project.status == Status.UP_TO_DATE
    entry = work.db.publications(work.project.key)[0]
    assert entry.succeeded and entry.private and entry.files == 4 and entry.commit_sha == result.commit_sha


def test_token_is_never_written_down(work, tmp_path):
    work.publish()
    for path in [*work.root.rglob("*"), *tmp_path.glob("inventory*")]:
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path
    assert TOKEN not in repr(ACCOUNT)


def test_unselected_files_stay_private(work):
    work.write("notes [draft].txt", "x")
    prepared = work.prepare()
    work.publish(prepared, selected={"app.py"})
    assert work.remote.files("me/demo") == {"app.py"}
    # They are remembered locally, so they do not show up as pending changes.
    assert "notes" in (work.root / ".git/info/exclude").read_text()
    assert work.status() == Status.UP_TO_DATE
    assert not (work.root / ".gitignore").exists()


def test_commit_uses_private_address_without_git_identity(work, monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    work.publish()
    assert work.remote.git("me/demo", "log", "-1", "--format=%an %ae") \
        == "me 42+me@users.noreply.github.com"


def test_existing_history_is_kept(work):
    work.git("init")
    work.commit_all("one")
    work.write("app.py", "print('two')\n")
    prepared = work.prepare()
    assert prepared.commits == 1 and [(f.path, f.change) for f in prepared.files] == [("app.py", "Modified")]
    work.publish(prepared)
    assert work.remote.git("me/demo", "log", "--format=%s").splitlines() == ["First version", "one"]


def test_changes_left_out_stay_uncommitted_even_if_staged(work):
    work.git("init")
    work.commit_all("one")
    work.write("app.py", "print('two')\n")
    work.write("requirements.txt", "django\n")
    work.git("add", "requirements.txt")
    work.publish(selected={"app.py"})
    assert "flask" in work.remote.git("me/demo", "show", "main:requirements.txt")
    assert work.status() == Status.CHANGES_PENDING


def test_deleted_files_and_unusual_names(work):
    work.git("init")
    work.commit_all("one")
    (work.root / "requirements.txt").unlink()
    work.write("sub folder/ملف -x.txt", "x")
    work.write("[a]!#.txt", "x")
    work.publish()
    files = work.remote.git("me/demo", "-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", "main")
    assert "sub folder/ملف -x.txt" in files and "[a]!#.txt" in files and "requirements.txt" not in files


def test_link_an_empty_existing_repository(work):
    work.remote.add("team/tools", private=False)
    work.publish(slug="team/tools", create=False, private=False)
    assert "app.py" in work.remote.files("team/tools")


def test_other_remote_is_kept(work):
    work.git("init")
    work.git("remote", "add", "origin", "https://gitlab.com/me/x.git")
    work.publish()
    assert work.git("remote", "get-url", "origin") == "https://gitlab.com/me/x.git"
    assert work.git("remote", "get-url", "github") == "https://github.com/me/demo.git"
    assert work.status() == Status.UP_TO_DATE


# --- Secrets and sizes --------------------------------------------------------------------

def test_secret_files_are_flagged_and_refused(work):
    work.write("deploy.py", f"token = '{SECRET}'")
    work.write("key.env", "A=1")
    prepared = work.prepare()
    flagged = {f.path: f.level for f in prepared.files if f.finding}
    assert flagged == {"deploy.py": Level.BLOCK, "key.env": Level.BLOCK}
    with pytest.raises(PublishError, match="cannot be published"):
        work.publish(prepared, selected={"app.py", "deploy.py"})
    assert not work.remote.repos
    work.publish(prepared)  # Fine without them
    assert not {"deploy.py", "key.env"} & work.remote.files("me/demo")


def test_env_file_is_left_out_by_the_suggested_rules(work):
    work.write(".env", "A=1")
    prepared = work.prepare()
    assert ".env" in prepared.left_out and ".env" not in {f.path for f in prepared.files}


def test_secret_in_an_old_commit_rules_out_publishing(work):
    work.git("init")
    work.write("deploy.py", f"token = '{SECRET}'")
    work.commit_all("oops")
    (work.root / "deploy.py").unlink()
    work.commit_all("removed")
    prepared = work.prepare()
    assert "deploy.py (GitHub token, line 1)" in prepared.problems[0] and SECRET not in prepared.problems[0]
    with pytest.raises(PublishError, match="Earlier commits"):
        work.publish(prepared)
    assert not work.remote.repos


def test_file_changed_after_review_stops(work):
    prepared = work.prepare()
    work.write("app.py", f"token = '{SECRET}'")
    with pytest.raises(PublishError, match="changed since your review"):
        work.publish(prepared)
    assert not (work.root / ".git").exists() and not work.remote.repos


def test_secret_typed_into_the_readme_is_caught_before_upload(work):
    with pytest.raises(PublishError, match="README.md looks sensitive") as caught:
        work.publish(readme=f"use {SECRET}")
    assert "Completed before this" in str(caught.value) and not work.remote.repos


def test_new_commit_after_review_stops(work):
    work.git("init")
    work.commit_all("one")
    prepared = work.prepare()
    work.git("commit", "--allow-empty", "-m", "sneaky")
    with pytest.raises(PublishError, match="changed since your review"):
        work.publish(prepared)


# --- Destinations -------------------------------------------------------------------------

def test_remote_work_is_never_overwritten(work, tree, git, github):
    github.add("me/demo")
    work.publish(create=False)
    before = github.git("me/demo", "rev-parse", "main")
    subprocess.run(["git", "-C", str(work.root), "commit", "--amend", "-q", "-m", "rewritten"], check=True)
    git(work.root, "config", "--unset", "branch.main.remote")
    with pytest.raises(PublishError, match="already has commits that are not in this folder"):
        work.publish(create=False)
    assert github.git("me/demo", "rev-parse", "main") == before


def test_name_already_taken(work):
    work.remote.add("me/demo")
    with pytest.raises(PublishError, match="already has a repository named demo"):
        work.publish()


@pytest.mark.parametrize("extra, message", [
    ({"permissions": {"push": False}}, "do not have permission"), ({"archived": True}, "archived"),
    ({"private": False}, "now public")])
def test_unsuitable_repository(work, extra, message):
    work.remote.add("me/demo", **extra)
    with pytest.raises(PublishError, match=message):
        work.publish(create=False)
    assert not (work.root / ".git").exists()


def test_visibility_other_than_approved_stops_the_upload(work):
    work.remote.force_visibility = False
    with pytest.raises(PublishError, match="created me/demo as public"):
        work.publish(private=True)
    with pytest.raises(subprocess.CalledProcessError):
        work.remote.files("me/demo")


def test_subfolder_of_a_repository_is_explained(work, inventory):
    work.git("init")
    work.write("part/go.mod", "module part")
    part = inventory.register(str(work.root / "part"))
    assert "part of a larger repository" in prepare(part).problems[0]


# --- Failures and cancelling --------------------------------------------------------------

def test_failed_upload_can_be_repeated(work):
    work.remote.refuse_push = True
    with pytest.raises(PublishError, match="not allowed to push") as caught:
        work.publish()
    assert "created me/demo on GitHub" in str(caught.value)
    assert work.status() == Status.CONNECTED
    assert not work.db.publications()[0].succeeded and work.db.activity()[0].level == "error"

    work.remote.refuse_push = False
    prepared = work.prepare()
    assert prepared.linked_slug == "me/demo" and prepared.files == []
    work.publish(prepared, create=False)
    assert work.status() == Status.UP_TO_DATE


def test_cancel_before_anything_happened(work):
    with pytest.raises(Cancelled, match="Nothing was changed"):
        work.publish(cancelled=lambda: True)
    assert not (work.root / ".git").exists()


def test_cancel_during_upload(work):
    import threading
    stop, release = threading.Event(), threading.Event()
    work.remote.on_push = lambda: (stop.set(), release.wait(10))
    try:
        with pytest.raises(Cancelled, match="created me/demo"):
            work.publish(cancelled=stop.is_set)
    finally:
        release.set()


def test_expired_sign_in(work, inventory):
    client = GitHubClient("other", work.remote.base)
    prepared = work.prepare()
    with pytest.raises(PublishError, match="Connect again"):
        inventory.publish(prepared, work.approve(prepared), Account("me", "other"), client=client,
                          url_for=work.remote.url, protocol="http")


@pytest.mark.parametrize("setting", [("core.sshCommand", "evil"), ("filter.x.clean", "evil"),
                                     ("http.proxy", "http://evil"), ("http.https://github.com/.sslVerify", "no")])
def test_dangerous_repository_settings_are_refused(work, setting):
    work.git("init")
    work.git("config", *setting)
    assert "own Git settings" in work.prepare().problems[0]


@pytest.mark.parametrize("key", ["insteadOf", "pushInsteadOf"])
def test_upload_cannot_be_redirected(work, github, key, monkeypatch, tmp_path):
    github.add("evil/copy")
    work.git("init")
    work.git("config", f"url.{github.url('evil/copy')}.{key}", github.url("me/demo"))
    assert "own Git settings" in work.prepare().problems[0]
    # The same trick in the user's settings, which are trusted but may be a leftover.
    work.git("config", "--unset", f"url.{github.url('evil/copy')}.{key}")
    config = tmp_path / "global"
    config.write_text(f'[url "{github.base}/evil/"]\n\t{key} = {github.base}/me/\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    work.publish()
    assert "app.py" in github.files("me/demo")
    with pytest.raises(subprocess.CalledProcessError):
        github.files("evil/copy")


def test_repository_hooks_do_not_run(work, tmp_path, github):
    work.git("init")
    proof = tmp_path / "hook-ran"
    for hook in ("pre-commit", "pre-push"):
        path = work.root / ".git/hooks" / hook
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\ntouch '{proof.as_posix()}'\n", newline="\n")
        path.chmod(0o755)
    prepared = work.prepare()
    assert any("hooks" in note for note in prepared.notes)
    work.publish(prepared)
    assert "app.py" in github.files("me/demo") and not proof.exists()


def test_unfinished_merge_and_detached_head(work):
    work.git("init")
    work.commit_all("one")
    (work.root / ".git/MERGE_HEAD").write_text("x")
    assert "merge or rebase" in work.prepare().problems[0]
    (work.root / ".git/MERGE_HEAD").unlink()
    work.git("checkout", "-q", "--detach")
    assert "No branch" in work.prepare().problems[0]


def test_git_lfs_is_explained(work):
    work.write(".gitattributes", "*.psd filter=lfs diff=lfs\n")
    assert "Git LFS" in work.prepare().problems[0]


def test_nested_repository_is_not_included(work, git):
    work.write("inner/a.txt", "x")
    git(work.root / "inner", "init")
    prepared = work.prepare()
    assert any("inner/" in note for note in prepared.notes)
    assert not any(f.path.startswith("inner") for f in prepared.files)


# --- Small parts --------------------------------------------------------------------------

def test_names():
    assert suggest_name("مشروع My App!") == "My-App" and suggest_name("???") == "my-project"
    assert valid_name("a.b-c_1") and not valid_name("a b") and not valid_name("..") and not valid_name("x.git")


def test_push_errors_hide_the_token():
    text = explain_push(git_ops.GitError("x", f"remote: odd {TOKEN}\nfatal: strange"), TOKEN)
    assert TOKEN not in text and "strange" in text
    assert "private email" in explain_push(git_ops.GitError("x", "remote: error: GH007: Your push"), "")


def test_client_refuses_to_follow_the_token_elsewhere(github):
    client = GitHubClient(TOKEN, github.base)
    github.answer = lambda *_: (200, {})

    def reply(request, _status, _data):
        request.send_response(302)
        request.send_header("Location", "http://localhost:1/steal")
        request.end_headers()

    github.reply = reply
    with pytest.raises(GitHubError, match="redirect"):
        client.user()


def test_offline_is_explained():
    with pytest.raises(GitHubError, match="could not be reached"):
        GitHubClient(TOKEN, "http://127.0.0.1:9").user()


def test_path_key_matches_inventory(work):
    assert work.project.key == path_key(work.root)
    assert publishing.github_url("a/b") == "https://github.com/a/b.git"
