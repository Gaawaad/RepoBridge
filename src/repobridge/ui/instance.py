"""One running RepoBridge per inventory. Starting it again shows the window that is already there."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QTimer, Signal

MUTEX = "RepoBridgeIsRunning"  # packaging/installer.iss waits for it to disappear


class Instance(QObject):
    show_requested = Signal()

    def __init__(self, folder: Path):
        super().__init__()
        self._request = folder / "show.request"
        self._lock = QLockFile(str(folder / "running.lock"))
        self._lock.setStaleLockTime(0)  # Only a lock whose program is gone counts as stale
        self._mutex = None
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._look)

    def acquire(self) -> bool:
        """False if another RepoBridge has this inventory open."""
        if not self._lock.tryLock(200) and self._lock.error() == QLockFile.LockError.LockFailedError:
            return False
        self._request.unlink(missing_ok=True)
        self._timer.start()
        if sys.platform == "win32":
            import ctypes
            self._mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX)
        return True

    def ask_to_show(self) -> None:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # Let the other one come to the front
        self._request.touch()

    def _look(self) -> None:
        if self._request.exists():
            try:
                self._request.unlink()
            except OSError:
                return
            self.show_requested.emit()

    def release(self) -> None:
        self._timer.stop()
        self._lock.unlock()
        if self._mutex:
            import ctypes
            from ctypes import wintypes
            ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(self._mutex))
            self._mutex = None
