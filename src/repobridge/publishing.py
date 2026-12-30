"""Publish a project to GitHub: look, let the user decide, check again, then upload.

``prepare`` only reads. ``publish`` acts on exactly what was approved and stops if anything
changed in between. The upload is the last step, after the finished commits were checked.
"""

from __future__ import annotations

import base64
import os
import re
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import git_ops, safety, templates
from .errors import AppError, Cancelled
from .git_ops import GitError, github_slug, run, run_bytes
from .github.auth import Account
from .github.client import GitHubClient, GitHubError, Repository, valid_name
from .models import Project
from .safety import Finding, Level

Report = Callable[[str, int], None]  # Message and percentage; -1 when unknown
Cancelling = Callable[[], bool]

BATCH_BYTES = 64 * safety.MIB
PUSH_SECONDS = 3 * 3600
FALLBACK_BRANCH = "main"

# Repository settings that run programs, or that change where or how an upload travels.
_UNSAFE_CONFIG = re.compile(
    r"^(core\.(sshcommand|gitproxy|worktree|editor|askpass|alternaterefscommand)|gpg\..*|filter\..*\.(clean|smudge|process)"
    r"|http\..*(sslverify|sslcainfo|sslcapath|proxy|extraheader|cookiefile|curloptresolve|sslcert|sslkey)"
    r"|url\..*|merge\..*\.driver|remote\..*\.(vcs|proxy|receivepack|uploadpack))$", re.IGNORECASE)


class PublishError(AppError):
    pass


@dataclass
class FileEntry:
    path: str  # Relative, with forward slashes
    size: int
    change: str  # "New", "Modified" or "Deleted"
    finding: Finding | None = None
    signature: tuple = ()

    @property
    def level(self) -> Level:
        return self.finding.level if self.finding else Level.OK


@dataclass
class Preparation:
    """Everything the user needs to see before deciding."""

    project: Project
    is_repo: bool = False
    head: str = ""
    branch: str = FALLBACK_BRANCH
    commits: int = 0
    files: list[FileEntry] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)  # Matched by ignore rules
    history: list[tuple[str, Finding]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # Any of these rules out publishing
    notes: list[str] = field(default_factory=list)
    linked_slug: str = ""
    author_name: str = ""
    author_email: str = ""
    has_readme: bool = False
    gitignore: str = ""  # Current content
    has_gitignore: bool = False


@dataclass(frozen=True)
class Destination:
    owner: str
    name: str
    private: bool
    create: bool
    description: str = ""

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass
class Approval:
    """What the user agreed to in the review step."""

    destination: Destination
    selected: set[str]
    message: str
    gitignore: str | None = None  # None: leave as it is
    readme: str | None = None


@dataclass
class PublishResult:
    repository: Repository
    branch: str
    commit_sha: str
    files: int


# --- Looking ------------------------------------------------------------------------------

def _nul_list(output: str) -> list[str]:
    return [item for item in output.split("\0") if item]


def _content(root: str, path: str, size: int) -> Callable[[], bytes]:
    def read() -> bytes:
        full = os.path.join(root, path)
        if os.path.islink(full):
            return os.readlink(full).encode("utf-8", "replace")
        try:
            with open(full, "rb") as handle:
                return handle.read(size + 1)
        except OSError as error:
            raise PublishError(f"{path} could not be read: {error.strerror or error}") from None

    return read


def _signature(root: str, path: str) -> tuple:
    try:
        info = os.lstat(os.path.join(root, path))
    except OSError:
        return ()
    return (info.st_size, info.st_mtime_ns)


def _entry(root: str, path: str, change: str) -> FileEntry:
    signature = _signature(root, path)
    if not signature:
        return FileEntry(path, 0, "Deleted")
    size = signature[0]
    return FileEntry(path, size, change, safety.check(path, size, _content(root, path, size)), signature)


def outgoing_findings(root: str, cancelled: Cancelling = lambda: False,
                      report: Report = lambda _m, _p: None, tip: str = "HEAD",
                      published: str = "") -> list[tuple[str, Finding]]:
    """Check every file version in the history of ``tip``, because a push uploads all of them.

    History that is already on GitHub, reachable from ``published``, is left aside.
    """
    blobs: dict[str, str] = {}
    wanted = (tip, "--not", published) if published else (tip,)
    for line in run(root, "rev-list", "--objects", *wanted, timeout=600, cancelled=cancelled).splitlines():
        sha, _, path = line.partition(" ")
        blobs.setdefault(sha, path)
    if not blobs:
        return []  # Everything is on GitHub already
    listing = run(root, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)",
                  stdin="\n".join(blobs).encode() + b"\n", timeout=600, cancelled=cancelled)
    sizes = {}
    for line in listing.splitlines():
        sha, kind, size = line.split(" ")[:3]
        if kind == "blob":
            sizes[sha] = int(size)

    found: dict[str, Finding] = {}

    def add(path: str, finding: Finding | None) -> None:
        if finding and (path not in found or finding.level > found[path].level):
            found[path] = finding

    # Names in the current version, since identical content is listed under one name only.
    if not published:
        for path in _nul_list(run(root, "ls-tree", "-r", "-z", "--name-only", tip, timeout=120)):
            add(path, safety.check_name(path))
    batch: list[str] = []
    pending, done = 0, 0
    for sha, size in sizes.items():
        add(blobs[sha], safety.worst(safety.check_name(blobs[sha]), safety.check_size(size)))
        if size > safety.SCAN_LIMIT:
            continue
        batch.append(sha)
        pending += size
        if pending >= BATCH_BYTES:
            _check_batch(root, batch, blobs, add, cancelled)
            done += len(batch)
            report("Checking the history for secrets", done * 100 // len(sizes))
            batch, pending = [], 0
    _check_batch(root, batch, blobs, add, cancelled)
    return sorted(found.items(), key=lambda item: (-item[1].level, item[0]))


def _check_batch(root: str, batch: list[str], names: dict[str, str], add, cancelled: Cancelling) -> None:
    if not batch:
        return
    data = run_bytes(root, "cat-file", "--batch", stdin="\n".join(batch).encode() + b"\n", timeout=600,
                     cancelled=cancelled)
    position = 0
    for sha in batch:
        end = data.index(b"\n", position)
        size = int(data[position:end].split(b" ")[2])
        content = data[end + 1:end + 1 + size]
        position = end + size + 2
        add(names[sha], safety.check_content(content))
        if names[sha].endswith(".gitattributes") and b"filter=lfs" in content:
            add(names[sha], Finding(Level.BLOCK, "Uses Git LFS, which RepoBridge does not support yet"))


def _config_value(path: str, key: str) -> str:
    try:
        return run(path, "config", "--get", key).strip()
    except GitError:
        return ""


def inspect_repository(result: Preparation, root: str) -> None:
    result.is_repo = True
    if os.path.normcase(os.path.realpath(root)) != os.path.normcase(os.path.realpath(result.project.path)):
        result.problems.append(f"This folder is part of a larger repository at {root}. Publish that project "
                               "instead, because Git always uploads a whole repository.")
        return
    config = git_ops.local_config(root)
    unsafe = sorted({key for key, _ in config if _UNSAFE_CONFIG.match(key)})
    if unsafe:
        result.problems.append("This repository's own Git settings run programs or redirect uploads "
                               f"({', '.join(unsafe[:3])}). RepoBridge does not publish such repositories.")
        return
    info = git_ops.parse_status(run(root, "status", "--porcelain=v2", "--branch", "--untracked-files=no",
                                    timeout=120))
    result.branch = info.branch
    git_dir = Path(run(root, "rev-parse", "--absolute-git-dir").strip())
    if info.branch == "(detached)":
        result.problems.append("No branch is checked out. Switch to a branch first.")
    if info.conflicts or any((git_dir / name).exists() for name in (
            "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")):
        result.problems.append("A merge or rebase is unfinished. Complete or abort it first.")
    if run(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        result.problems.append("This is a shallow clone without its full history. Run "
                               "\"git fetch --unshallow\" first.")
    if info.has_commits:
        result.head = run(root, "rev-parse", "HEAD").strip()
        result.commits = int(run(root, "rev-list", "--count", "HEAD", timeout=120))
    result.linked_slug = github_slug(git_ops.pick_remote(config, info.branch))
    hooks = git_dir / "hooks"
    active = [h.name for h in hooks.iterdir() if h.is_file() and h.suffix != ".sample"] \
        if hooks.is_dir() else []
    if active or any(key == "core.hookspath" for key, _ in config):
        result.notes.append("This repository has Git hooks. RepoBridge does not run them.")


def prepare(project: Project, gitignore: str | None = None, report: Report = lambda _m, _p: None,
            cancelled: Cancelling = lambda: False, published: str = "") -> Preparation:
    """Collect what would be published. ``gitignore`` is a proposed text to take into account.

    ``published`` names a commit that is already on GitHub, so its history needs no check.
    """
    path = project.path
    result = Preparation(project)
    if not os.path.isdir(path):
        raise PublishError(f"This folder does not exist: {path}")
    report("Reading the project", -1)
    names = os.listdir(path)
    result.has_readme = any(name.lower().startswith("readme") for name in names)
    result.has_gitignore = ".gitignore" in names
    if result.has_gitignore:
        result.gitignore = Path(path, ".gitignore").read_text("utf-8", "replace")
    root = git_ops.find_root(path)
    if root:
        inspect_repository(result, root)
        if result.problems:
            return result
    if gitignore is None:
        gitignore = result.gitignore if result.has_gitignore else templates.gitignore(project)

    with tempfile.TemporaryDirectory(prefix="repobridge-") as scratch:
        rules = Path(scratch, "rules")
        rules.write_text(gitignore, "utf-8", newline="\n")
        where: tuple[str, ...] = ()
        if not root:
            # Git itself decides what is ignored, using a throwaway repository outside the project.
            run(scratch, "init", "-q", "--template=", scratch)
            where = (f"--git-dir={os.path.join(scratch, '.git')}", f"--work-tree={path}")
        listing = (*where, "ls-files", "-z", "--others", "--exclude-standard", f"--exclude-from={rules}")
        untracked = _nul_list(run(path, *listing, timeout=300, cancelled=cancelled))
        result.left_out = _nul_list(run(path, *listing, "--ignored", "--directory", timeout=300,
                                        cancelled=cancelled))

    changed: list[tuple[str, str]] = []
    if root:
        fields = _nul_list(run(path, "status", "--porcelain=v2", "-z", "--no-renames",
                               "--untracked-files=no", timeout=300, cancelled=cancelled))
        for line in fields:
            parts = line.split(" ", 8)
            if parts[2].startswith("S"):
                result.notes.append(f"The submodule {parts[8]} has changes, which are not included.")
            else:
                changed.append((parts[8], "New" if parts[1][0] == "A" else "Modified"))
    for name in untracked:
        if name.endswith("/"):
            result.notes.append(f"{name} has its own Git repository and is not included. Publish it separately.")
        else:
            changed.append((name, "New"))

    for index, (name, change) in enumerate(changed):
        if cancelled():
            raise Cancelled("Cancelled")
        if index % 20 == 0:
            report(f"Checking files for secrets: {index:,} of {len(changed):,}", index * 100 // len(changed))
        result.files.append(_entry(path, name, change))
    result.files.sort(key=lambda f: (-f.level, f.path.lower()))
    if any(f.path.endswith(".gitattributes") and f.change != "Deleted"
           and b"filter=lfs" in _content(path, f.path, f.size)() for f in result.files):
        result.problems.append("This project uses Git LFS, which RepoBridge does not support yet.")
    if result.head:
        report("Checking the history for secrets", -1)
        result.history = outgoing_findings(path, cancelled, report, published=published)
        blocked = [f"{name} ({finding.reason})" for name, finding in result.history
                   if finding.level is Level.BLOCK]
        if blocked:
            result.problems.append(
                "Earlier commits contain files that must not be published: " + "; ".join(blocked[:5])
                + (f"; and {len(blocked) - 5} more" if len(blocked) > 5 else "") + ". Deleting a file does not "
                "remove it from the history. Replace any exposed key, then clean the history, for example with "
                "git filter-repo.")
    if root or git_ops.git_executable():
        result.author_name = _config_value(path if root else tempfile.gettempdir(), "user.name")
        result.author_email = _config_value(path if root else tempfile.gettempdir(), "user.email")
    return result


# --- Acting -------------------------------------------------------------------------------

def github_url(slug: str) -> str:
    return f"https://github.com/{slug}.git"


def _exclude_pattern(path: str) -> str:
    escaped = re.sub(r"([\\*?\[\]])", r"\\\1", path)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return "/" + escaped


def _with_paths(root: str, paths: Iterable[str], *args: str, **options) -> str:
    """Pass paths through a file: any number, any characters, never read as options or patterns."""
    return run(root, *args, "--pathspec-from-file=-", "--pathspec-file-nul",
               stdin="\0".join(sorted(paths)).encode(), env={"GIT_LITERAL_PATHSPECS": "1"}, timeout=600,
               **options)


class Publisher:
    def __init__(self, prepared: Preparation, approval: Approval, account: Account, client: GitHubClient,
                 report: Report, cancelled: Cancelling, url_for: Callable[[str], str], protocol: str):
        self.prepared, self.approval, self.account, self.client = prepared, approval, account, client
        self.report, self.cancelled = report, cancelled
        self.url_for, self.protocol = url_for, protocol
        self.root = prepared.project.path
        self.done: list[str] = []  # Told to the user if a later step fails

    def step(self, message: str) -> None:
        if self.cancelled():
            raise Cancelled("Cancelled")
        self.report(message, -1)

    def run(self) -> PublishResult:
        self.step("Checking the destination")
        self.check_approval()
        repository = self.check_destination()
        self.step("Checking that nothing changed since your review")
        self.check_unchanged()
        self.step("Preparing the files")
        files = self.commit()
        self.keep_out_unselected()
        self.step("Checking the commits for secrets")
        self.check_commits()
        if repository is None:
            self.step("Creating the repository on GitHub")
            repository = self.create_repository()
        self.connect_remote(repository)
        self.step("Uploading")
        sha = self.push(repository)
        return PublishResult(repository, self.branch, sha, files)

    @property
    def branch(self) -> str:
        return self.prepared.branch

    def check_approval(self) -> None:
        prepared, destination = self.prepared, self.approval.destination
        if prepared.problems:
            raise PublishError(prepared.problems[0])
        if not valid_name(destination.name):
            raise PublishError("The repository name may only contain letters, digits, '.', '-' and '_'.")
        if prepared.linked_slug and prepared.linked_slug.lower() != destination.slug.lower():
            raise PublishError(f"This project is already linked to {prepared.linked_slug}.")
        known = {f.path: f for f in prepared.files}
        for path in self.approval.selected:
            if path not in known:
                raise PublishError(f"{path} was not part of the review.")
            if known[path].level is Level.BLOCK:
                raise PublishError(f"{path} cannot be published: {known[path].finding.reason}.")
        if not prepared.head and not self.approval.selected:
            raise PublishError("Select at least one file.")
        if self.approval.selected and not self.approval.message.strip():
            raise PublishError("Enter a commit message.")

    def check_destination(self) -> Repository | None:
        destination = self.approval.destination
        if destination.create:
            return None
        repository = self.client.repository(destination.slug)
        if repository.archived:
            raise PublishError(f"{repository.slug} is archived, so it accepts no changes.")
        if not repository.can_push:
            raise PublishError(f"You do not have permission to push to {repository.slug}.")
        if repository.private != destination.private:
            raise PublishError(f"{repository.slug} is now {repository.visibility.lower()}, which is not what "
                               "you reviewed.")
        self.check_remote_branch(repository)
        return repository

    def check_remote_branch(self, repository: Repository) -> None:
        """Only ever add to a branch. Work on GitHub that is missing here is never replaced."""
        remote_sha = self.client.branch_sha(repository.slug, self.branch)
        if not remote_sha:
            return
        contained = False
        if self.prepared.head:
            try:
                run(self.root, "merge-base", "--is-ancestor", remote_sha, "HEAD")
                contained = True
            except GitError:
                pass
        if not contained:
            raise PublishError(
                f"The branch {self.branch} of {repository.slug} already has commits that are not in this "
                "folder. Nothing was changed there. Choose an empty repository, or bring that work in with Git "
                "first. Pulling arrives in version 1.2.")

    def check_unchanged(self) -> None:
        root = git_ops.find_root(self.root)
        same_repo = bool(root) == self.prepared.is_repo
        head, branch = "", self.branch
        if root and same_repo:
            info = git_ops.parse_status(run(self.root, "status", "--porcelain=v2", "--branch",
                                            "--untracked-files=no", timeout=120))
            head = run(self.root, "rev-parse", "HEAD").strip() if info.has_commits else ""
            branch = info.branch
        if not same_repo or head != self.prepared.head or branch != self.branch:
            raise PublishError("The project changed since your review. Review it again.")
        for entry in self.prepared.files:
            if entry.path in self.approval.selected and _signature(self.root, entry.path) != entry.signature:
                raise PublishError(f"{entry.path} changed since your review. Review it again.")

    def write_files(self) -> set[str]:
        written = set()
        approval = self.approval
        if approval.gitignore is not None:
            Path(self.root, ".gitignore").write_text(approval.gitignore, "utf-8", newline="\n")
            written.add(".gitignore")
        if approval.readme is not None:
            try:
                with open(Path(self.root, "README.md"), "x", encoding="utf-8", newline="\n") as handle:
                    handle.write(approval.readme)
            except FileExistsError:
                raise PublishError("A README.md appeared since your review. Review it again.") from None
            written.add("README.md")
        if written:
            self.done.append(f"wrote {' and '.join(sorted(written))}")
        return written

    def commit(self) -> int:
        try:
            written = self.write_files()
        except OSError as error:
            raise PublishError(f"The project folder cannot be written: {error.strerror or error}") from None
        if not self.prepared.is_repo:
            run(self.root, "init", "-q", f"--initial-branch={self.branch}")
            self.done.append("set up Git in the project")
        paths = self.approval.selected | written
        self.approved_paths = paths
        if not paths:
            return 0
        # -f, because the user picked these files whatever the ignore rules say.
        _with_paths(self.root, paths, "add", "-A", "-f")
        staged = set(_nul_list(run(self.root, "diff", "--cached", "--name-only", "--no-renames", "-z",
                                   timeout=120)))
        paths = paths & staged
        if not paths:
            return 0  # Only line endings or dates differed
        name = self.prepared.author_name or self.account.login
        email = self.prepared.author_email or self.account.private_email
        with tempfile.TemporaryDirectory(prefix="repobridge-") as scratch:
            message = Path(scratch, "message")
            message.write_text(self.approval.message.strip() + "\n", "utf-8", newline="\n")
            _with_paths(self.root, paths, "commit", "-q", "--only", "-F", str(message),
                        config=(f"user.name={name}", f"user.email={email}"))
        self.done.append(f"committed {len(paths)} file{'s' * (len(paths) != 1)} on this computer")
        return len(paths)

    def keep_out_unselected(self) -> None:
        """Remember what was left out, in Git's private list that is never uploaded.

        Otherwise these files would count as pending changes forever.
        """
        left_out = {f.path for f in self.prepared.files if f.path not in self.approval.selected}
        left_out |= set(self.prepared.left_out)
        listing = ("ls-files", "-z", "--others", "--exclude-standard")
        untracked = set(_nul_list(run(self.root, *listing, timeout=300)))
        untracked |= set(_nul_list(run(self.root, *listing, "--directory", timeout=300)))
        skipped = sorted(untracked & left_out)
        if not skipped:
            return
        location = run(self.root, "rev-parse", "--git-path", "info/exclude").strip()
        target = Path(self.root, location)
        target.parent.mkdir(parents=True, exist_ok=True)
        present = target.read_text("utf-8", "replace") if target.exists() else ""
        lines = [p for p in map(_exclude_pattern, skipped) if p not in present.splitlines()]
        if lines:
            with open(target, "a", encoding="utf-8", newline="\n") as handle:
                handle.write("\n" * bool(present and not present.endswith("\n"))
                             + "# Left out when publishing with RepoBridge\n" + "\n".join(lines) + "\n")

    def check_commits(self) -> None:
        """The last gate looks at what Git will really send, not at the files on disk."""
        head = run(self.root, "rev-parse", "HEAD").strip()
        if head != self.prepared.head:
            changed = set(_nul_list(run(self.root, "diff-tree", "-r", "-z", "--root", "--no-commit-id",
                                        "--name-only", "--no-renames", "HEAD")))
            if surplus := changed - self.approved_paths:
                raise PublishError(f"The commit contains files you did not select: {sorted(surplus)[0]}.")
        accepted = {name for name, _ in self.prepared.history} \
            | {f.path for f in self.prepared.files if f.path in self.approval.selected and f.finding}
        for name, finding in outgoing_findings(self.root, self.cancelled, self.report):
            if finding.level is Level.BLOCK or name not in accepted:
                raise PublishError(f"{name} looks sensitive: {finding.reason}. Nothing was uploaded.")

    def create_repository(self) -> Repository:
        wanted = self.approval.destination
        repository = self.client.create_repository(wanted.owner, wanted.name, wanted.private,
                                                   wanted.description, self.account.login)
        self.done.append(f"created {repository.slug} on GitHub")
        if repository.private != wanted.private:
            raise PublishError(f"GitHub created {repository.slug} as {repository.visibility.lower()}, which is "
                               "not what you chose. Nothing was uploaded.")
        return repository

    def connect_remote(self, repository: Repository) -> None:
        config = git_ops.local_config(self.root)
        urls = {key[len("remote."):-len(".url")]: value for key, value in config
                if key.startswith("remote.") and key.endswith(".url")}
        self.remote = next((name for name, url in urls.items()
                            if github_slug(url).lower() == repository.slug.lower()), "")
        if not self.remote:
            self.remote = next(name for name in ("origin", "github", "repobridge", "repobridge-2")
                               if name not in urls)
            run(self.root, "remote", "add", self.remote, github_url(repository.slug))

    def push(self, repository: Repository) -> str:
        sha = run(self.root, "rev-parse", "HEAD").strip()
        url = self.url_for(repository.slug)
        ref = f"refs/heads/{self.branch}"

        def on_message(text: str) -> None:
            if match := re.search(r"(Compressing|Writing) objects:\s+(\d+)%.*?(?:, ([\d.]+ \w+))?(?: \||,|$)",
                                  text):
                size = f" ({match[3]})" if match[3] else ""
                self.report("Compressing" if match[1] == "Compressing" else f"Uploading{size}", int(match[2]))

        network = network_options(self.root, url, self.account.token, self.protocol)
        try:
            run(self.root, "push", "--progress", "--no-follow-tags", "--no-signed", "--no-verify",
                "--recurse-submodules=no", url, f"{sha}:{ref}", timeout=PUSH_SECONDS,
                cancelled=self.cancelled, on_message=on_message, **network)
        except Cancelled:
            if self.arrived(repository, sha):
                self.track(sha)  # It was already complete when the user pressed Cancel
                return sha
            raise
        except GitError as error:
            raise PublishError(explain_push(error, self.account.token)) from None
        self.done.append("uploaded the commits")
        self.track(sha)
        if not self.arrived(repository, sha):
            raise PublishError("The upload finished, but GitHub does not show the new commit yet. Open the "
                               "repository to check.")
        return sha

    def arrived(self, repository: Repository, sha: str) -> bool:
        for attempt in range(4):
            try:
                if self.client.branch_sha(repository.slug, self.branch) == sha:
                    return True
            except GitHubError:
                pass
            time.sleep(attempt * 0.5)
        return False

    def track(self, sha: str) -> None:
        run(self.root, "update-ref", f"refs/remotes/{self.remote}/{self.branch}", sha)
        run(self.root, "config", f"branch.{self.branch}.remote", self.remote)
        run(self.root, "config", f"branch.{self.branch}.merge", f"refs/heads/{self.branch}")


def network_options(root: str, url: str, token: str, protocol: str) -> dict:
    """Options for ``run`` that let Git talk to this one address, signed in with ``token``."""
    config = (f"url.{url}.insteadOf={url}", f"url.{url}.pushInsteadOf={url}", "credential.helper=",
              "http.sslVerify=true", "push.pushOption=")
    if run(root, "ls-remote", "--get-url", url, config=config).strip() != url:
        raise PublishError("Your Git settings send this address somewhere else (url.insteadOf). "
                           "Nothing was transferred.")
    return {"config": config, "env": {"GIT_ALLOW_PROTOCOL": protocol, "GIT_ASKPASS": "", "SSH_ASKPASS": "",
                                      **token_environment(token, url)}}


def token_environment(token: str, url: str) -> dict[str, str]:
    """Hand Git the token for one host only, through the environment.

    Command lines are visible to other programs on the computer; this is not.
    """
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}/"
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{base}.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}


def explain_push(error: GitError, token: str) -> str:
    text = error.output or str(error)
    for needle, explanation in (
        ("GH007", "GitHub refused the commits because they would reveal your private email address. Set Git's "
                  "user.email to your GitHub noreply address, or allow it in your GitHub email settings."),
        ("GH013", "GitHub's rules for this repository refused the upload. It may have found a secret."),
        ("GH001", "GitHub refused a file larger than 100 MB."),
        ("workflow", "Your sign-in may not change GitHub Actions files. Leave out .github/workflows, or connect "
                     "with a token that has the \"workflow\" permission."),
        ("non-fast-forward", "GitHub has commits that are not in this folder. Nothing was replaced."),
        ("fetch first", "GitHub has commits that are not in this folder. Nothing was replaced."),
        ("could not read Username", "GitHub did not accept the sign-in. Connect again."),
        ("Authentication failed", "GitHub did not accept the sign-in. Connect again."),
        ("403", "Your sign-in is not allowed to push to this repository."),
        ("Could not resolve host", "GitHub could not be reached. Check your internet connection."),
        ("Failed to connect", "GitHub could not be reached. Check your internet connection."),
    ):
        if needle in text:
            return explanation
    lines = [line.removeprefix("remote:").strip() for line in text.splitlines()]
    detail = "\n".join(line for line in lines if line)[-600:]
    return "The upload failed. Git said:\n" + (detail.replace(token, "***") if token else detail)


def explained(error: AppError, done: list[str]) -> AppError:
    """Add to a failure which steps had already been completed."""
    text = str(error)
    if done:
        text += "\n\nCompleted before this: RepoBridge " + ", ".join(done) + "."
    elif isinstance(error, Cancelled):
        text += ". Nothing was changed."
    return (Cancelled if isinstance(error, Cancelled) else PublishError)(text)


def publish(prepared: Preparation, approval: Approval, account: Account, client: GitHubClient,
            report: Report = lambda _m, _p: None, cancelled: Cancelling = lambda: False,
            url_for: Callable[[str], str] = github_url, protocol: str = "https") -> PublishResult:
    """Publish what was approved. On failure, say which steps had already been completed."""
    publisher = Publisher(prepared, approval, account, client, report, cancelled, url_for, protocol)
    try:
        return publisher.run()
    except AppError as error:
        raise explained(error, publisher.done) from None
