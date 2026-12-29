"""Walk folders once and turn them into Project records. Read-only by design."""

from __future__ import annotations

import os
import stat
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ..models import Project
from . import markers
from .manifests import is_stray_package_json
from .markers import STRONG, WEAK, Evidence

DEFAULT_EXCLUDES: tuple[str, ...] = (
    "node_modules", "bower_components", "venv", "env", "virtualenv", "site-packages",
    "__pycache__", "build", "dist", "out", "target", "bin", "obj", "debug", "release",
    "vendor", "pods", "deriveddata", "cache", "caches", "coverage", "htmlcov", "logs",
    "cmake-build-debug", "cmake-build-release", "managed_components",
    "appdata", "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information",
)
_MOUNT_POINT_TAG = 0xA0000003  # Windows junction


@dataclass
class ScanOptions:
    excludes: Iterable[str] = DEFAULT_EXCLUDES
    list_components: bool = False  # List same-technology subprojects separately


@dataclass
class ScanProgress:
    current: str
    folders: int
    found: int


@dataclass
class ScanResult:
    projects: list[Project] = field(default_factory=list)
    scanned_roots: list[str] = field(default_factory=list)  # Keys of roots that were readable
    folders: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)
    cancelled: bool = False


@dataclass
class _Draft:
    path: str
    key: str
    evidence: list[Evidence]
    own_git: bool
    parent: _Draft | None
    size: int = 0
    files: int = 0
    modified: float = 0.0
    extensions: Counter = field(default_factory=Counter)

    @property
    def strength(self) -> int:
        return max((e.strength for e in self.evidence), default=0)

    def lineage(self) -> Iterable[_Draft]:
        draft: _Draft | None = self
        while draft:
            yield draft
            draft = draft.parent


def path_key(path: str | os.PathLike) -> str:
    """Identity of a folder: links resolved, case folded where the platform does so."""
    return os.path.normcase(os.path.realpath(path))


def is_inside(key: str, root_key: str) -> bool:
    return key == root_key or key.startswith(root_key.rstrip(os.sep) + os.sep)


def _is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == _MOUNT_POINT_TAG


def _encodable(name: str) -> bool:
    try:
        name.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def _has_git(path: str, dirs: Iterable[str], files: Iterable[str]) -> bool:
    if ".git" in files:  # Worktrees and submodules use a file
        return True
    return ".git" in dirs and os.path.isfile(os.path.join(path, ".git", "HEAD"))


def _is_component(evidence: list[Evidence], own_git: bool, folder: str,
                  parent: _Draft | None) -> _Draft | None:
    """Return the enclosing project this folder is merely a part of, if any."""
    if own_git or parent is None:
        return None
    mine = {e.ecosystem for e in evidence}
    for ancestor in parent.lineage():
        relative = os.path.relpath(folder, ancestor.path).lower().split(os.sep)
        if (ancestor.strength >= STRONG or ancestor.own_git) and \
                any(part in markers.SUPPORT_DIRS for part in relative):
            return ancestor
        covered: set[str] = set()
        for theirs in ancestor.evidence:
            if theirs.strength >= STRONG:
                covered |= {theirs.ecosystem} | markers.ABSORBS.get(theirs.ecosystem, frozenset())
                if theirs.framework in markers.NATIVE_SHELLS:
                    covered |= {"jvm", "swift", "ruby"}
                if theirs.ecosystem == "javascript" and relative[0] == "src-tauri":
                    covered.add("rust")
        if mine and mine <= covered:
            return ancestor
        if ancestor.own_git:
            break  # Beyond a repository boundary the folders are unrelated
    return None


def _walk(root: str, excludes: frozenset[str], options: ScanOptions, result: ScanResult,
          visited: set[str], drafts: list[_Draft], progress: Callable[[ScanProgress], None],
          cancelled: Callable[[], bool], force_root: bool = False) -> None:
    root = os.path.abspath(root)
    stack: list[tuple[str, str, _Draft | None]] = [(root, path_key(root), None)]
    is_root = True
    while stack:
        if cancelled():
            result.cancelled = True
            return
        path, key, parent = stack.pop()
        if key in visited:
            continue
        visited.add(key)
        result.folders += 1
        progress(ScanProgress(path, result.folders, len(drafts)))

        files: list[tuple[str, os.stat_result]] = []
        dirs: list[str] = []
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    try:
                        if not _encodable(entry.name) or _is_link(entry):
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode):
                            dirs.append(entry.name)
                        elif stat.S_ISREG(info.st_mode):
                            files.append((entry.name, info))
                    except OSError as error:
                        result.errors.append((entry.path, error.strerror or str(error)))
        except OSError as error:
            result.errors.append((path, error.strerror or str(error)))
            is_root = False
            continue
        if is_root:
            result.scanned_roots.append(key)

        names = [name for name, _ in files]
        if not is_root and ("pyvenv.cfg" in names or "conda-meta" in dirs):
            continue  # A Python environment under any name

        folder = Path(path)
        evidence = markers.detect(folder, names, dirs)
        for item in evidence:
            if item.markers == ["package.json"] and is_stray_package_json(folder / "package.json"):
                item.strength = WEAK
        own_git = _has_git(path, dirs, names)

        owner = parent
        if evidence or own_git or (is_root and force_root):
            whole = _is_component(evidence, own_git, path, parent)
            if whole is None or options.list_components:
                owner = _Draft(path, key, evidence, own_git, parent)
                drafts.append(owner)
            else:
                _inherit(whole, evidence)

        if owner:
            for name, info in files:
                extension = os.path.splitext(name)[1].lower()
                for draft in owner.lineage():
                    draft.size += info.st_size
                    draft.files += 1
                    draft.modified = max(draft.modified, info.st_mtime)
                    if extension in markers.LANGUAGE_BY_EXTENSION:
                        draft.extensions[markers.LANGUAGE_BY_EXTENSION[extension]] += 1

        for name in sorted(dirs, reverse=True):
            lowered = name.lower()
            if lowered.startswith(".") or lowered in excludes or lowered.endswith(".egg-info"):
                continue
            if lowered == "libraries" and folder.name.lower() == "arduino":
                continue  # Installed Arduino libraries, not the user's work
            stack.append((os.path.join(path, name), os.path.normcase(os.path.join(key, name)), owner))
        is_root = False


def _inherit(whole: _Draft, parts: list[Evidence]) -> None:
    """A solution file knows no framework; its project files do."""
    for part in parts:
        for own in whole.evidence:
            if own.ecosystem == part.ecosystem:
                own.framework = own.framework or part.framework
                own.part_language = own.part_language or part.language


def _finish(draft: _Draft) -> Project:
    evidence = draft.evidence

    def sources(item: Evidence) -> int:
        return sum(draft.extensions[language]
                   for language in markers.LANGUAGES_BY_ECOSYSTEM.get(item.ecosystem, ()))

    # Same-strength manifests side by side: the one with more source files is the main one.
    ranked = sorted(evidence, key=lambda e: (-e.strength, -sources(e)))
    main = ranked[0] if ranked else None
    common = draft.extensions.most_common(1)
    language = main.language if main else ""
    if not language:
        choices = markers.LANGUAGES_BY_ECOSYSTEM.get(main.ecosystem, ()) if main else ()
        best = max(choices, key=lambda c: draft.extensions[c], default="")
        if best and draft.extensions[best]:
            language = best
        elif not choices and common:
            language = common[0][0]
        elif main and main.part_language:
            language = main.part_language
        elif main and main.ecosystem == "jvm":
            language = "Java"

    if main:
        kind = main.kind
    else:
        kind = "Git repository" if draft.own_git else "Folder"
    found = [marker for item in ranked for marker in item.markers]
    if draft.own_git:
        found.append(".git")
    technologies = [item.kind for item in ranked[1:]]
    return Project(
        key=draft.key, path=draft.path,
        name=(main.name if main else "") or os.path.basename(draft.path) or draft.path,
        kind=kind, language=language, framework=main.framework if main else "",
        markers=list(dict.fromkeys(found)), technologies=technologies,
        last_modified=draft.modified or None, size_bytes=draft.size, file_count=draft.files,
        parent_key=draft.parent.key if draft.parent else "", last_scanned=time.time(),
    )


def _quiet(_: ScanProgress) -> None:
    pass


def scan(roots: Iterable[str], options: ScanOptions | None = None,
         progress: Callable[[ScanProgress], None] = _quiet,
         cancelled: Callable[[], bool] = lambda: False) -> ScanResult:
    """Find projects under ``roots``. Chosen folders are scanned even if their name is excluded."""
    options = options or ScanOptions()
    excludes = frozenset(name.strip().lower() for name in options.excludes if name.strip())
    result, visited, drafts = ScanResult(), set(), []
    # Outer folders first, so a chosen subfolder is seen in the context of its parent.
    for root in sorted({os.path.abspath(r) for r in roots}, key=lambda r: len(path_key(r))):
        if result.cancelled:
            break
        if path_key(root) in visited:
            result.scanned_roots.append(path_key(root))
            continue
        _walk(root, excludes, options, result, visited, drafts, progress, cancelled)
    result.projects = [_finish(draft) for draft in drafts]
    return result


def inspect_folder(path: str, options: ScanOptions | None = None,
                   cancelled: Callable[[], bool] = lambda: False) -> Project | None:
    """Describe one folder as a project even if it has no known marker."""
    options = options or ScanOptions()
    excludes = frozenset(name.strip().lower() for name in options.excludes if name.strip())
    result, drafts = ScanResult(), []
    _walk(path, excludes, options, result, set(), drafts, _quiet, cancelled, force_root=True)
    if result.cancelled or not drafts:
        return None
    return _finish(drafts[0])
