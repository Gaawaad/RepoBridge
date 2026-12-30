"""Synchronize a published project with GitHub.

The order is: commit the approved files, fetch, merge, check, upload. The merge is computed without
touching the project folder. Only a finished result is brought in, as a fast-forward, which Git
refuses if it would overwrite uncommitted work. So a conflict, a cancellation or a crash never
leaves the folder half merged. Nothing is ever forced on either side.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

from . import git_ops, safety, templates
from .errors import AppError
from .git_ops import GitError, github_slug, run, run_bytes
from .github.auth import Account
from .github.client import GitHubClient, Repository
from .models import Project
from .publishing import (
    Approval,
    Cancelling,
    Destination,
    Preparation,
    Publisher,
    PublishError,
    Report,
    explain_push,
    explained,
    github_url,
    inspect_repository,
    network_options,
    outgoing_findings,
    prepare,
)
from .safety import Level

FETCH_SECONDS = 3600
MAX_EDITABLE = 512 * 1024
SIMPLE_CONFLICTS = ("contents", "binary", "add/add", "modify/delete")


@dataclass
class Commit:
    sha: str
    author: str
    timestamp: float
    subject: str
    on_github: bool = True


@dataclass
class Conflict:
    path: str
    mine: tuple[str, str] | None  # Mode and object; None: deleted on that side
    theirs: tuple[str, str] | None
    text: str | None = None  # Both versions with markers; None: not editable as text

    @property
    def explanation(self) -> str:
        if self.mine is None:
            return "You deleted this file, but it was changed on GitHub."
        if self.theirs is None:
            return "You changed this file, but it was deleted on GitHub."
        if self.text is None:
            return "Both sides changed this file, and it cannot be merged as text."
        return "Both sides changed the same lines of this file."


@dataclass(frozen=True)
class Resolution:
    choice: str  # "mine", "theirs" or "text"
    text: str = ""


class ConflictsFound(AppError):
    def __init__(self, conflicts: list[Conflict], head: str, remote_sha: str):
        names = ", ".join(c.path for c in conflicts[:3]) + (" and more" if len(conflicts) > 3 else "")
        super().__init__(f"The same parts were changed here and on GitHub: {names}. Nothing was overwritten. "
                         "Choose Synchronize to decide which version to keep.")
        self.conflicts, self.head, self.remote_sha = conflicts, head, remote_sha


class NeedsReview(AppError):
    """Unattended synchronization met something a person has to decide."""


@dataclass
class SyncPlan:
    prepared: Preparation
    repository: Repository | None = None
    remote_sha: str = ""  # Empty: the branch is not on GitHub yet
    ahead: int = 0
    behind: int = 0
    incoming: list[tuple[str, str]] = field(default_factory=list)  # Change and path
    incoming_commits: list[Commit] = field(default_factory=list)

    @property
    def nothing_to_do(self) -> bool:
        return not (self.prepared.files or self.ahead or self.behind) and bool(self.remote_sha)

    @property
    def changed_on_both_sides(self) -> list[str]:
        return sorted({f.path for f in self.prepared.files} & {path for _, path in self.incoming})


@dataclass
class SyncResult:
    repository: Repository
    committed: int = 0
    pulled: int = 0
    pushed: int = 0

    def describe(self) -> str:
        parts = [f"{count} commit{'s' * (count != 1)} {what}" for count, what in (
            (self.pulled, "received"), (self.pushed, "uploaded")) if count]
        return ", ".join(parts).capitalize() if parts else "Already up to date"


# --- Reading ------------------------------------------------------------------------------

def history(path: str, limit: int = 300) -> list[Commit]:
    """Commits of the checked-out branch, newest first, marked if they are not on GitHub yet."""
    if not git_ops.inspect(path).has_commits:
        return []
    local: set[str] = set()
    try:
        local = set(run(path, "rev-list", "@{upstream}..HEAD").split())
        known = True
    except GitError:
        known = False  # Never published
    commits = _commits(path, "HEAD", limit)
    for commit in commits:
        commit.on_github = known and commit.sha not in local
    return commits


def _commits(root: str, revisions: str, limit: int) -> list[Commit]:
    output = run(root, "log", "-z", f"--max-count={limit}", "--format=%H%x1f%an%x1f%at%x1f%s",
                 revisions, timeout=120)
    found = []
    for record in output.split("\0"):
        if record:
            sha, author, timestamp, subject = record.split("\x1f", 3)
            found.append(Commit(sha, author, float(timestamp), subject))
    return found


def _remote_name(root: str, slug: str) -> str:
    for key, value in git_ops.local_config(root):
        if key.startswith("remote.") and key.endswith(".url") and github_slug(value).lower() == slug.lower():
            return key[len("remote."):-len(".url")]
    raise PublishError("This project is not connected to GitHub yet. Publish it first.")


def fetch(root: str, branch: str, slug: str, account: Account, client: GitHubClient,
          cancelled: Cancelling = lambda: False, url_for: Callable[[str], str] = github_url,
          protocol: str = "https") -> tuple[str, str]:
    """Update what is known about the branch on GitHub. Returns its remote-tracking name and commit."""
    tracking = f"refs/remotes/{_remote_name(root, slug)}/{branch}"
    if not client.branch_sha(slug, branch):
        return tracking, ""
    url = url_for(slug)
    try:
        run(root, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
            "--no-auto-maintenance", url, f"+refs/heads/{branch}:{tracking}", timeout=FETCH_SECONDS,
            cancelled=cancelled, **network_options(root, url, account.token, protocol))
    except GitError as error:
        raise PublishError(explain_push(error, account.token).replace("The upload failed", "Receiving changes "
                                                                      "from GitHub failed")) from None
    return tracking, run(root, "rev-parse", tracking).strip()


def check_remote(project: Project, account: Account, client: GitHubClient, **options) -> None:
    """Fetch only, so that the status of a project is current."""
    seen = Preparation(project)
    root = git_ops.find_root(project.path)
    if not root:
        return
    inspect_repository(seen, root)
    if seen.problems:
        raise PublishError(seen.problems[0])
    if seen.linked_slug and seen.head:
        fetch(root, seen.branch, seen.linked_slug, account, client, **options)


def prepare_sync(project: Project, account: Account, client: GitHubClient,
                 report: Report = lambda _m, _p: None, cancelled: Cancelling = lambda: False,
                 **options) -> SyncPlan:
    """Fetch, then describe what would travel in each direction. The project folder is only read."""
    first = Preparation(project)
    report("Reading the project", -1)
    root = git_ops.find_root(project.path)
    if not root:
        raise PublishError("This project has no Git repository yet. Publish it first.")
    inspect_repository(first, root)
    if not first.problems and not first.linked_slug:
        first.problems.append("This project is not connected to GitHub yet. Publish it first.")
    if not first.problems and not first.head:
        first.problems.append("This project has no commits yet. Publish it first.")
    upstream = dict(git_ops.local_config(root)).get(f"branch.{first.branch}.merge", "")
    if upstream and upstream != f"refs/heads/{first.branch}":
        first.problems.append(f"The branch {first.branch} follows a branch with another name on GitHub, which "
                              "RepoBridge does not support.")
    if first.problems:
        return SyncPlan(first)
    report("Asking GitHub for changes", -1)
    repository = client.repository(first.linked_slug)
    tracking, remote_sha = fetch(root, first.branch, first.linked_slug, account, client, cancelled, **options)
    if remote_sha:
        _refuse_lfs(root, remote_sha)
    rules = None if os.path.isfile(os.path.join(root, ".gitignore")) else templates.gitignore(project)
    plan = SyncPlan(prepare(project, rules, report, cancelled, published=remote_sha), repository, remote_sha)
    if repository.archived or not repository.can_push:
        plan.prepared.problems.append(f"You cannot upload to {repository.slug}: it is archived, or you lack "
                                      "permission.")
    if remote_sha:
        plan.ahead, plan.behind = _distance(root, "HEAD", remote_sha)
        plan.incoming_commits = _commits(root, f"HEAD..{remote_sha}", 200)
        if plan.behind:
            plan.incoming = _incoming(root, remote_sha)
    else:
        plan.ahead = plan.prepared.commits
    return plan


def _distance(root: str, mine: str, theirs: str) -> tuple[int, int]:
    ahead, behind = run(root, "rev-list", "--left-right", "--count", f"{mine}...{theirs}", timeout=120).split()
    return int(ahead), int(behind)


def _incoming(root: str, remote_sha: str) -> list[tuple[str, str]]:
    try:
        base = run(root, "merge-base", "HEAD", remote_sha).strip()
    except GitError:
        raise PublishError("The project and its GitHub repository have no common history, so they cannot be "
                           "synchronized.") from None
    fields = run(root, "diff-tree", "-r", "-z", "--no-renames", "--name-status", base, remote_sha).split("\0")
    names = {"A": "New", "D": "Deleted"}
    return [(names.get(change, "Modified"), path) for change, path in zip(fields[::2], fields[1::2], strict=False)]


def _refuse_lfs(root: str, commit: str) -> None:
    try:
        content = run_bytes(root, "cat-file", "blob", f"{commit}:.gitattributes")
    except GitError:
        return
    if b"filter=lfs" in content:
        raise PublishError("The repository uses Git LFS, which RepoBridge does not support yet.")


# --- Acting -------------------------------------------------------------------------------

class Synchronizer(Publisher):
    def __init__(self, plan: SyncPlan, approval: Approval, resolutions: dict[str, Resolution] | None,
                 decided_on: tuple[str, str] | None, *arguments):
        super().__init__(plan.prepared, approval, *arguments)
        self.plan, self.resolutions, self.decided_on = plan, resolutions or {}, decided_on

    def run(self) -> SyncResult:
        self.step("Checking that nothing changed since your review")
        self.check_approval()
        repository = self.check_repository()
        self.check_unchanged()
        self.step("Preparing the files")
        committed = self.commit()
        self.step("Asking GitHub for changes")
        tracking, theirs = fetch(self.root, self.branch, repository.slug, self.account, self.client,
                                 self.cancelled, self.url_for, self.protocol)
        self.remote = tracking.removeprefix("refs/remotes/").removesuffix(f"/{self.branch}")
        mine = run(self.root, "rev-parse", "HEAD").strip()
        ahead, behind = _distance(self.root, mine, theirs) if theirs else (1, 0)
        result = SyncResult(repository, committed, behind)
        target = mine
        if behind and not ahead:
            _refuse_lfs(self.root, theirs)
            target = theirs
        elif behind:
            self.step("Merging both sides")
            _refuse_lfs(self.root, theirs)
            target = self.merge(mine, theirs, repository)
        if target != theirs:
            self.step("Checking the commits for secrets")
            self.check_outgoing(target, theirs)
        if target != mine:
            self.step("Bringing changes into the project")
            self.bring_in(target)
        if target != theirs:
            result.pushed = int(run(self.root, "rev-list", "--count", target,
                                    *(("--not", theirs) if theirs else ()), timeout=120))
            self.step("Uploading")
            self.push(repository)
        else:
            self.track(theirs)
        return result

    def check_repository(self) -> Repository:
        repository = self.client.repository(self.approval.destination.slug)
        if repository.private != self.approval.destination.private:
            raise PublishError(f"{repository.slug} is now {repository.visibility.lower()}, which is not what "
                               "you reviewed.")
        if repository.archived or not repository.can_push:
            raise PublishError(f"You cannot upload to {repository.slug}.")
        return repository

    def keep_out_unselected(self) -> None:
        """An unticked file is skipped this time only, so it stays visible as a pending change."""

    def identity(self) -> tuple[str, ...]:
        return (f"user.name={self.prepared.author_name or self.account.login}",
                f"user.email={self.prepared.author_email or self.account.private_email}")

    def merge(self, mine: str, theirs: str, repository: Repository) -> str:
        """Create the merge commit in Git's object store. The project folder is not involved."""
        tree, conflicts = merge_trees(self.root, mine, theirs)
        if conflicts:
            missing = [c for c in conflicts if c.path not in self.resolutions]
            if missing or self.decided_on != (mine, theirs):
                raise ConflictsFound(conflicts, mine, theirs)
            tree = resolve(self.root, tree, conflicts, self.resolutions)
        message = f"Merge changes from github.com/{repository.slug}"
        return run(self.root, "commit-tree", tree, "-p", mine, "-p", theirs, "-m", message,
                   config=self.identity()).strip()

    def check_outgoing(self, target: str, theirs: str) -> None:
        accepted = {name for name, _ in self.prepared.history} | set(self.resolutions) \
            | {f.path for f in self.prepared.files if f.path in self.approval.selected and f.finding}
        for name, finding in outgoing_findings(self.root, self.cancelled, self.report, target, theirs):
            if finding.level is Level.BLOCK or not (name in accepted or self.already_public(theirs, name)):
                raise PublishError(f"{name} looks sensitive: {finding.reason}. Nothing was uploaded.")

    def already_public(self, theirs: str, name: str) -> bool:
        """The version on GitHub has a finding of its own, so this is nothing new."""
        try:
            size = int(run(self.root, "cat-file", "-s", f"{theirs}:{name}"))
            return safety.check(name, size, lambda: run_bytes(self.root, "cat-file", "blob",
                                                              f"{theirs}:{name}")) is not None
        except (GitError, ValueError):
            return False

    def bring_in(self, target: str) -> None:
        try:
            run(self.root, "merge", "--ff-only", "--quiet", "--no-autostash", target, timeout=600)
        except GitError as error:
            text = error.output
            if "would be overwritten" in text or "local changes" in text:
                names = [line.strip() for line in text.splitlines()
                         if not line.startswith(("error:", "Please", "Aborting", "Updating"))]
                listed = f" ({', '.join(names[:5])})" if names else ""
                raise PublishError(f"Changes from GitHub touch files you changed but did not include{listed}. "
                                   "Your files were left as they are. Include those files, or move them away, "
                                   "then synchronize again.") from None
            raise PublishError(f"Git could not update the project folder: {error}") from None
        self.done.append("brought changes from GitHub into the project")


def merge_trees(root: str, mine: str, theirs: str) -> tuple[str, list[Conflict]]:
    """Merge two commits in memory. Returns the resulting tree and what is in conflict."""
    try:
        output = run(root, "merge-tree", "--write-tree", "-z", "--messages", mine, theirs, timeout=600,
                     accepted=(0, 1))
    except GitError as error:
        if "usage:" in error.output or "unknown option" in error.output:
            raise PublishError("Merging needs Git 2.38 or newer. Update Git for Windows.") from None
        if "unrelated histories" in error.output:
            raise PublishError("The project and its GitHub repository have no common history.") from None
        raise
    fields = output.split("\0")
    tree, rest = fields[0].strip(), fields[1:]
    stages: dict[str, dict[int, tuple[str, str]]] = {}
    index = 0
    while index < len(rest) and rest[index]:
        head, path = rest[index].split("\t", 1)
        mode, sha, stage = head.split(" ")
        stages.setdefault(path, {})[int(stage)] = (mode, sha)
        index += 1
    index += 1
    kinds = set()
    while index < len(rest) and rest[index].isdigit():  # Count, paths, type, message
        count = int(rest[index])
        kind = rest[index + count + 1]
        if kind.startswith("CONFLICT"):
            kinds.add(kind[len("CONFLICT ("):-1])
        index += count + 3
    if unusual := kinds - set(SIMPLE_CONFLICTS):
        raise PublishError(f"The changes here and on GitHub conflict in a way that RepoBridge cannot resolve "
                           f"({', '.join(sorted(unusual))}). Merge them with Git. Nothing was changed.")
    found = [_conflict(root, tree, path, versions) for path, versions in sorted(stages.items())]
    for conflict in found:
        if conflict.text:  # Git labels the two sides with commit numbers
            conflict.text = conflict.text.replace(f"<<<<<<< {mine}", "<<<<<<< your version") \
                .replace(f">>>>>>> {theirs}", ">>>>>>> version from GitHub")
    return tree, found


def _conflict(root: str, tree: str, path: str, stages: dict[int, tuple[str, str]]) -> Conflict:
    conflict = Conflict(path, stages.get(2), stages.get(3))
    if conflict.mine and conflict.theirs and conflict.mine[0].startswith("100"):
        data = run_bytes(root, "cat-file", "blob", f"{tree}:{path}")
        if len(data) <= MAX_EDITABLE and b"\0" not in data and b"<<<<<<< " in data:
            try:
                conflict.text = data.decode("utf-8")
            except UnicodeDecodeError:
                pass
    return conflict


def has_markers(text: str) -> bool:
    return any(line.startswith(("<<<<<<< ", ">>>>>>> ")) or line.rstrip("\r\n") == "======="
               for line in text.splitlines())


def resolve(root: str, tree: str, conflicts: list[Conflict], resolutions: dict[str, Resolution]) -> str:
    """Build the merged tree from the user's decisions, in a temporary index."""
    lines = []
    for conflict in conflicts:
        decision = resolutions[conflict.path]
        entry = conflict.mine if decision.choice == "mine" else conflict.theirs
        if decision.choice == "text":
            if has_markers(decision.text):
                raise PublishError(f"{conflict.path} still contains conflict markers.")
            sha = run(root, "hash-object", "-w", "--stdin", stdin=decision.text.encode("utf-8")).strip()
            entry = ((conflict.mine or conflict.theirs)[0], sha)
        # Mode 0 removes the entry, which is right when the chosen side deleted the file.
        mode, sha = entry or ("0", "0" * len(tree))
        lines.append(f"{mode} {sha}\t{conflict.path}")
    with tempfile.TemporaryDirectory(prefix="repobridge-") as scratch:
        env = {"GIT_INDEX_FILE": os.path.join(scratch, "index")}
        run(root, "read-tree", tree, env=env)
        run(root, "update-index", "-z", "--index-info", stdin="\0".join(lines).encode() + b"\0", env=env)
        return run(root, "write-tree", env=env).strip()


def synchronize(plan: SyncPlan, selected: set[str], message: str, account: Account, client: GitHubClient,
                report: Report = lambda _m, _p: None, cancelled: Cancelling = lambda: False,
                resolutions: dict[str, Resolution] | None = None, decided_on: tuple[str, str] | None = None,
                url_for: Callable[[str], str] = github_url, protocol: str = "https") -> SyncResult:
    """Carry out a reviewed plan. ``decided_on`` names the two commits the resolutions were made for."""
    owner, _, name = plan.repository.slug.partition("/")
    approval = Approval(Destination(owner, name, plan.repository.private, False), selected, message)
    synchronizer = Synchronizer(plan, approval, resolutions, decided_on, account, client, report, cancelled,
                                url_for, protocol)
    try:
        return synchronizer.run()
    except ConflictsFound:
        raise
    except AppError as error:
        raise explained(error, synchronizer.done) from None


def suggest_message(paths: list[str]) -> str:
    names = [path.rsplit("/", 1)[-1] for path in paths]
    if not names:
        return ""
    if len(names) <= 3:
        return "Update " + ", ".join(names)
    return f"Update {', '.join(names[:2])} and {len(names) - 2} more files"


def synchronize_unattended(project: Project, approved: Repository, branch: str, account: Account,
                           client: GitHubClient, report: Report = lambda _m, _p: None,
                           cancelled: Cancelling = lambda: False, **options) -> SyncResult:
    """Synchronize without a person watching. Anything out of the ordinary stops it instead."""
    plan = prepare_sync(project, account, client, report, cancelled, **options)
    prepared = plan.prepared
    if prepared.problems:
        raise NeedsReview(prepared.problems[0])
    repository = plan.repository
    if repository.slug.lower() != approved.slug.lower() or prepared.branch != branch:
        raise NeedsReview(f"You approved {approved.slug}, branch {branch}. The project now uses "
                          f"{repository.slug}, branch {prepared.branch}.")
    if repository.private != approved.private:
        raise NeedsReview(f"{repository.slug} is now {repository.visibility.lower()}. Approve it again.")
    flagged = [(f.path, f.finding) for f in prepared.files if f.finding] + prepared.history
    if flagged:
        name, finding = flagged[0]
        more = f" and {len(flagged) - 1} more" if len(flagged) > 1 else ""
        raise NeedsReview(f"Check this before it is uploaded: {name} ({finding.reason}){more}.")
    deleted = sum(f.change == "Deleted" for f in prepared.files)
    tracked = run(prepared.project.path, "ls-files", "-z").count("\0")
    if deleted > max(10, tracked * 0.3):
        raise NeedsReview(f"{deleted} of {tracked} files were deleted. Confirm that this is intended.")
    if plan.nothing_to_do:
        return SyncResult(repository)
    paths = [f.path for f in prepared.files]
    return synchronize(plan, set(paths), suggest_message(paths), account, client, report, cancelled, **options)
