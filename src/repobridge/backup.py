"""Settings, favorites, archive, hidden projects and collections in one readable file.

Left out on purpose: API keys and the GitHub sign-in, which RepoBridge does not store itself, and the
approvals for unattended synchronization, which have to be given on each computer.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__
from .ai.providers import PROVIDERS, valid_address
from .discovery.scanner import path_key
from .errors import AppError, Cancelled

if TYPE_CHECKING:
    from .inventory import Inventory

FORMAT = 1
_MAX_BYTES = 50_000_000


class BackupError(AppError):
    pass


def _text(value) -> bool:
    return isinstance(value, str) and len(value) < 5000 and "\0" not in value


def _texts(value) -> bool:
    return isinstance(value, list) and all(map(_text, value))


# What is saved, and what a value has to look like to be taken back
_SETTINGS: dict[str, Callable[[object], bool]] = {
    "scan_folders": _texts, "custom_folders": _texts, "excludes": _texts, "clone_folder": _text,
    "list_components": lambda v: isinstance(v, bool),
    "theme": lambda v: v in ("dark", "light", "system"),
    "tray": lambda v: isinstance(v, bool),
    "daily_update_check": lambda v: isinstance(v, bool),
    "ai_provider": lambda v: v == "" or v in PROVIDERS,
    "ai_models": lambda v: isinstance(v, dict) and all(k in PROVIDERS and _text(m) for k, m in v.items()),
    "ollama_address": lambda v: v == "" or _text(v) and valid_address(v),
}


@dataclass
class Backup:
    created: str
    settings: dict
    projects: list[dict]
    collections: list[dict]


@dataclass
class Restored:
    projects: int = 0
    skipped: int = 0  # Their folders are not on this computer


def save(inventory: Inventory, path: str | Path) -> None:
    db = inventory.db
    settings = {name: value for name in _SETTINGS if (value := db.get_setting(name)) is not None}
    everything = db.projects() + db.projects(ignored=True)
    paths = {p.key: p.path for p in everything}
    data = {
        "application": "RepoBridge", "version": __version__, "format": FORMAT,
        "created": datetime.now(UTC).isoformat(timespec="seconds"), "settings": settings,
        "projects": [{"path": p.path, "favorite": p.favorite, "archived": p.archived, "hidden": p.ignored,
                      "manual": p.source == "manual"} for p in everything],
        "collections": [{"name": c.name, "projects": sorted(paths[key] for key in c.keys if key in paths)}
                        for c in db.collections()]}
    target = Path(path)
    partial = target.with_name(target.name + ".part")
    try:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            partial.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
                               errors="replace")
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
    except OSError as error:
        raise BackupError(f"{path} could not be written: {error.strerror or error}") from None


def load(path: str | Path) -> Backup:
    """Read and check a backup. Nothing is changed yet."""
    try:
        if os.path.getsize(path) > _MAX_BYTES:
            raise ValueError
        data = json.loads(Path(path).read_text("utf-8-sig"))
        if data["application"] != "RepoBridge" or not isinstance(data["format"], int):
            raise ValueError
        if data["format"] > FORMAT:
            raise BackupError("This backup was made by a newer version of RepoBridge. Update RepoBridge first.")
        settings = {name: data["settings"][name] for name in _SETTINGS if name in data["settings"]}
        projects, collections = data["projects"], data["collections"]
        valid = all(_SETTINGS[name](value) for name, value in settings.items()) \
            and all(_text(p["path"]) and (os.path.isabs(p["path"]) or p["path"][1:2] in (":", "\\"))
                    and all(isinstance(p[flag], bool) for flag in ("favorite", "archived", "hidden", "manual"))
                    for p in projects) \
            and all(_text(c["name"]) and c["name"].strip() and _texts(c["projects"]) for c in collections)
        if not valid:
            raise ValueError
        return Backup(str(data["created"])[:40], settings, projects, collections)
    except OSError as error:
        raise BackupError(f"{path} could not be read: {error.strerror or error}") from None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise BackupError("This file is not a RepoBridge backup, or it is damaged. Nothing was changed.") from None


def restore(inventory: Inventory, backup: Backup, report: Callable[[str, int], None] = lambda _m, _p: None,
            cancelled: Callable[[], bool] = lambda: False) -> Restored:
    """Apply a backup in one step. What it does not mention stays as it is."""
    db, result = inventory.db, Restored()
    found, marks = [], {}
    for index, entry in enumerate(backup.projects):
        if cancelled():
            raise Cancelled("Cancelled")
        report("Looking for the projects", index * 100 // len(backup.projects))
        path = entry["path"]
        if path.startswith(("\\\\", "//")):  # Looking would sign in to a server that the file names
            result.skipped += 1
            continue
        project = db.project(path_key(path))
        if project is None and os.path.isabs(path) and os.path.isdir(path):
            project = inventory.examine(path, cancelled)
            project.source = "manual" if entry["manual"] else "scan"
            found.append(project)
        if project is None:
            result.skipped += 1
        else:
            result.projects += 1
            marks[project.key] = entry
    with db.transaction():
        for name, value in backup.settings.items():
            db.set_setting(name, value)
        for project in found:
            db.upsert(project)
        for key, entry in marks.items():
            db.set_favorite(key, entry["favorite"])
            db.set_archived(key, entry["archived"])
            db.set_ignored(key, entry["hidden"])
        known = {c.name.casefold(): c.id for c in db.collections()}
        for collection in backup.collections:
            name = " ".join(collection["name"].split())[:60]
            number = known.get(name.casefold()) or db.save_collection(name)
            known[name.casefold()] = number
            for path in collection["projects"]:
                if not path.startswith(("\\\\", "//")) and (key := path_key(path)) in marks:
                    db.set_in_collection(number, key, True)
        db.log(f"Restored a backup from {backup.created[:10]}")
    return result
