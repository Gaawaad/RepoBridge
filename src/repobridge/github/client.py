"""The few GitHub REST calls RepoBridge needs, on the standard library."""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .. import __version__
from ..errors import AppError

API = "https://api.github.com"
API_VERSION = "2026-03-10"
TIMEOUT_SECONDS = 30
MAX_PAGES = 10


class GitHubError(AppError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Repository:
    slug: str
    private: bool
    can_push: bool
    archived: bool = False
    default_branch: str = "main"
    description: str = ""
    pushed_at: str = ""  # ISO 8601, UTC
    size_kb: int = 0
    fork: bool = False

    @property
    def visibility(self) -> str:
        return "Private" if self.private else "Public"


def valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name)) and name not in (".", "..") \
        and not name.lower().endswith((".git", ".wiki"))


def suggest_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:100]
    return cleaned if valid_name(cleaned) else "my-project"


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Never carry the token to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl)[:2] != urllib.parse.urlsplit(req.full_url)[:2]:
            raise GitHubError("GitHub answered with an unexpected redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHubClient:
    def __init__(self, token: str, base: str = API):
        self._token = token
        self._base = base
        self._opener = urllib.request.build_opener(
            _SameHostRedirects, urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    # --- Calls ----------------------------------------------------------------------------

    def user(self) -> dict:
        return self._call("GET", "/user")

    def owners(self) -> list[str]:
        """The signed-in user, then organizations. Tokens may not be allowed to list those."""
        login = self.user()["login"]
        try:
            return [login] + [org["login"] for org in self._pages("/user/orgs")]
        except GitHubError:
            return [login]

    def repositories(self) -> list[Repository]:
        """Repositories the user can push to, most recently pushed first."""
        return [repo for repo in self.all_repositories() if repo.can_push and not repo.archived]

    def all_repositories(self) -> list[Repository]:
        """Everything the user can see as owner, collaborator or member, most recently pushed first."""
        return [self._repository(item) for item in self._pages("/user/repos?sort=pushed")]

    def repository(self, slug: str) -> Repository:
        return self._repository(self._call("GET", f"/repos/{self._quote(slug)}"))

    def create_repository(self, owner: str, name: str, private: bool, description: str,
                          login: str) -> Repository:
        path = "/user/repos" if owner.lower() == login.lower() else f"/orgs/{self._quote(owner)}/repos"
        body = {"name": name, "private": private, "description": " ".join(description.split())[:350],
                "auto_init": False}
        try:
            return self._repository(self._call("POST", path, body))
        except GitHubError as error:
            if error.status == 422 and "already exists" in str(error):
                raise GitHubError(f"{owner} already has a repository named {name}. Choose another name, "
                                  "or link the existing repository.", 422) from None
            if error.status in (403, 404):
                raise GitHubError(f"You are not allowed to create repositories for {owner} with this sign-in. "
                                  f"GitHub said: {error}", error.status) from None
            raise

    def branch_sha(self, slug: str, branch: str) -> str:
        """Commit at the tip of a branch; empty when the branch or any content is missing."""
        try:
            ref = self._call("GET", f"/repos/{self._quote(slug)}/git/ref/heads/{self._quote(branch)}")
        except GitHubError as error:
            if error.status in (404, 409):  # 409: the repository is empty
                return ""
            raise
        return ref["object"]["sha"]

    def topics(self, slug: str) -> list[str]:
        return list(self._call("GET", f"/repos/{self._quote(slug)}/topics").get("names") or [])

    def set_topics(self, slug: str, names: list[str]) -> None:
        self._call("PUT", f"/repos/{self._quote(slug)}/topics", {"names": names})

    # --- Transport ------------------------------------------------------------------------

    @staticmethod
    def _quote(value: str) -> str:
        return urllib.parse.quote(value, safe="/")

    @staticmethod
    def _repository(item: dict) -> Repository:
        return Repository(item["full_name"], bool(item["private"]),
                          bool((item.get("permissions") or {}).get("push")), bool(item.get("archived")),
                          item.get("default_branch") or "main", item.get("description") or "",
                          item.get("pushed_at") or "", int(item.get("size") or 0), bool(item.get("fork")))

    def _pages(self, path: str) -> list[dict]:
        items: list[dict] = []
        separator = "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            batch = self._call("GET", f"{path}{separator}per_page=100&page={page}")
            items += batch
            if len(batch) < 100:
                break
        return items

    def _call(self, method: str, path: str, body: dict | None = None) -> Any:
        request = urllib.request.Request(
            self._base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self._token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": API_VERSION, "User-Agent": f"RepoBridge/{__version__}",
                     "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            raise self._explain(error) from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, ssl.SSLError):
                raise GitHubError(f"A secure connection to GitHub failed: {error.reason}") from None
            raise GitHubError("GitHub could not be reached. Check your internet connection.") from None
        except (OSError, ValueError) as error:
            raise GitHubError(f"GitHub did not answer properly: {error}") from None

    @staticmethod
    def _explain(error: urllib.error.HTTPError) -> GitHubError:
        try:
            data = json.loads(error.read(100_000))
            parts = [data.get("message", "")]
            parts += [e.get("message", "") for e in data.get("errors", []) if isinstance(e, dict)]
            detail = ". ".join(p.strip(". ") for p in parts if p)
        except (ValueError, AttributeError, OSError):
            detail = ""
        detail = detail or f"error {error.code}"
        if error.code == 401:
            return GitHubError("GitHub no longer accepts this sign-in. Connect again.", 401)
        if error.headers.get("X-GitHub-SSO"):
            return GitHubError("This organization requires single sign-on for your token. Authorize it in "
                               "your GitHub settings, then try again.", error.code)
        if error.code == 429 or error.headers.get("X-RateLimit-Remaining") == "0":
            return GitHubError("GitHub's request limit is reached. Try again later.", error.code)
        if error.code == 404:
            return GitHubError("GitHub cannot find this, or your sign-in has no access to it.", 404)
        if error.code >= 500:
            return GitHubError(f"GitHub has a problem right now ({error.code}). Try again later.", error.code)
        return GitHubError(detail, error.code)
