from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from projectsync.database import Database  # noqa: E402
from projectsync.inventory import Inventory  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path_factory, monkeypatch):
    """Keep the real inventory and the developer's Git settings out of every test."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("PROJECTSYNC_DATA_DIR", str(home / "data"))
    config = home / "gitconfig"
    config.write_text("[user]\n name = Test\n email = test@example.invalid\n"
                      "[init]\n defaultBranch = main\n[commit]\n gpgsign = false\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))


@pytest.fixture
def tree(tmp_path):
    """Create files from {"relative/path": "content"} and return the root."""
    root = tmp_path / "work"
    root.mkdir()

    def make(files: dict[str, str]) -> Path:
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return root

    return make


@pytest.fixture
def inventory(tmp_path):
    with Database(tmp_path / "inventory.db") as database:
        yield Inventory(database)


@pytest.fixture
def git():
    def run(folder: Path, *args: str) -> str:
        return subprocess.run(["git", "-C", str(folder), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    return run
