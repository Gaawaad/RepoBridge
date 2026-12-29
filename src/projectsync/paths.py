"""Where ProjectSync keeps its data, and which folders it suggests scanning."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    override = os.environ.get("PROJECTSYNC_DATA_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "ProjectSync"
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support/ProjectSync"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "projectsync"
    base.mkdir(parents=True, exist_ok=True)
    return base


def database_path() -> Path:
    return data_dir() / "projectsync.db"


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
