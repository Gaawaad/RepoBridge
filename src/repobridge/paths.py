"""Where RepoBridge keeps its data, and which folders it suggests scanning."""

from __future__ import annotations

import logging
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def _data_folder(name: str) -> Path:
    override = os.environ.get("REPOBRIDGE_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / name
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / name
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / name.lower()


def data_dir() -> Path:
    base = _data_folder("RepoBridge")
    base.mkdir(parents=True, exist_ok=True)
    return base


def database_path() -> Path:
    """Path of the inventory. Version 1.0.0 was called ProjectSync; its inventory is copied once."""
    path = data_dir() / "repobridge.db"
    old = _data_folder("ProjectSync") / "projectsync.db"
    if not path.exists() and old.is_file():
        _copy_database(old, path)
    return path


def _copy_database(source: Path, target: Path) -> None:
    """Copy through SQLite, so changes still in the write-ahead log are included."""
    partial = target.with_suffix(".partial")
    try:
        partial.unlink(missing_ok=True)
        with closing(sqlite3.connect(source)) as old, closing(sqlite3.connect(partial)) as new:
            old.backup(new)
        os.replace(partial, target)
    except (sqlite3.Error, OSError):
        # The old file stays where it is; starting empty is better than not starting.
        logging.exception("The ProjectSync inventory at %s could not be carried over", source)


def development_folders() -> list[str]:
    """Common development folders that exist on this computer."""
    home = Path.home()
    names = ("source/repos", "PycharmProjects", "PyCharmMiscProject", "IdeaProjects",
             "WebstormProjects", "CLionProjects", "RiderProjects", "AndroidStudioProjects",
             "StudioProjects", "Projects", "projects", "repos", "code", "dev", "git",
             "Development", "workspace", "GitHub", "go/src")
    found, seen = [], set()
    for name in names:
        path = home / name
        try:
            if path.is_dir() and (key := os.path.normcase(os.path.realpath(path))) not in seen:
                seen.add(key)
                found.append(str(path))
        except OSError:
            continue
    return found
