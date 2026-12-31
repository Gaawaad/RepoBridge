"""Write an approved suggestion into the project."""

from __future__ import annotations

import os
import time
from pathlib import Path, PurePosixPath

from ..errors import AppError
from ..models import Project


def destination(project: Project, name: str) -> Path:
    """A file inside the project. Never .git, never through a link to somewhere else."""
    clean = name.strip().replace("\\", "/")
    parts = PurePosixPath(clean).parts
    if not parts or clean.startswith("/") or ":" in clean or ".." in parts or clean.endswith("/") \
            or any(part.lower().rstrip(". ") == ".git" for part in parts):
        raise AppError("Enter a file name inside the project, such as docs/OVERVIEW.md.")
    root = Path(project.path)
    target = root.joinpath(*parts)
    if any(path.is_symlink() for path in (target, *target.parents) if root in path.parents) \
            or not target.parent.resolve().is_relative_to(root.resolve()):
        raise AppError(f"{name} leads through a link, so RepoBridge does not write it.")
    if target.is_dir():
        raise AppError(f"{name} is a folder.")
    return target


def current(project: Project, name: str) -> bytes | None:
    """Content now; None if there is no such file."""
    target = destination(project, name)
    try:
        return target.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise AppError(f"{name} could not be read: {error.strerror or error}") from None


def write(project: Project, name: str, text: str, before: bytes | None, backups: Path) -> str:
    """Save ``text``, if the file is still what the user saw. Returns where the old version was kept."""
    target = destination(project, name)
    if current(project, name) != before:
        raise AppError(f"{name} changed in the meantime. Nothing was written. Try again.")
    kept = ""
    try:
        if before is not None:
            backups.mkdir(parents=True, exist_ok=True)
            copy = backups / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000:03}-{target.name}"
            copy.write_bytes(before)
            kept = str(copy)
        target.parent.mkdir(parents=True, exist_ok=True)
        newline = b"\r\n" if before and b"\r\n" in before else b"\n"
        data = text.replace("\r\n", "\n").encode("utf-8").replace(b"\n", newline)
        scratch = target.with_name(f".{target.name}.repobridge")
        try:
            scratch.write_bytes(data)
            os.replace(scratch, target)
        finally:
            scratch.unlink(missing_ok=True)
    except OSError as error:
        raise AppError(f"{name} could not be written: {error.strerror or error}") from None
    return kept


def append_rules(before: bytes | None, rules: str) -> str:
    """The .gitignore with the new rules added at the end. Existing lines stay as they are."""
    text = (before or b"").decode("utf-8", "replace").replace("\r\n", "\n")
    present = {line.strip() for line in text.split("\n")}
    added = [line for line in rules.split("\n") if line.strip() and line.strip() not in present]
    if not any(not line.startswith("#") for line in added):
        raise AppError("Your .gitignore has all of these rules already.")
    if text and not text.endswith("\n"):
        text += "\n"
    return text + ("\n" if text else "") + "\n".join(added) + "\n"
