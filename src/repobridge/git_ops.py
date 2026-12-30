"""Run the installed ``git`` command, and inspect repositories without changing them.

Scanned folders are untrusted. A repository's own config can name programs that
``git status`` runs, so everything of that kind is switched off here.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit

from .errors import AppError, Cancelled
from .models import GitInfo

TIMEOUT_SECONDS = 30
# Settings of the computer's user, as opposed to ones that steer Git to another repository.
KEPT_VARIABLES = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_SSL_CAINFO",
                  "GIT_SSL_CAPATH")


class GitError(AppError):
    """Git could not answer. The message is suitable for display."""

    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output  # Everything Git printed as an error


_found_git: str | None = None


def git_executable() -> str | None:
    """Path of Git. Only success is remembered, so Git installed while the app is open is noticed."""
    global _found_git
    if _found_git is None or not os.path.isfile(_found_git):
        _found_git = _find_on_windows() if os.name == "nt" else shutil.which("git")
    return _found_git


def _find_on_windows() -> str | None:
    """Look beyond this program's own PATH, which is a copy from when it was started.

    Relative PATH entries are skipped, and so is the current folder, which ``shutil.which`` would
    try first: a git.exe lying in a download folder must not be run.
    """
    folders = os.environ.get("PATH", "").split(os.pathsep)
    for value in _registry_values():
        folders += os.path.expandvars(value).split(os.pathsep)
    for variable in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if base := os.environ.get(variable):
            folders.append(os.path.join(base, "Git", "cmd"))
    if base := os.environ.get("LOCALAPPDATA"):
        folders.append(os.path.join(base, "Programs", "Git", "cmd"))
    for folder in folders:
        candidate = os.path.join(folder.strip().strip('"'), "git.exe")
        if os.path.isabs(candidate) and os.path.isfile(candidate):
            return candidate
    return None


def _registry_values() -> list[str]:
    """The current PATH settings, and the folder that Git for Windows records when installed."""
    import winreg

    values = []
    for hive, key, name, suffix in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment", "Path", ""),
        (winreg.HKEY_CURRENT_USER, "Environment", "Path", ""),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GitForWindows", "InstallPath", r"\cmd"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\GitForWindows", "InstallPath", r"\cmd"),
    ):
        try:
            with winreg.OpenKey(hive, key) as handle:
                values.append(str(winreg.QueryValueEx(handle, name)[0]) + suffix)
        except OSError:
            continue
    return values


def _stop(process: subprocess.Popen) -> None:
    """End Git together with the helpers it started, such as git-remote-https."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        process.kill()


def run_bytes(path: str, *args: str, config: tuple[str, ...] = (), env: dict[str, str] | None = None,
              stdin: bytes = b"", timeout: float = TIMEOUT_SECONDS,
              cancelled: Callable[[], bool] = lambda: False,
              on_message: Callable[[str], None] | None = None,
              accepted: tuple[int, ...] = (0,)) -> bytes:
    """Run Git and return its output. Network access is off unless ``env`` allows a protocol."""
    executable = git_executable()
    if not executable:
        raise GitError("Git was not found on this computer")
    command = [executable, "--no-optional-locks", "-C", path,
               "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}"]
    for item in config:
        command += ["-c", item]
    variables = {k: v for k, v in os.environ.items()
                 if not k.upper().startswith("GIT_") or k.upper() in KEPT_VARIABLES}
    variables.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="none", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
    variables.update(env or {})
    # Files instead of pipes: no deadlocks, whatever the amount of input and output.
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
        source.write(stdin)
        source.seek(0)
        try:
            process = subprocess.Popen(
                command + list(args), stdin=source, stdout=output, stderr=subprocess.PIPE, env=variables,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), start_new_session=os.name != "nt")
        except OSError as error:
            raise GitError(f"Git could not be started: {error.strerror or error}") from None
        messages: list[str] = []
        reader = threading.Thread(target=_read_messages, args=(process.stderr, messages, on_message),
                                  daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout
        while True:
            try:
                process.wait(0.05)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    _stop(process)
                    process.wait()
                    raise Cancelled("Cancelled") from None
                if time.monotonic() > deadline:
                    _stop(process)
                    process.wait()
                    raise GitError(f"Git did not answer within {timeout:.0f} seconds") from None
        reader.join(5)
        if process.returncode not in accepted:
            message = "\n".join(messages).strip()
            if "dubious ownership" in message:
                raise GitError("Git refuses this folder because another user account owns it", message)
            first = message.splitlines()[0] if message else f"Git exited with {process.returncode}"
            raise GitError(first, message)
        output.seek(0)
        return output.read()


def _read_messages(stream, messages: list[str], on_message: Callable[[str], None] | None) -> None:
    """Collect error output; progress lines end in a carriage return and are only reported."""
    pending = b""
    with stream:
        while chunk := stream.read1(4096):
            pending += chunk
            *lines, pending = re.split(rb"(?<=[\r\n])", pending)
            for line in lines:
                text = line.decode("utf-8", "replace").strip()
                if text and not line.endswith(b"\r"):
                    messages.append(text)
                if text and on_message:
                    on_message(text)
    if pending.strip():
        messages.append(pending.decode("utf-8", "replace").strip())


def run(path: str, *args: str, **options) -> str:
    return run_bytes(path, *args, **options).decode("utf-8", "replace")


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


def local_config(root: str) -> list[tuple[str, str]]:
    fields = run(root, "config", "--list", "--show-scope", "-z").split("\0")
    entries = []
    for scope, item in zip(fields[::2], fields[1::2], strict=False):
        if scope in ("local", "worktree"):
            key, _, value = item.partition("\n")
            entries.append((key, value))
    return entries


def pending_paths(path: str) -> list[str]:
    """Changed and new files, relative to the repository."""
    output = run(path, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=normal",
                 "--ignore-submodules=dirty")
    return [entry[3:] for entry in output.split("\0") if entry]


def pick_remote(config: list[tuple[str, str]], branch: str) -> str:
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
        config = local_config(root)
        # An empty command disables a filter that the repository itself defines.
        overrides = []
        for key, _ in config:
            if key.startswith("filter.") and key.endswith((".clean", ".smudge", ".process")):
                if "=" in key:
                    raise GitError("Skipped: the repository defines an unusual filter name")
                overrides += [f"{key}=", f"{key.rpartition('.')[0]}.required=false"]
        text = run(path, "status", "--porcelain=v2", "--branch", "--untracked-files=normal",
                    "--ignore-submodules=dirty", "--", ".", config=tuple(overrides))
    except GitError as error:
        return GitInfo(is_repo=True, root=root, error=str(error))
    info = parse_status(text)
    info.root = root
    url = pick_remote(config, info.branch)
    info.github_slug = github_slug(url)
    info.remote_url = strip_credentials(url)
    return info
