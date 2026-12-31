"""Copy a repository from GitHub to this computer.

The copy is made in a temporary folder next to the destination and renamed at the end, so a failure or
a cancellation never leaves half a project behind, and an existing folder is never touched.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable

from .errors import AppError, Cancelled
from .git_ops import GitError, github_slug, run
from .github.auth import Account
from .publishing import github_url, network_options

CLONE_SECONDS = 4 * 3600
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?")


class CloneError(AppError):
    pass


def parse_slug(text: str) -> str:
    """"owner/name" from that form or from any GitHub address; empty if it is neither."""
    text = text.strip().rstrip("/")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+", text):
        return text.removesuffix(".git")
    if text.lower().startswith(("github.com/", "www.github.com/")):
        text = "https://" + text
    text = text.replace("://www.github.com/", "://github.com/")
    if match := re.match(r"(https?://github\.com/[^/\s]+/[^/\s?#]+)", text):
        text = match[1]
    slug = github_slug(text)
    return slug if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+", slug) else ""


def folder_problem(parent: str, name: str) -> str:
    """Why this destination cannot be used; empty if it can."""
    if not os.path.isabs(parent) or not os.path.isdir(parent):
        return "Choose a folder that exists."
    if not name or name in (".", "..") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name[-1] in ". " \
            or _RESERVED.fullmatch(name):
        return "This folder name cannot be used on Windows. Choose another one."
    if os.path.lexists(os.path.join(parent, name)):
        return f"{os.path.join(parent, name)} exists already. Choose another name or folder."
    return ""


def explain(error: GitError, token: str) -> str:
    text = error.output or str(error)
    for needles, explanation in (
        (("could not read Username", "Authentication failed"), "GitHub did not accept the sign-in. Connect again."),
        (("not found", "error: 403"), "The repository does not exist, or your sign-in may not read it."),
        (("Could not resolve host", "Failed to connect"),
         "GitHub could not be reached. Check your internet connection."),
        (("No space left", "not enough space"), "The disk is full."),
        (("Filename too long", "invalid path"), "The repository has file names that this computer cannot store. "
                                                "A folder with a shorter path may help."),
    ):
        if any(needle in text for needle in needles):
            return explanation + " Nothing was kept."
    detail = "\n".join(line for line in map(str.strip, text.splitlines()) if line)[-600:]
    return "The download failed. Git said:\n" + (detail.replace(token, "***") if token else detail)


def _remove(folder: str) -> None:
    """Git marks its files read-only, which stops deletion on Windows."""
    def retry(function, path, _error) -> None:
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            function(path)
        except OSError:
            pass

    shutil.rmtree(folder, onerror=retry)


def clone(slug: str, parent: str, name: str, account: Account,
          report: Callable[[str, int], None] = lambda _m, _p: None, cancelled: Callable[[], bool] = lambda: False,
          url_for: Callable[[str], str] = github_url, protocol: str = "https") -> str:
    """Returns the folder of the new copy."""
    if problem := folder_problem(parent, name):
        raise CloneError(problem)
    destination, url = os.path.join(parent, name), url_for(slug)

    def on_message(text: str) -> None:
        if match := re.search(r"(Receiving objects|Resolving deltas|Updating files):\s+(\d+)%", text):
            report({"Receiving objects": "Downloading", "Resolving deltas": "Unpacking",
                    "Updating files": "Writing files"}[match[1]], int(match[2]))

    report("Asking GitHub", -1)
    try:
        scratch = tempfile.mkdtemp(prefix=".repobridge-", dir=parent)
    except OSError as error:
        raise CloneError(f"{parent} cannot be written: {error.strerror or error}") from None
    try:
        copy = os.path.join(scratch, "copy")
        # Run outside of ``parent``, which may itself lie in a repository with settings of its own.
        outside = tempfile.gettempdir()
        network = network_options(outside, url, account.token, protocol)
        network["env"]["GIT_LFS_SKIP_SMUDGE"] = "1"
        settings = ("--config", "core.longpaths=true") if os.name == "nt" else ()
        try:
            run(outside, "clone", "--progress", "--template=", "--no-recurse-submodules", *settings, "--", url, copy,
                timeout=CLONE_SECONDS, cancelled=cancelled, on_message=on_message, **network)
        except GitError as error:
            raise CloneError(explain(error, account.token)) from None
        run(copy, "remote", "set-url", "origin", github_url(slug))
        if cancelled():
            raise Cancelled("Cancelled")
        if os.path.lexists(destination):
            raise CloneError(f"{destination} appeared in the meantime. Choose another name.")
        try:
            os.rename(copy, destination)
        except OSError as error:
            raise CloneError(f"The copy could not be moved to {destination}: {error.strerror or error}") from None
    finally:
        _remove(scratch)
    return destination
