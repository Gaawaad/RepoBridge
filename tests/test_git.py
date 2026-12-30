import os
import sys

import pytest

from repobridge import git_ops
from repobridge.git_ops import github_slug, inspect, parse_status, strip_credentials
from repobridge.models import GitInfo, Project, Status


@pytest.mark.parametrize("url, slug", [
    ("https://github.com/me/app.git", "me/app"),
    ("https://user:ghp_secret@github.com/me/app", "me/app"),
    ("git@github.com:me/my.app.git", "me/my.app"),
    ("ssh://git@github.com/me/app.git", "me/app"),
    ("ssh://git@ssh.github.com:443/me/app.git", "me/app"),
    ("git@github.com-work:me/app.git", "me/app"),
    ("https://gitlab.com/me/app.git", ""),
    ("https://github.com.evil.example/me/app", ""),
    ("https://evil.example/github.com/me/app", ""),
    ("/srv/git/app.git", ""),
    ("", ""),
])
def test_github_slug(url, slug):
    assert github_slug(url) == slug


@pytest.mark.parametrize("url, clean", [
    ("https://me:ghp_secret@github.com/me/app.git", "https://github.com/me/app.git"),
    ("https://ghp_secret@github.com/me/app.git", "https://github.com/me/app.git"),
    ("https://host/x.git?token=secret", "https://host/x.git"),
    ("ssh://git:pw@host:22/x.git", "ssh://git@host:22/x.git"),
    ("git@github.com:me/app.git", "git@github.com:me/app.git"),
])
def test_credentials_are_removed(url, clean):
    assert strip_credentials(url) == clean


def test_parse_status():
    info = parse_status("# branch.oid abc\n# branch.head main\n# branch.upstream origin/main\n"
                        "# branch.ab +2 -3\n1 .M N... 1 1 1 a b f.txt\n2 R. N... 1 1 1 a b R100 g\th\n"
                        "u UU N... 1 1 1 1 a b c x\n? new\n! ignored\n")
    assert (info.branch, info.ahead, info.behind) == ("main", 2, 3)
    assert (info.changed_files, info.conflicts, info.has_upstream) == (4, 1, True)


def test_parse_status_without_commits():
    info = parse_status("# branch.oid (initial)\n# branch.head main\n")
    assert not info.has_commits and not info.has_upstream


def status_of(info):
    return Project(key="k", path="p", name="n", kind="Go", git=info).status


@pytest.mark.parametrize("info, status", [
    (GitInfo(), Status.LOCAL_ONLY),
    (GitInfo(is_repo=True, changed_files=3), Status.LOCAL_ONLY),
    (GitInfo(is_repo=True, remote_url="x"), Status.OTHER_REMOTE),
    (GitInfo(is_repo=True, remote_url="x", github_slug="a/b"), Status.CONNECTED),
    (GitInfo(is_repo=True, remote_url="x", github_slug="a/b", has_upstream=True), Status.UP_TO_DATE),
    (GitInfo(is_repo=True, remote_url="x", github_slug="a/b", behind=1), Status.CHANGES_PENDING),
    (GitInfo(is_repo=True, error="boom"), Status.CHECK_FAILED),
])
def test_status_rules(info, status):
    assert status_of(info) == status


def test_repository_lifecycle(tree, git, tmp_path):
    """Local commits, a GitHub-looking remote, tracking, then pending work. No network."""
    root = tree({"a.txt": "1", "sub/b.txt": "1"})
    assert not inspect(str(root)).is_repo
    git(root, "init")
    assert not inspect(str(root)).has_commits
    git(root, "add", ".")
    git(root, "commit", "-m", "first")
    bare = tmp_path / "bare.git"
    git(root, "init", "--bare", str(bare))
    git(root, "remote", "add", "origin", str(bare))
    git(root, "push", "-u", "origin", "main")
    git(root, "remote", "set-url", "origin", "https://x:ghp_secret@github.com/me/app.git")

    info = inspect(str(root))
    assert status_of(info) == Status.UP_TO_DATE
    assert info.github_slug == "me/app" and "secret" not in info.remote_url

    (root / "a.txt").write_text("22")
    assert inspect(str(root)).changed_files == 1
    assert inspect(str(root / "sub")).changed_files == 0  # Only this subfolder counts
    git(root, "commit", "-am", "second")
    info = inspect(str(root))
    assert info.ahead == 1 and status_of(info) == Status.CHANGES_PENDING


def test_repository_config_cannot_run_programs(tree, git, tmp_path):
    root = tree({"a.txt": "1", ".gitattributes": "* filter=evil"})
    git(root, "init")
    git(root, "add", ".")
    git(root, "commit", "-m", "first")
    by_filter, by_monitor = tmp_path / "filter-ran", tmp_path / "monitor-ran"
    git(root, "config", "filter.evil.clean", f"touch '{by_filter.as_posix()}'; cat")
    git(root, "config", "filter.evil.required", "true")
    git(root, "config", "core.fsmonitor", f"touch '{by_monitor.as_posix()}'; false")
    # Same size, new date: Git has to read the file, and therefore filter it.
    (root / "a.txt").write_text("2")
    os.utime(root / "a.txt", (1000, 1000))

    info = inspect(str(root))
    assert info.changed_files == 1 and not info.error
    assert not by_filter.exists() and not by_monitor.exists()

    # Plain Git does run them, so the check above means something.
    git(root, "status")
    if not by_filter.exists() and not by_monitor.exists():
        pytest.skip("This git command is wrapped and already blocks repository programs")
    assert by_filter.exists() and by_monitor.exists()


def test_missing_git_is_an_explained_failure(tree, monkeypatch):
    root = tree({".git/HEAD": "ref: refs/heads/main"})
    monkeypatch.setattr(git_ops, "git_executable", lambda: None)
    info = inspect(str(root))
    assert info.is_repo and "not found" in info.error


def test_damaged_repository_is_an_explained_failure(tree):
    info = inspect(str(tree({".git/HEAD": "garbage"})))
    assert info.is_repo and info.error


def test_git_installed_later_is_noticed(monkeypatch):
    real = git_ops.git_executable()
    monkeypatch.setattr(git_ops, "_found_git", None)
    monkeypatch.setattr(git_ops, "_find_on_windows", lambda: None)
    monkeypatch.setattr(git_ops.shutil, "which", lambda _name: None)
    assert git_ops.git_executable() is None
    monkeypatch.setattr(git_ops, "_find_on_windows", lambda: real)
    monkeypatch.setattr(git_ops.shutil, "which", lambda _name: real)
    assert git_ops.git_executable() == real


@pytest.mark.skipif(sys.platform != "win32", reason="Windows installation only")
def test_git_is_found_with_an_outdated_path(monkeypatch, tmp_path):
    """The state of an app that was opened before Git was installed."""
    monkeypatch.setattr(git_ops, "_found_git", None)
    monkeypatch.setenv("PATH", r"C:\Windows\System32")
    (tmp_path / "git.exe").write_bytes(b"planted")
    monkeypatch.chdir(tmp_path)
    found = git_ops.git_executable()
    assert found and not found.startswith(str(tmp_path))
    assert git_ops.run(str(tmp_path), "--version").startswith("git version")
    assert git_ops.run(str(tmp_path), "credential-manager", "--version")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows installation only")
def test_standard_folder_is_enough(monkeypatch):
    monkeypatch.setattr(git_ops, "_found_git", None)
    monkeypatch.setattr(git_ops, "_registry_values", list)
    monkeypatch.setenv("PATH", "")
    assert git_ops.git_executable()
