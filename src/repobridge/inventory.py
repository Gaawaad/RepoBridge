"""The use cases of version 1.0: scan, register, refresh, hide."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from . import git_ops, publishing
from .database import Database
from .discovery import ScanProgress, inspect_folder, path_key, scan
from .discovery.scanner import is_inside
from .errors import AppError
from .github import Account, GitHubClient
from .models import GitInfo, Project, Publication
from .settings import Settings

GIT_WORKERS = 4


class InventoryError(AppError):
    """An action could not be completed. The message is suitable for display."""


@dataclass
class ScanSummary:
    found: int = 0
    added: int = 0
    removed: int = 0
    missing: int = 0
    folders: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False

    def describe(self) -> str:
        text = "Scan cancelled" if self.cancelled else "Scan finished"
        text += f": {self.found} project{'s' * (self.found != 1)} found, {self.added} new"
        if self.missing:
            text += f", {self.missing} missing"
        if self.removed:
            text += f", {self.removed} no longer detected"
        if self.errors:
            count = len(self.errors)
            text += f". {count} item{'s' * (count != 1)} could not be read"
        return text


class Inventory:
    def __init__(self, database: Database):
        self.db = database
        self.settings = Settings(database)

    def scan(self, folders: list[str],
             progress: Callable[[ScanProgress], None] = lambda _: None,
             git_progress: Callable[[int, int], None] = lambda _done, _total: None,
             cancelled: Callable[[], bool] = lambda: False) -> ScanSummary:
        options = self.settings.scan_options()
        result = scan(folders, options, progress, cancelled)
        projects = {project.key: project for project in result.projects}

        # A hand-registered folder may have no marker, so a scan alone would not refresh it.
        for known in self.db.projects() + self.db.projects(ignored=True):
            if known.source == "manual" and known.key not in projects and not cancelled() \
                    and any(is_inside(known.key, root) for root in result.scanned_roots) \
                    and os.path.isdir(known.path):
                refreshed = inspect_folder(known.path, options, cancelled)
                if refreshed:
                    projects[refreshed.key] = refreshed

        unchecked = self._add_git(list(projects.values()), git_progress, cancelled)
        summary = ScanSummary(found=len(projects), folders=result.folders, errors=result.errors,
                              cancelled=result.cancelled or cancelled())
        entries: list[tuple[str, str]] = []
        with self.db.transaction():
            for project in projects.values():
                if project.key in unchecked:
                    # Cancelled before Git was asked: keep what was known, claim nothing new.
                    known = self.db.project(project.key)
                    root = git_ops.find_root(project.path)
                    if known:
                        project.git = known.git
                    elif root:
                        project.git = GitInfo(is_repo=True, root=root,
                                              error="Not checked yet because the scan was cancelled")
                if self.db.upsert(project):
                    summary.added += 1
                    entries.append(("info", f"Discovered {project.name} ({project.path})"))
            if not summary.cancelled:
                self._reconcile(set(projects), result.scanned_roots, result.errors, summary, entries)
            for path, reason in result.errors[:20]:
                entries.append(("warning", f"Could not read {path}: {reason}"))
            entries.append(("warning" if summary.cancelled else "info", summary.describe()))
            self.db.log_many(entries)
        return summary

    @staticmethod
    def _add_git(projects: list[Project], progress: Callable[[int, int], None],
                 cancelled: Callable[[], bool]) -> set[str]:
        """Fill in Git facts; return the keys that were not checked due to cancellation."""
        pending = {project.key for project in projects}
        if not projects or cancelled():
            return pending
        with ThreadPoolExecutor(GIT_WORKERS) as pool:
            jobs = {pool.submit(git_ops.inspect, project.path): project for project in projects}
            for job in as_completed(jobs):
                jobs[job].git = job.result()
                pending.discard(jobs[job].key)
                progress(len(projects) - len(pending), len(projects))
                if cancelled():
                    pool.shutdown(wait=True, cancel_futures=True)
                    break
        return pending

    def _reconcile(self, found: set[str], roots: list[str], errors: list[tuple[str, str]],
                   summary: ScanSummary, entries: list[tuple[str, str]]) -> None:
        """Deal with known projects that a complete scan did not come across."""
        unreadable = [path_key(path) for path, _ in errors]
        for known in self.db.projects() + self.db.projects(ignored=True):
            if known.key in found or not any(is_inside(known.key, root) for root in roots):
                continue
            if any(is_inside(known.key, path) for path in unreadable):
                continue
            if not os.path.isdir(known.path):
                if not known.missing:
                    summary.missing += 1
                    self.db.set_missing(known.key)
                    entries.append(("warning", f"Folder missing: {known.name} ({known.path})"))
            elif known.source == "scan" and not known.ignored:
                summary.removed += 1
                self.db.delete(known.key)
                entries.append(("info", f"No longer detected: {known.name} ({known.path})"))

    def register(self, path: str, cancelled: Callable[[], bool] = lambda: False) -> Project:
        """Add one folder by hand, whether or not it has a known marker."""
        project = self._inspect(path, cancelled)
        project.source = "manual"
        with self.db.transaction():
            self.db.upsert(project)
            self.db.set_ignored(project.key, False)
            self.db.log(f"Registered {project.name} ({project.path})")
        return self.db.project(project.key)

    def refresh(self, key: str, cancelled: Callable[[], bool] = lambda: False) -> Project:
        known = self.db.project(key)
        if known is None:
            raise InventoryError("This project is no longer in the inventory.")
        if not os.path.isdir(known.path):
            self.db.set_missing(key)
            return self.db.project(key)
        project = self._inspect(known.path, cancelled)
        if project.key != key:
            raise InventoryError("This path now points to a different folder. Run a scan.")
        self.db.upsert(project)
        return self.db.project(key)

    def _inspect(self, path: str, cancelled: Callable[[], bool]) -> Project:
        if not os.path.isdir(path):
            raise InventoryError(f"This folder does not exist: {path}")
        project = inspect_folder(path, self.settings.scan_options(), cancelled)
        if project is None:
            raise InventoryError(f"This folder could not be read: {path}")
        project.git = git_ops.inspect(project.path)
        known = self.db.project(project.key)
        if known:
            project.parent_key = known.parent_key  # Not visible from inside the folder
        return project

    def publish(self, prepared: publishing.Preparation, approval: publishing.Approval, account: Account,
                report: publishing.Report = lambda _m, _p: None,
                cancelled: Callable[[], bool] = lambda: False, **options) -> publishing.PublishResult:
        """Publish an approved project and record the outcome, good or bad."""
        project, destination = prepared.project, approval.destination
        entry = Publication(project.key, project.name, destination.slug, destination.private, False,
                            prepared.branch)
        client = options.pop("client", None) or GitHubClient(account.token)
        try:
            result = publishing.publish(prepared, approval, account, client, report, cancelled, **options)
        except AppError as error:
            entry.message = str(error)
            raise
        else:
            entry.succeeded, entry.commit_sha, entry.files = True, result.commit_sha, result.files
            entry.repository, entry.private = result.repository.slug, result.repository.private
            return result
        finally:
            if not entry.succeeded and not entry.message:
                entry.message = "Stopped by an unexpected problem"
            self._record(entry)

    def _record(self, entry: Publication) -> None:
        git = git_ops.inspect(self.db.project(entry.project_key).path)
        with self.db.transaction():
            self.db.add_publication(entry)
            self.db.set_git(entry.project_key, git)
            visibility = "private" if entry.private else "public"
            if entry.succeeded:
                self.db.log(f"Published {entry.project} to {entry.repository} ({visibility})")
            else:
                summary = entry.message.splitlines()[0]
                self.db.log(f"Publishing {entry.project} to {entry.repository} failed: {summary}", "error")

    def hide(self, key: str) -> None:
        """Take a project out of the list without touching its files."""
        project = self.db.project(key)
        if project:
            self.db.set_ignored(key, True)
            self.db.log(f"Hid {project.name} from the inventory")

    def unhide(self, key: str) -> None:
        project = self.db.project(key)
        if project:
            self.db.set_ignored(key, False)
            self.db.log(f"Restored {project.name} to the inventory")
