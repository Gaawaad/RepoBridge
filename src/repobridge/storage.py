"""Measure what a project takes up on disk: its own files, Git's history, and folders tools can recreate."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from .discovery.scanner import _is_link, is_inside
from .errors import Cancelled
from .models import Project

# Hidden folders that tools create. Others, such as .github, are part of the project.
HIDDEN_GENERATED = frozenset((
    ".venv", ".next", ".nuxt", ".output", ".svelte-kit", ".angular", ".expo", ".turbo", ".parcel-cache", ".cache",
    ".tox", ".nox", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".ipynb_checkpoints", ".gradle", ".pio", ".vs",
    ".terraform", ".dart_tool", ".godot", ".yarn", ".pnpm-store"))


@dataclass
class Usage:
    source: int = 0
    git: int = 0
    generated: int = 0
    folders: list[tuple[str, int]] = field(default_factory=list)  # Generated ones, largest first
    unreadable: int = 0
    measured: float = 0.0

    @property
    def total(self) -> int:
        return self.source + self.git + self.generated


def is_generated(name: str, excludes: frozenset[str]) -> bool:
    lowered = name.lower()
    return lowered in excludes or lowered in HIDDEN_GENERATED or lowered.endswith(".egg-info")


def _entries(path: str) -> tuple[list[tuple[str, int]], list[str], int]:
    """Files with sizes, folders, and how much could not be read. Links are left out."""
    files, folders, unreadable = [], [], 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if _is_link(entry):
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        folders.append(entry.name)
                    elif stat.S_ISREG(info.st_mode):
                        files.append((entry.name, info.st_size))
                except OSError:
                    unreadable += 1
    except OSError:
        unreadable += 1
    return files, folders, unreadable


def measure(path: str, excludes: Iterable[str], cancelled: Callable[[], bool] = lambda: False) -> Usage:
    usage, names = Usage(), frozenset(name.lower() for name in excludes)
    generated: dict[str, int] = {}
    stack = [(path, "source", "")]
    while stack:
        if cancelled():
            raise Cancelled("Cancelled")
        folder, kind, owner = stack.pop()
        files, folders, unreadable = _entries(folder)
        usage.unreadable += unreadable
        if kind == "source" and folder != path and any(name == "pyvenv.cfg" for name, _ in files):
            kind, owner = "generated", os.path.relpath(folder, path)
        size = sum(size for _, size in files)
        setattr(usage, kind, getattr(usage, kind) + size)
        if owner:
            generated[owner] = generated.get(owner, 0) + size
        for name in folders:
            full = os.path.join(folder, name)
            if kind != "source":
                stack.append((full, kind, owner))
            elif name.lower() == ".git":
                stack.append((full, "git", ""))
            elif is_generated(name, names):
                stack.append((full, "generated", os.path.relpath(full, path)))
            else:
                stack.append((full, "source", ""))
    usage.folders = sorted(((name, size) for name, size in generated.items() if size), key=lambda item: -item[1])[:50]
    return usage


def own_files(path: str, excludes: Iterable[str], cancelled: Callable[[], bool] = lambda: False
              ) -> Iterator[tuple[str, int]]:
    """Relative names and sizes of the project's own files."""
    names, stack = frozenset(name.lower() for name in excludes), [path]
    while stack:
        if cancelled():
            raise Cancelled("Cancelled")
        folder = stack.pop()
        files, folders, _ = _entries(folder)
        for name, size in files:
            yield os.path.relpath(os.path.join(folder, name), path).replace(os.sep, "/"), size
        stack += [os.path.join(folder, name) for name in folders
                  if name.lower() != ".git" and not is_generated(name, names)]


def outermost(projects: list[Project]) -> list[Project]:
    """Without projects that lie inside another one, so that nothing is counted twice."""
    keys = [p.key for p in projects]
    return [p for p in projects if not any(other != p.key and is_inside(p.key, other) for other in keys)]
