"""Sign-in through Git's credential system, with a small stand-in for the credential manager."""

import sys

import pytest
from fake_github import TOKEN, FakeGitHub

from repobridge.errors import AppError
from repobridge.github import GitHubClient, GitHubError, auth

HELPER = """
import json, os, pathlib, sys
store = pathlib.Path(sys.argv[1]); action = sys.argv[2]
given = dict(l.split("=", 1) for l in sys.stdin.read().splitlines() if "=" in l)
if action == "store":
    store.write_text(json.dumps(given))
elif action == "erase":
    store.unlink(missing_ok=True)
elif action == "get":
    if store.exists():
        saved = json.loads(store.read_text())
        print("username=" + saved["username"]); print("password=" + saved["password"])
    elif os.environ.get("GCM_INTERACTIVE") == "auto" and "SIGN_IN" in os.environ:
        print("username=me"); print("password=" + os.environ["SIGN_IN"])
"""


@pytest.fixture
def client(tmp_path):
    fake = FakeGitHub(tmp_path / "remote")
    yield lambda token: GitHubClient(token, fake.base)
    fake.close()


@pytest.fixture
def store(tmp_path, monkeypatch):
    script, store = tmp_path / "helper.py", tmp_path / "store.json"
    script.write_text(HELPER)
    config = tmp_path / "config"
    python = sys.executable.replace("\\", "/")
    command = f"!'{python}' '{script.as_posix()}' '{store.as_posix()}'"
    config.write_text(f'[credential]\n\thelper = "{command}"\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return store


def test_browser_sign_in(store, client, monkeypatch):
    monkeypatch.setenv("SIGN_IN", TOKEN)
    account = auth.connect(interactive=True, client=client)
    assert (account.login, account.stored) == ("me", True)
    assert account.private_email == "42+me@users.noreply.github.com"


def test_silent_connect_never_asks(store, client, monkeypatch):
    monkeypatch.setenv("SIGN_IN", TOKEN)
    with pytest.raises(GitHubError, match="Connect to GitHub again"):
        auth.connect(interactive=False, client=client)


def test_token_is_kept_by_git_and_can_be_removed(store, client):
    account = auth.use_token(f" {TOKEN}\n", client)
    assert account.stored and store.exists()
    assert auth.connect(interactive=False, login="me", client=client).login == "me"
    auth.disconnect(account, sign_out_git=False)
    assert store.exists()
    auth.disconnect(account, sign_out_git=True)
    assert not store.exists()


def test_expired_credential_is_removed(store, client):
    store.write_text('{"username": "me", "password": "expired"}')
    with pytest.raises(GitHubError, match="expired"):
        auth.connect(interactive=True, client=client)
    assert not store.exists()


def test_rejected_and_malformed_tokens(store, client):
    with pytest.raises(GitHubError, match="did not accept"):
        auth.use_token("wrong", client)
    with pytest.raises(AppError, match="does not look like"):
        auth.use_token("two\nlines", client)
    assert not store.exists()


def test_without_credential_manager(client, tmp_path, monkeypatch):
    # Windows test machines have the real one, which would open a sign-in window here.
    monkeypatch.setattr(auth, "_helper_config", tuple)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    with pytest.raises(AppError, match="Git Credential Manager"):
        auth.connect(interactive=True, client=client)
    assert auth.use_token(TOKEN, client).stored is False


def test_plain_text_store_is_not_used(client, tmp_path, monkeypatch):
    config = tmp_path / "config"
    target = tmp_path / "plain"
    config.write_text(f"[credential]\n\thelper = store --file={target.as_posix()}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    assert auth.use_token(TOKEN, client).stored is False
    assert not target.exists()


def test_credential_manager_is_used_even_if_switched_off(monkeypatch):
    monkeypatch.setattr(auth, "_helpers", list)
    monkeypatch.setattr(auth.git_ops, "run", lambda *_args, **_options: "2.6.1")
    assert auth._helper_config() == ("credential.helper=manager",)
    monkeypatch.setattr(auth, "_helpers", lambda: ["manager", ""])
    assert auth._helper_config() == ()


def test_missing_git_is_named_as_the_reason(monkeypatch):
    monkeypatch.setattr(auth.git_ops, "git_executable", lambda: None)
    with pytest.raises(AppError, match="Install Git for Windows"):
        auth.connect(interactive=True)
