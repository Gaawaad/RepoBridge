"""Sign in to GitHub through Git's own credential system.

Git for Windows ships Git Credential Manager, which signs in with the browser and keeps the result
in Windows Credential Manager. RepoBridge asks Git for that credential when it needs one, holds it
in memory only, and never writes it to its database, its log or a project.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import git_ops
from ..errors import AppError
from .client import GitHubClient, GitHubError

SIGN_IN_SECONDS = 300


@dataclass(frozen=True)
class Account:
    login: str
    token: str = field(repr=False)
    user_id: int = 0
    stored: bool = True  # False: known only until RepoBridge closes

    @property
    def private_email(self) -> str:
        """GitHub's address for commits that keeps the real one private."""
        return f"{self.user_id}+{self.login}@users.noreply.github.com"


def _helpers() -> list[str]:
    try:
        return git_ops.run(tempfile.gettempdir(), "config", "--get-all", "credential.helper").split("\n")
    except git_ops.GitError:
        return []


def _helper_config() -> tuple[str, ...]:
    """Git's setup can leave Git Credential Manager installed but switched off. Use it here anyway."""
    if any(helper.strip() for helper in _helpers()):
        return ()
    try:
        git_ops.run(tempfile.gettempdir(), "credential-manager", "--version")
    except git_ops.GitError:
        return ()
    return ("credential.helper=manager",)


def _credential(action: str, values: dict[str, str], interactive: bool = False,
                cancelled: Callable[[], bool] = lambda: False) -> dict[str, str]:
    lines = {"protocol": "https", "host": "github.com", **values}
    text = "".join(f"{key}={value}\n" for key, value in lines.items()) + "\n"
    output = git_ops.run(
        tempfile.gettempdir(), "credential", action, stdin=text.encode(), cancelled=cancelled,
        config=_helper_config(), timeout=SIGN_IN_SECONDS if interactive else 30,
        env={"GCM_INTERACTIVE": "auto" if interactive else "never", "GIT_TERMINAL_PROMPT": "0",
             "GIT_ASKPASS": "", "SSH_ASKPASS": ""})
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def _verify(token: str, stored: bool, client: Callable[[str], GitHubClient]) -> Account:
    user = client(token).user()
    return Account(user["login"], token, int(user.get("id") or 0), stored)


def connect(interactive: bool, login: str = "", cancelled: Callable[[], bool] = lambda: False,
            client: Callable[[str], GitHubClient] = GitHubClient) -> Account:
    """Use the credential Git already has, or let the user sign in when ``interactive``."""
    if not git_ops.git_executable():
        raise AppError("Git was not found on this computer. Install Git for Windows from "
                       "https://git-scm.com/download/win, then try again. You can leave RepoBridge open.")
    try:
        found = _credential("fill", {"username": login} if login else {}, interactive, cancelled)
    except git_ops.GitError as error:
        if not interactive:
            raise GitHubError("Connect to GitHub again.") from None
        raise AppError("Git could not open a GitHub sign-in. It needs Git Credential Manager, which comes with "
                       f"Git for Windows. You can also connect with a token. Git said: {error}") from None
    token = found.get("password", "")
    if not token:
        raise AppError("The GitHub sign-in was not completed.")
    try:
        return _verify(token, True, client)
    except GitHubError as error:
        if error.status == 401 and interactive:
            # An expired credential would be offered again forever, so let Git drop it.
            _credential("reject", {"username": found.get("username", ""), "password": token})
            raise GitHubError("The saved GitHub sign-in had expired and was removed. Connect once more.",
                              401) from None
        raise


def use_token(token: str, client: Callable[[str], GitHubClient] = GitHubClient) -> Account:
    """Connect with a personal access token and hand it to Git's credential store."""
    token = token.strip()
    if not token or not token.isascii() or any(c.isspace() for c in token):
        raise AppError("This does not look like a GitHub token.")
    try:
        account = _verify(token, False, client)
    except GitHubError as error:
        if error.status == 401:
            raise GitHubError("GitHub did not accept this token.", 401) from None
        raise
    return Account(account.login, token, account.user_id, _store(account.login, token))


def _store(login: str, token: str) -> bool:
    try:
        if any(helper.split()[:1] == ["store"] for helper in _helpers()):
            return False  # That helper writes plain text files
        _credential("approve", {"username": login, "password": token})
        return _credential("fill", {"username": login}).get("password") == token
    except git_ops.GitError:
        return False


def disconnect(account: Account | None, sign_out_git: bool) -> None:
    """Forget the account here; optionally remove the credential from Git's store too."""
    if account and account.stored and sign_out_git:
        _credential("reject", {"username": account.login, "password": account.token})
