"""Decide when a project is synchronized. Pure functions; the UI supplies the clock."""

from __future__ import annotations

import os

from .models import SyncRule

QUIET_SECONDS = 120  # Automatic mode waits until files have been left alone this long
REMOTE_SECONDS = 15 * 60  # Automatic mode asks GitHub this often
RETRY_SECONDS = 30 * 60  # After a problem, unless the project changes first

INTERVALS = ((15, "Every 15 minutes"), (30, "Every 30 minutes"), (60, "Every hour"), (180, "Every 3 hours"),
             (1440, "Every day"))


def interval_text(minutes: int) -> str:
    return dict(INTERVALS).get(minutes, f"Every {minutes} minutes")


def is_due(rule: SyncRule, now: float, changed_at: float | None = None) -> bool:
    """``changed_at`` is the date of the newest pending local change, None if there is none."""
    if rule.mode == "manual":
        return False
    elapsed = now - rule.last_run
    if elapsed < 0:
        return True  # The clock was set back
    if rule.mode == "scheduled":
        return elapsed >= rule.interval_minutes * 60
    waited = changed_at is not None and now - changed_at >= QUIET_SECONDS
    if rule.failing:
        return elapsed >= RETRY_SECONDS or (waited and changed_at > rule.last_run)
    return waited or elapsed >= REMOTE_SECONDS


def newest_change(root: str, paths: list[str]) -> float | None:
    """When the newest of these files was touched. A deleted file counts by its folder."""
    newest = None
    for path in paths:
        full = os.path.join(root, path)
        while full and not os.path.lexists(full):
            full = os.path.dirname(full)
        try:
            stamp = os.lstat(full).st_mtime
        except OSError:
            continue
        newest = stamp if newest is None else max(newest, stamp)
    return newest
