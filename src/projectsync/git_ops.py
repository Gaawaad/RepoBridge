"""Read-only Git inspection through the installed ``git`` command.

Scanned folders are untrusted. A repository's own config can name programs that
``git status`` runs, so everything of that kind is switched off here.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from .models import GitInfo

TIMEOUT_SECONDS = 30


class GitError(Exception):
    """Git could not answer. The message is suitable for display."""


@lru_cache(maxsize=1)
def git_executable() -> str | None:
    return shutil.which("git")


def _run(path: str, *args: str, config: tuple[str, ...] = ()) -> str:
    executable = git_executable()
    if not executable:
        raise GitError("Git is not installed or not on PATH")
    command = [executable, "--no-optional-locks", "-C", path,
               "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}"]
    for item in config:
        command += ["-c", item]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="none", GIT_NO_LAZY_FETCH="1",
               LC_ALL="C")
    try:
        done = subprocess.run(
            command + list(args), capture_output=True, env=env, timeout=TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise GitError(f"Git did not answer within {TIMEOUT_SECONDS} seconds") from None
    except OSError as error:
        raise GitError(f"Git could not be started: {error.strerror or error}") from None
    if done.returncode:
        message = done.stderr.decode("utf-8", "replace").strip()
        if "dubious ownership" in message:
            raise GitError("Git refuses this folder because another user account owns it")
        raise GitError(message.splitlines()[0] if message else f"Git exited with {done.returncode}")
    return done.stdout.decode("utf-8", "replace")


def find_root(path: str) -> str:
    """Nearest folder at or above ``path`` that holds a repository, or an empty string."""
    current = os.path.abspath(path)
    while True:
        marker = os.path.join(current, ".git")
        if os.path.isfile(marker) or os.path.isfile(os.path.join(marker, "HEAD")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        current = parent


def strip_credentials(url: str) -> str:
    """Remove user names, passwords and tokens from a remote URL."""
    if "://" not in url:
        return url  # scp form (git@host:path) and local paths carry no secret
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    host = parts.netloc.rpartition("@")[2]
    if parts.scheme == "ssh" and "@" in parts.netloc:
        host = parts.netloc.rpartition("@")[0].split(":")[0] + "@" + host
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def github_slug(url: str) -> str:
    """Return ``owner/repo`` for a github.com remote, otherwise an empty string."""
    match = re.match(
        r"^(?:(?:https?|ssh|git)://(?:[^/@]*@)?(?P<host>[^/:]+)(?::\d+)?/"
        r"|(?:[^/@:]+@)?(?P<scp>[^/:]+):/?)"
        r"(?P<owner>[A-Za-z0-9-]+)/(?P<repo>[A-Za-z0-9._-]+?)(?:\.git)?/?$", url)
    if not match:
        return ""
    host = (match["host"] or match["scp"]).lower()
    # "github.com-work" is the usual ~/.ssh/config alias for a second account.
    known = host in {"github.com", "www.github.com", "ssh.github.com"} \
        or host.startswith("github.com-")
    return f"{match['owner']}/{match['repo']}" if known else ""


def parse_status(text: str) -> GitInfo:
    """Parse ``git status --porcelain=v2 --branch``."""
    info = GitInfo(is_repo=True, has_commits=True)
    for line in text.splitlines():
        if line == "# branch.oid (initial)":
            info.has_commits = False
        elif line.startswith("# branch.head "):
            info.branch = line[len("# branch.head "):]
        elif line.startswith("# branch.ab "):
            # Only printed when the upstream branch really exists.
            ahead, behind = line.split()[2:4]
            info.has_upstream = True
            info.ahead, info.behind = int(ahead), -int(behind)
        elif line[:2] in ("1 ", "2 ", "u ", "? "):
            info.changed_files += 1
            info.conflicts += line.startswith("u ")
    return info


def _local_config(root: str) -> list[tuple[str, str]]:
    fields = _run(root, "config", "--list", "--show-scope", "-z").split("\0")
    entries = []
    for scope, item in zip(fields[::2], fields[1::2], strict=False):
        if scope in ("local", "worktree"):
            key, _, value = item.partition("\n")
            entries.append((key, value))
    return entries


def _pick_remote(config: list[tuple[str, str]], branch: str) -> str:
    urls: dict[str, str] = {}
    tracking = ""
    for key, value in config:
        if key.startswith("remote.") and key.endswith(".url"):
            urls.setdefault(key[len("remote."):-len(".url")], value)
        elif key == f"branch.{branch}.remote":
            tracking = value
    return urls.get(tracking) or urls.get("origin") or next(iter(urls.values()), "")


def inspect(path: str) -> GitInfo:
    """Describe the repository state of ``path``. Never raises and never writes."""
    root = find_root(path)
    if not root:
        return GitInfo()
    try:
        config = _local_config(root)
        # An empty command disables a filter that the repository itself defines.
        overrides = []
        for key, _ in config:
            if key.startswith("filter.") and key.endswith((".clean", ".smudge", ".process")):
                if "=" in key:
                    raise GitError("Skipped: the repository defines an unusual filter name")
                overrides += [f"{key}=", f"{key.rpartition('.')[0]}.required=false"]
        text = _run(path, "status", "--porcelain=v2", "--branch", "--untracked-files=normal",
                    "--ignore-submodules=dirty", "--", ".", config=tuple(overrides))
    except GitError as error:
        return GitInfo(is_repo=True, root=root, error=str(error))
    info = parse_status(text)
    info.root = root
    url = _pick_remote(config, info.branch)
    info.github_slug = github_slug(url)
    info.remote_url = strip_credentials(url)
    return info
