"""Write the project list to a file."""

from __future__ import annotations

import csv
import io
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .errors import AppError
from .models import Project

COLUMNS = ("name", "path", "type", "language", "framework", "technologies", "status", "branch", "github", "remote",
           "last_modified", "size_bytes", "files", "favorite", "archived", "collections")


def _date(timestamp: float | None) -> str:
    try:
        return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds") if timestamp else ""
    except (OSError, OverflowError, ValueError):
        return ""


def rows(projects: list[Project], collections: dict[str, list[str]]) -> list[dict]:
    """``collections`` maps project keys to the names of their collections."""
    return [dict(zip(COLUMNS, (
        p.name, p.path, p.kind, p.language, p.framework, p.technologies, p.status.value, p.git.branch,
        p.git.github_slug, p.git.remote_url, _date(p.last_modified), p.size_bytes, p.file_count, p.favorite, p.archived,
        collections.get(p.key, [])), strict=True)) for p in projects]


def _cell(value) -> str | int:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return value
    text = ", ".join(value) if isinstance(value, list) else str(value)
    # Spreadsheets run cells that start like this as formulas, and names come from scanned folders.
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def render(projects: list[Project], collections: dict[str, list[str]], as_json: bool) -> bytes:
    data = rows(projects, collections)
    if as_json:
        document = {"application": f"RepoBridge {__version__}", "exported": _date(datetime.now().timestamp()),
                    "projects": data}
        return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8", "replace")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(COLUMNS)
    writer.writerows([_cell(value) for value in row.values()] for row in data)
    return output.getvalue().encode("utf-8-sig", "replace")  # The mark tells Excel that this is UTF-8


def export(projects: list[Project], collections: dict[str, list[str]], path: str) -> None:
    target = Path(path)
    scratch = target.with_name(target.name + ".part")
    try:
        try:
            scratch.write_bytes(render(projects, collections, target.suffix.lower() == ".json"))
            os.replace(scratch, target)
        finally:
            scratch.unlink(missing_ok=True)
    except OSError as error:
        raise AppError(f"{path} could not be written: {error.strerror or error}") from None
