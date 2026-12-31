"""The use cases: scan, register, refresh, hide, publish, synchronize."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from . import cloning, duplicates, exporting, git_ops, publishing, scheduling, storage, syncing
from .ai import apply, keys, providers, tasks
from .database import Database
from .discovery import ScanProgress, inspect_folder, path_key, scan
from .discovery.scanner import is_inside
from .errors import AppError, Cancelled
from .github import Account, GitHubClient
from .github.client import Repository
from .models import Draft, GitInfo, Project, Publication, SyncRule, SyncRun
from .settings import Settings

GIT_WORKERS = 4

# A synchronization in the background must not meet one the user starts.
ONE_AT_A_TIME = threading.Lock()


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
        self.db.set_sync_error(key, "")  # The user looked into it; a new attempt will tell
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
            with ONE_AT_A_TIME:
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
            if entry.succeeded:
                self.db.set_sync_error(entry.project_key, "")
            visibility = "private" if entry.private else "public"
            if entry.succeeded:
                self.db.log(f"Published {entry.project} to {entry.repository} ({visibility})")
            else:
                summary = entry.message.splitlines()[0]
                self.db.log(f"Publishing {entry.project} to {entry.repository} failed: {summary}", "error")

    # --- Synchronization ------------------------------------------------------------------

    def check_for_changes(self, keys: list[str], account: Account, report: publishing.Report,
                          cancelled: Callable[[], bool], client: GitHubClient | None = None,
                          **options) -> list[str]:
        """Ask GitHub about several projects. Returns what went wrong, one line per project."""
        client, problems = client or GitHubClient(account.token), []
        for index, key in enumerate(keys):
            project = self.db.project(key)
            if cancelled():
                break
            if project is None or project.missing:
                continue
            report(f"Checking {project.name}", index * 100 // len(keys))
            try:
                syncing.check_remote(project, account, client, cancelled=cancelled, **options)
            except Cancelled:
                break
            except AppError as error:
                problems.append(f"{project.name}: {error}")
            self.db.set_git(key, git_ops.inspect(project.path))
        return problems

    def synchronize(self, plan: syncing.SyncPlan, selected: set[str], message: str, account: Account,
                    report: publishing.Report = lambda _m, _p: None,
                    cancelled: Callable[[], bool] = lambda: False, client: GitHubClient | None = None,
                    **options) -> syncing.SyncResult:
        """Carry out a plan the user reviewed, and record the outcome."""
        client = client or GitHubClient(account.token)
        return self._recorded(plan.prepared.project, plan.repository.slug, "manual", lambda: syncing.synchronize(
            plan, selected, message, account, client, report, cancelled, **options))

    def synchronize_unattended(self, key: str, account: Account, report: publishing.Report,
                               cancelled: Callable[[], bool], client: GitHubClient | None = None,
                               **options) -> syncing.SyncResult | None:
        """One scheduled or automatic run. Problems are recorded, not raised."""
        project, rule = self.db.project(key), self.db.sync_rules().get(key)
        if project is None or rule is None or rule.mode == "manual" or project.missing:
            return None
        client = client or GitHubClient(account.token)
        approved = Repository(rule.repository, rule.private, True)
        try:
            return self._recorded(project, rule.repository, rule.mode, lambda: syncing.synchronize_unattended(
                project, approved, rule.branch, account, client, report, cancelled, **options))
        except AppError:
            return None

    def prepare_sync(self, project: Project, account: Account, report: publishing.Report = lambda _m, _p: None,
                     cancelled: Callable[[], bool] = lambda: False, client: GitHubClient | None = None,
                     **options) -> syncing.SyncPlan:
        with ONE_AT_A_TIME:
            return syncing.prepare_sync(project, account, client or GitHubClient(account.token), report,
                                        cancelled, **options)

    def _recorded(self, project: Project, slug: str, trigger: str,
                  action: Callable[[], syncing.SyncResult]) -> syncing.SyncResult:
        run = SyncRun(project.key, project.name, slug, trigger, "failed", "Stopped by an unexpected problem")
        try:
            with ONE_AT_A_TIME:
                result = action()
        except AppError as error:
            run.message = str(error)
            run.outcome = {syncing.ConflictsFound: "conflict", syncing.NeedsReview: "review",
                           Cancelled: "cancelled"}.get(type(error), "failed")
            raise
        else:
            run.pulled, run.pushed, run.message = result.pulled, result.pushed, result.describe()
            run.outcome = "synced" if result.pulled or result.pushed else "current"
            return result
        finally:
            self._record_sync(run)

    def _record_sync(self, run: SyncRun) -> None:
        git = git_ops.inspect(self.db.project(run.project_key).path)
        failing = run.outcome in ("failed", "conflict", "review")
        unattended = run.trigger != "manual"
        previous = next(iter(self.db.sync_runs(run.project_key, 1)), None)
        repeated = previous and (previous.outcome, previous.message) == (run.outcome, run.message)
        with self.db.transaction():
            self.db.set_git(run.project_key, git)
            self.db.mark_sync_run(run.project_key, time.time(), failing)
            if run.outcome != "cancelled":
                self.db.set_sync_error(run.project_key, run.message if failing else "")
            # Unattended runs that change nothing, or repeat a known problem, would flood the history.
            if unattended and (run.outcome in ("current", "cancelled") or (failing and repeated)):
                return
            self.db.add_sync_run(run)
            if failing:
                summary = run.message.splitlines()[0]
                self.db.log(f"Synchronizing {run.project} did not finish: {summary}", "error")
            elif run.outcome == "synced":
                self.db.log(f"Synchronized {run.project} with {run.repository}: {run.message}")

    def set_sync_mode(self, project: Project, mode: str, interval_minutes: int, private: bool) -> None:
        """Store the user's choice together with the destination it applies to."""
        self.db.save_sync_rule(SyncRule(project.key, mode, interval_minutes, project.git.github_slug, private,
                                        project.git.branch))
        what = {"manual": "manual", "scheduled": scheduling.interval_text(interval_minutes).lower(),
                "automatic": "automatic"}[mode]
        self.db.log(f"Synchronization of {project.name} with {project.git.github_slug} set to: {what}")

    def due_projects(self, now: float) -> list[str]:
        """Projects whose unattended synchronization should run now. Looks at local files only."""
        due = []
        for key, rule in self.db.sync_rules().items():
            project = self.db.project(key)
            if rule.mode == "manual" or project is None or project.ignored or project.archived \
                    or not os.path.isdir(project.path):
                continue
            changed_at = None
            if rule.mode == "automatic":
                try:
                    changed_at = scheduling.newest_change(project.path, git_ops.pending_paths(project.path))
                except AppError:
                    pass
                git = git_ops.inspect(project.path)
                if git != project.git:
                    self.db.set_git(key, git)
                if changed_at is None and git.ahead:
                    changed_at = 0.0 if not rule.failing else None
            if scheduling.is_due(rule, now, changed_at):
                due.append(key)
        return due

    # --- Organizing -----------------------------------------------------------------------

    def set_archived(self, project: Project, archived: bool) -> None:
        """An archived project leaves the normal list and is not synchronized by itself. Files stay."""
        self.db.set_archived(project.key, archived)
        self.db.log(f"{'Archived' if archived else 'Took out of the archive:'} {project.name}")

    def find_duplicates(self, report: publishing.Report = lambda _m, _p: None,
                        cancelled: Callable[[], bool] = lambda: False) -> list[duplicates.DuplicateGroup]:
        return duplicates.find(self.db.projects(), self.settings.excludes, report, cancelled)

    def measure_storage(self, report: publishing.Report = lambda _m, _p: None,
                        cancelled: Callable[[], bool] = lambda: False) -> int:
        """Measure every project. What was measured before a cancellation is kept."""
        present = [p for p in self.db.projects() if os.path.isdir(p.path)]
        for index, project in enumerate(present):
            report(f"Measuring {project.name}", index * 100 // len(present))
            self.db.save_usage(project.key, storage.measure(project.path, self.settings.excludes, cancelled))
        return len(present)

    def clone(self, slug: str, parent: str, name: str, account: Account,
              report: publishing.Report = lambda _m, _p: None, cancelled: Callable[[], bool] = lambda: False,
              collection_id: int | None = None, client: GitHubClient | None = None, **options) -> Project:
        """Copy a repository to this computer and add it to the list."""
        report("Asking GitHub", -1)
        repository = (client or GitHubClient(account.token)).repository(slug)
        path = cloning.clone(repository.slug, parent, name, account, report, cancelled, **options)
        self.settings.clone_folder = parent
        project = self.register(path)  # From here on nothing may be cancelled: the copy exists
        if collection_id is not None:
            self.db.set_in_collection(collection_id, project.key, True)
        self.db.log(f"Cloned {repository.slug} to {path}")
        return project

    def export(self, projects: list[Project], path: str) -> None:
        names: dict[str, list[str]] = {}
        for collection in self.db.collections():
            for key in collection.keys:
                names.setdefault(key, []).append(collection.name)
        exporting.export(projects, names, path)
        self.db.log(f"Exported {len(projects)} project{'s' * (len(projects) != 1)} to {path}")

    # --- Assistant ------------------------------------------------------------------------

    def ai_connection(self) -> providers.Connection | None:
        """The provider the user chose, or None while the assistant is off."""
        provider = providers.PROVIDERS.get(self.settings.ai_provider)
        if provider is None:
            return None
        return providers.Connection(provider, self.settings.ai_models.get(provider.id, ""),
                                    "" if provider.local else keys.load(provider.id),
                                    self.settings.ollama_address if provider.local else "")

    def build_request(self, project: Project, task: tasks.Task, sources: bool = False,
                      selected: set[str] | None = None) -> tasks.Request:
        """Collect what would be sent. Nothing leaves the computer here."""
        return tasks.build(task, project, frozenset(self.settings.excludes), sources, selected)

    def ask_ai(self, project: Project, request: tasks.Request, connection: providers.Connection,
               cancelled: Callable[[], bool] = lambda: False) -> Draft:
        """Send a request the user has seen, and keep the answer as a draft."""
        text = request.task.clean(providers.ask(connection, request.system, request.user, cancelled))
        if not text.strip():
            raise providers.AIError("The answer had nothing usable in it. Try again, or choose another model.")
        draft = Draft(project.key, project.name, request.task.id, connection.description, text)
        draft.id = self.db.add_draft(draft)
        return draft

    def save_suggestion(self, project: Project, draft: Draft, name: str, text: str, before: bytes | None) -> str:
        """Write an approved text into the project. Returns what was done, for display."""
        backups = Path(self.db.path).parent / "backups"
        with ONE_AT_A_TIME:
            kept = apply.write(project, name, text, before, backups)
        outcome = f"Saved as {name}"
        self.db.update_draft(draft.id, draft.text, outcome)
        self.db.log(f"{outcome} in {project.name}, from an AI suggestion"
                    + (f". The previous version is in {kept}" if kept else ""))
        self.db.set_git(project.key, git_ops.inspect(project.path))
        return outcome + (f". The previous version was kept in {kept}" if kept else "")

    def save_topics(self, project: Project, draft: Draft, topics: list[str], client: GitHubClient) -> str:
        """Add topics to the repository. The ones it has stay."""
        slug = project.git.github_slug
        present = client.topics(slug)
        wanted = list(dict.fromkeys([*present, *topics]))
        if len(wanted) > tasks.MAX_TOPICS:
            raise InventoryError(f"GitHub allows {tasks.MAX_TOPICS} topics, and {slug} has {len(present)} already. "
                                 "Remove some lines.")
        client.set_topics(slug, wanted)
        outcome = f"Added to {slug}"
        self.db.update_draft(draft.id, "\n".join(topics), outcome)
        self.db.log(f"Added topics to {slug}: {', '.join(topics)}")
        return outcome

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
