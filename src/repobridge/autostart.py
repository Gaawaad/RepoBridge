"""Start RepoBridge when the user signs in to the computer. Off until the user turns it on.

Only places that belong to the user are written, so no administrator rights are needed.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from .errors import AppError

BACKGROUND = "--background"  # Start without a window in the way
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NAME = "RepoBridge"  # Also in packaging/installer.iss, which removes the entry
_MAC_ID = "io.github.gaawaad.repobridge"


def command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, BACKGROUND]
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")  # No console window
    return [str(windowless if windowless.is_file() else python), "-m", "repobridge", BACKGROUND]


def _file() -> Path:
    if sys.platform == "darwin":
        return Path.home() / f"Library/LaunchAgents/{_MAC_ID}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart/repobridge.desktop"


def _content() -> bytes:
    if sys.platform == "darwin":
        return plistlib.dumps({"Label": _MAC_ID, "ProgramArguments": command(), "RunAtLoad": True})
    quoted = " ".join('"' + "".join("\\" + c if c in '"`$\\' else c for c in part).replace("%", "%%") + '"'
                      for part in command())
    return f"[Desktop Entry]\nType=Application\nName=RepoBridge\nExec={quoted}\nTerminal=false\n".encode()


def enabled() -> bool:
    """Whether this very copy of RepoBridge will be started."""
    if sys.platform != "win32":
        try:
            return _file().read_bytes() == _content()
        except OSError:
            return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as key:
            if winreg.QueryValueEx(key, NAME)[0] != subprocess.list2cmdline(command()):
                return False
    except OSError:
        return False
    try:  # Task Manager keeps its own switch, which wins
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED) as key:
            state = winreg.QueryValueEx(key, NAME)[0]
            return not (isinstance(state, bytes) and state and state[0] & 1)
    except OSError:
        return True


def set_enabled(on: bool) -> None:
    try:
        if sys.platform == "win32":
            _set_windows(on)
        elif on:
            _file().parent.mkdir(parents=True, exist_ok=True)
            _file().write_bytes(_content())
        else:
            _file().unlink(missing_ok=True)
    except OSError as error:
        raise AppError(f"The startup setting could not be changed: {error.strerror or error}") from None


def _set_windows(on: bool) -> None:
    import winreg

    def forget(path: str) -> None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, NAME)
        except FileNotFoundError:
            pass

    forget(_APPROVED)  # An earlier "disabled" in Task Manager would otherwise win
    if on:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN) as key:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command()))
    else:
        forget(_RUN)
