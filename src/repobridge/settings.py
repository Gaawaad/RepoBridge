"""Typed access to the settings kept in the database."""

from __future__ import annotations

from .database import Database
from .discovery.scanner import DEFAULT_EXCLUDES, ScanOptions


class Settings:
    def __init__(self, database: Database):
        self._db = database

    @property
    def scan_folders(self) -> list[str]:
        return self._db.get_setting("scan_folders", [])

    @scan_folders.setter
    def scan_folders(self, folders: list[str]) -> None:
        self._db.set_setting("scan_folders", list(dict.fromkeys(folders)))

    @property
    def custom_folders(self) -> list[str]:
        """Folders the user added to the list, whether or not they are ticked."""
        return self._db.get_setting("custom_folders", [])

    @custom_folders.setter
    def custom_folders(self, folders: list[str]) -> None:
        self._db.set_setting("custom_folders", list(dict.fromkeys(folders)))

    @property
    def github_login(self) -> str:
        """Name of the connected account. The credential itself stays with Git."""
        return self._db.get_setting("github_login", "")

    @github_login.setter
    def github_login(self, login: str) -> None:
        self._db.set_setting("github_login", login)

    @property
    def clone_folder(self) -> str:
        """Where the last repository was cloned to."""
        return self._db.get_setting("clone_folder", "")

    @clone_folder.setter
    def clone_folder(self, folder: str) -> None:
        self._db.set_setting("clone_folder", folder)

    @property
    def ai_provider(self) -> str:
        """Empty while the assistant is off, which is the default."""
        return self._db.get_setting("ai_provider", "")

    @ai_provider.setter
    def ai_provider(self, provider: str) -> None:
        self._db.set_setting("ai_provider", provider)

    @property
    def ai_models(self) -> dict[str, str]:
        return self._db.get_setting("ai_models", {})

    @ai_models.setter
    def ai_models(self, models: dict[str, str]) -> None:
        self._db.set_setting("ai_models", models)

    @property
    def ollama_address(self) -> str:
        return self._db.get_setting("ollama_address", "")

    @ollama_address.setter
    def ollama_address(self, address: str) -> None:
        self._db.set_setting("ollama_address", address)

    @property
    def theme(self) -> str:
        """"dark", "light" or "system"."""
        return self._db.get_setting("theme", "dark")

    @theme.setter
    def theme(self, name: str) -> None:
        self._db.set_setting("theme", name)

    @property
    def tray(self) -> bool:
        """Whether closing the window leaves RepoBridge running in the notification area."""
        return self._db.get_setting("tray", False)

    @tray.setter
    def tray(self, value: bool) -> None:
        self._db.set_setting("tray", bool(value))

    @property
    def daily_update_check(self) -> bool:
        return self._db.get_setting("daily_update_check", False)

    @daily_update_check.setter
    def daily_update_check(self, value: bool) -> None:
        self._db.set_setting("daily_update_check", bool(value))

    @property
    def last_update_check(self) -> float:
        return self._db.get_setting("last_update_check", 0.0)

    @last_update_check.setter
    def last_update_check(self, timestamp: float) -> None:
        self._db.set_setting("last_update_check", timestamp)

    @property
    def excludes(self) -> list[str]:
        return self._db.get_setting("excludes", list(DEFAULT_EXCLUDES))

    @excludes.setter
    def excludes(self, names: list[str]) -> None:
        cleaned = [n.strip() for n in names if n.strip()]
        self._db.set_setting("excludes", list(dict.fromkeys(cleaned)))

    @property
    def list_components(self) -> bool:
        return self._db.get_setting("list_components", False)

    @list_components.setter
    def list_components(self, value: bool) -> None:
        self._db.set_setting("list_components", bool(value))

    def scan_options(self) -> ScanOptions:
        return ScanOptions(tuple(self.excludes), self.list_components)
