"""Plain data types shared by every layer. No I/O and no Qt here."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Status(StrEnum):
    LOCAL_ONLY = "Local only"
    CONNECTED = "Connected to GitHub"
    CHANGES_PENDING = "Changes pending"
    UP_TO_DATE = "Up to date"
    SYNC_FAILED = "Synchronization failed"
    OTHER_REMOTE = "Other remote"
    CHECK_FAILED = "Git check failed"
    MISSING = "Folder missing"


@dataclass
class GitInfo:
    is_repo: bool = False
    root: str = ""
    branch: str = ""
    remote_url: str = ""  # Credentials are already removed
    github_slug: str = ""  # "owner/repo", empty when the remote is not GitHub
    has_commits: bool = False
    has_upstream: bool = False
    changed_files: int = 0
    conflicts: int = 0
    ahead: int = 0
    behind: int = 0
    error: str = ""


@dataclass
class Project:
    key: str  # Resolved, case-normalised path: the identity of a project
    path: str
    name: str
    kind: str
    language: str = ""
    framework: str = ""
    markers: list[str] = field(default_factory=list)
    technologies: list[str] = field(default_factory=list)
    last_modified: float | None = None
    size_bytes: int = 0
    file_count: int = 0
    parent_key: str = ""
    git: GitInfo = field(default_factory=GitInfo)
    source: str = "scan"  # "scan" or "manual"
    missing: bool = False
    ignored: bool = False
    favorite: bool = False
    archived: bool = False  # Kept, but out of the way
    sync_error: str = ""  # Why the last synchronization did not succeed
    first_seen: float = 0.0
    last_scanned: float = 0.0

    @property
    def status(self) -> Status:
        git = self.git
        if self.missing:
            return Status.MISSING
        if git.error:
            return Status.CHECK_FAILED
        if not git.is_repo or not git.remote_url:
            return Status.LOCAL_ONLY
        if not git.github_slug:
            return Status.OTHER_REMOTE
        if self.sync_error:
            return Status.SYNC_FAILED
        if git.changed_files or git.ahead or git.behind:
            return Status.CHANGES_PENDING
        # Without an upstream branch there is nothing to compare against.
        return Status.UP_TO_DATE if git.has_upstream else Status.CONNECTED


@dataclass
class Activity:
    timestamp: float
    level: str  # "info", "warning" or "error"
    message: str


@dataclass
class Publication:
    """One attempt to publish a project."""

    project_key: str
    project: str
    repository: str
    private: bool
    succeeded: bool
    branch: str = ""
    commit_sha: str = ""
    files: int = 0
    message: str = ""
    timestamp: float = 0.0


@dataclass
class Draft:
    """An answer of the AI assistant."""

    project_key: str
    project: str
    task: str
    model: str
    text: str
    outcome: str = ""  # What the user did with it
    timestamp: float = 0.0
    id: int = 0


@dataclass
class Collection:
    id: int
    name: str
    keys: set[str] = field(default_factory=set)


@dataclass
class SyncRule:
    """How a project is synchronized, and exactly what the user approved for doing it unattended."""

    project_key: str
    mode: str = "manual"  # "manual", "scheduled" or "automatic"
    interval_minutes: int = 60
    repository: str = ""
    private: bool = True
    branch: str = ""
    last_run: float = 0.0
    failing: bool = False


@dataclass
class SyncRun:
    project_key: str
    project: str
    repository: str
    trigger: str  # "manual", "scheduled" or "automatic"
    outcome: str  # "synced", "current", "conflict", "review", "failed" or "cancelled"
    message: str
    pulled: int = 0
    pushed: int = 0
    timestamp: float = 0.0
