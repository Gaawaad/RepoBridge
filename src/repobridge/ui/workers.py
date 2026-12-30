"""Background threads. Each opens its own database connection."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal

from ..database import Database
from ..discovery import ScanProgress
from ..errors import AppError
from ..inventory import Inventory

UPDATE_INTERVAL = 0.08  # Seconds between progress signals, so the UI is never flooded


class Worker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, database_path: str, parent=None):
        super().__init__(parent)
        self._database_path = database_path
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            with Database(self._database_path) as database:
                result = self.work(Inventory(database))
        except AppError as error:
            self.failed.emit(str(error))
        except Exception as error:
            logging.exception("Background task failed")
            self.failed.emit(f"Unexpected problem: {error}. Details are in the log file.")
        else:
            self.completed.emit(result)

    def work(self, inventory: Inventory) -> Any:
        raise NotImplementedError


class ScanWorker(Worker):
    walking = Signal(str, int, int)  # current folder, folders read, projects found
    checking_git = Signal(int, int)  # done, total

    def __init__(self, database_path: str, folders: list[str], parent=None):
        super().__init__(database_path, parent)
        self._folders = folders
        self._last = 0.0

    def work(self, inventory: Inventory) -> Any:
        return inventory.scan(self._folders, self._on_walk, self.checking_git.emit, self._cancel.is_set)

    def _on_walk(self, progress: ScanProgress) -> None:
        now = time.monotonic()
        if now - self._last >= UPDATE_INTERVAL:
            self._last = now
            self.walking.emit(progress.current, progress.folders, progress.found)


class ActionWorker(Worker):
    """Run one inventory call, such as register or refresh."""

    def __init__(self, database_path: str, action: Callable[[Inventory, Callable[[], bool]], Any],
                 parent=None):
        super().__init__(database_path, parent)
        self._action = action

    def work(self, inventory: Inventory) -> Any:
        return self._action(inventory, self._cancel.is_set)


class TaskWorker(ActionWorker):
    """An action that also reports a message and a percentage, -1 when unknown."""

    progressed = Signal(str, int)

    def __init__(self, database_path: str, action: Callable, parent=None):
        super().__init__(database_path, action, parent)
        self._last: tuple[float, str] = (0.0, "")

    def work(self, inventory: Inventory) -> Any:
        return self._action(inventory, self._report, self._cancel.is_set)

    def _report(self, message: str, percent: int) -> None:
        now = time.monotonic()
        topic = message.split(":")[0].split("(")[0]
        if topic != self._last[1] or now - self._last[0] >= UPDATE_INTERVAL:
            self._last = (now, topic)
            self.progressed.emit(message, percent)
