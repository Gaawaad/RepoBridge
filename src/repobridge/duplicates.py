"""Find projects that exist more than once. Only reads; what to do about them is up to the user."""

from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from . import git_ops, storage
from .discovery.scanner import is_inside
from .errors import AppError, Cancelled
from .models import Project

_IN_THE_CLOUD = 0x00400000 | 0x00001000  # Windows: reading such a file downloads it, as with OneDrive
COMPARE_LIMIT = 300 * 1024 * 1024  # Larger projects are compared by file names and sizes only


@dataclass
class DuplicateGroup:
    reason: str
    certain: bool
    keys: list[str]


def find(projects: list[Project], excludes: Iterable[str],
         report: Callable[[str, int], None] = lambda _m, _p: None,
         cancelled: Callable[[], bool] = lambda: False) -> list[DuplicateGroup]:
    """Strongest reason first. A weaker group is left out if a stronger one says the same."""
    present = [p for p in projects if not p.missing and os.path.isdir(p.path)]
    # Parts of one repository share its remote and history without being copies.
    whole = [p for p in present if p.git.is_repo
             and os.path.normcase(p.git.root) == os.path.normcase(p.path)]
    groups = [("Identical files", True, keys) for keys in _identical(present, excludes, report, cancelled)]

    remotes = defaultdict(list)
    for project in whole:
        if project.git.remote_url:
            remotes[(project.git.github_slug or project.git.remote_url).lower()].append(project)
    groups += [(f"Same repository: {found[0].git.github_slug or found[0].git.remote_url}", True, _keys(found))
               for found in remotes.values()]

    histories = defaultdict(list)
    for index, project in enumerate(whole):
        report(f"Comparing Git histories: {project.name}", index * 100 // len(whole))
        if project.git.has_commits:
            try:
                first = git_ops.run(project.path, "rev-list", "--max-parents=0", "HEAD", timeout=60,
                                    cancelled=cancelled)
            except Cancelled:
                raise
            except AppError:
                continue
            histories[first.split()[-1] if first.split() else project.key].append(project)
    groups += [("Same Git history", True, _keys(found)) for found in histories.values()]

    names = defaultdict(list)
    for project in present:
        names[(project.name.casefold(), project.kind)].append(project)
    groups += [("Same name and type, but different content", False, _keys(found)) for found in names.values()]

    result: list[DuplicateGroup] = []
    for reason, certain, keys in groups:
        keys = _separate(keys)
        if len(keys) > 1 and not any(set(keys) <= set(known.keys) for known in result):
            result.append(DuplicateGroup(reason, certain, keys))
    return result


def _keys(projects: list[Project]) -> list[str]:
    return [project.key for project in projects]


def _separate(keys: list[str]) -> list[str]:
    """A project inside another one is a part of it, not a copy."""
    return [key for key in keys if not any(other != key and is_inside(key, other) for other in keys)]


def _identical(projects: list[Project], excludes: Iterable[str], report, cancelled) -> list[list[str]]:
    candidates = defaultdict(list)
    for project in projects:
        if project.file_count:
            candidates[(project.file_count, project.size_bytes)].append(project)
    suspects = [p for found in candidates.values() if len(found) > 1 for p in found]
    prints = defaultdict(list)
    for index, project in enumerate(suspects):
        report(f"Comparing files: {project.name}", index * 100 // len(suspects))
        prints[_fingerprint(project, excludes, cancelled)].append(project)
    return [_keys(found) for found in prints.values()]


def _fingerprint(project: Project, excludes: Iterable[str], cancelled: Callable[[], bool]) -> str:
    files = sorted(storage.own_files(project.path, excludes, cancelled))
    total = hashlib.sha256()
    for name, size in files:
        total.update(f"{name}\0{size}\0".encode("utf-8", "surrogatepass"))
    if sum(size for _, size in files) > COMPARE_LIMIT:
        return total.hexdigest()
    for name, _ in files:
        if cancelled():
            raise Cancelled("Cancelled")
        try:
            path = os.path.join(project.path, name)
            if getattr(os.stat(path), "st_file_attributes", 0) & _IN_THE_CLOUD:
                return project.key
            with open(path, "rb") as handle:
                while block := handle.read(1024 * 1024):
                    total.update(block)
        except OSError:
            return project.key  # Unknown content equals nothing
    return total.hexdigest()
