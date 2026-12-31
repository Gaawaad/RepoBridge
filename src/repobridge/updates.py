"""Look for a newer version on GitHub, download its installer, and start it.

Nothing here runs without the user: they ask for a check or turn on the daily one, and they agree to
every installation. The installer is only started if it matches the checksum GitHub publishes for it.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .errors import AppError, Cancelled

REPOSITORY = "Gaawaad/RepoBridge"
API = "https://api.github.com"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases/latest"
DAY = 24 * 3600
_DOWNLOADS = f"https://github.com/{REPOSITORY}/releases/download/"
_MAX_BYTES = 300 * 1024 * 1024
_TIMEOUT = 30


class UpdateError(AppError):
    pass


@dataclass(frozen=True)
class Release:
    version: str
    notes: str = ""
    installer_url: str = ""
    size: int = 0
    sha256: str = ""

    @property
    def is_newer(self) -> bool:
        return _numbers(self.version) > _numbers(__version__)


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def is_installed() -> bool:
    """Whether the Windows installer put this copy here, so that it can also replace it."""
    return sys.platform == "win32" and getattr(sys, "frozen", False) \
        and os.path.isfile(os.path.join(os.path.dirname(sys.executable), "unins000.exe"))


class _GitHubOnly(urllib.request.HTTPRedirectHandler):
    """Release files are served from GitHub's storage hosts. Nothing else is followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        host = parts.hostname or ""
        if parts.scheme != "https" or not (host in ("github.com", "api.github.com")
                                           or host.endswith(".githubusercontent.com")):
            raise UpdateError("The download was redirected to an unexpected address, so it was stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, accept: str):
    opener = urllib.request.build_opener(
        _GitHubOnly, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "RepoBridge"})
    return opener.open(request, timeout=_TIMEOUT)


def latest(api: str = API) -> Release | None:
    """The newest published version; None if there is none yet."""
    try:
        with _open(f"{api}/repos/{REPOSITORY}/releases/latest", "application/vnd.github+json") as answer:
            data = json.loads(answer.read(5_000_000))
        version = str(data["tag_name"]).removeprefix("v")
        if not re.fullmatch(r"\d{1,5}(\.\d{1,5}){1,3}", version):
            raise ValueError(version)
        installer = next((a for a in data["assets"] if a["name"] == f"RepoBridge-{version}-setup.exe"), {})
        return Release(version, str(data.get("body") or "")[:5000], str(installer.get("browser_download_url") or ""),
                       int(installer.get("size") or 0),
                       str(installer.get("digest") or "").removeprefix("sha256:").lower())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        if error.code in (403, 429):
            raise UpdateError("GitHub allows no more requests for now. Try again in an hour.") from None
        raise UpdateError(f"GitHub could not be asked for updates (error {error.code}).") from None
    except (OSError, urllib.error.URLError):
        raise UpdateError("GitHub could not be reached. Check your internet connection.") from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UpdateError("GitHub gave an answer about updates that RepoBridge does not understand.") from None


def download(release: Release, folder: Path, report: Callable[[str, int], None] = lambda _m, _p: None,
             cancelled: Callable[[], bool] = lambda: False, source: str = _DOWNLOADS) -> Path:
    """Fetch the installer and check it. A file that does not match is deleted."""
    if not release.installer_url.startswith(source) or not re.fullmatch(r"[0-9a-f]{64}", release.sha256) \
            or not 0 < release.size <= _MAX_BYTES:
        raise UpdateError(f"Version {release.version} has no installer that RepoBridge can check. "
                          "Get it from the releases page instead.")
    clean(folder)
    target = folder / f"RepoBridge-{release.version}-setup.exe"
    partial = target.with_suffix(".part")
    digest, received = hashlib.sha256(), 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with _open(release.installer_url, "application/octet-stream") as answer, partial.open("wb") as file:
            while block := answer.read(256 * 1024):
                if cancelled():
                    raise Cancelled("Cancelled")
                received += len(block)
                if received > release.size:
                    break
                digest.update(block)
                file.write(block)
                report(f"Downloading version {release.version}", received * 100 // release.size)
        if received != release.size or digest.hexdigest() != release.sha256:
            raise UpdateError("The downloaded installer is damaged or was changed, so it was deleted. Try again.")
        os.replace(partial, target)
    except OSError as error:  # Includes URLError
        raise UpdateError(f"The download failed: {getattr(error, 'reason', None) or error}") from None
    finally:
        partial.unlink(missing_ok=True)
    return target


def clean(folder: Path) -> None:
    """Remove installers of earlier updates."""
    for pattern in ("RepoBridge-*-setup.exe", "RepoBridge-*-setup.part"):
        for file in folder.glob(pattern):
            try:
                file.unlink()
            except OSError:
                pass  # Still in use; the next update tries again


def installer_command(installer: str | Path) -> list[str]:
    """Without questions, into the same folder; the installer then starts RepoBridge again."""
    return [str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"]


def start_installer(installer: str | Path) -> None:
    """The last thing RepoBridge does: the installer cannot replace files that are in use."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetDllDirectoryW(None)  # PyInstaller points it into its own folder
    # The variable keeps the new RepoBridge from taking itself for a part of this one.
    subprocess.Popen(installer_command(installer), env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
                     close_fds=True)
