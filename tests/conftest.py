from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from fake_github import TOKEN, FakeGitHub

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from repobridge.database import Database  # noqa: E402
from repobridge.github import Account, GitHubClient  # noqa: E402
from repobridge.inventory import Inventory  # noqa: E402
from repobridge.publishing import Approval, Destination, prepare  # noqa: E402
from repobridge.safety import Level  # noqa: E402

ACCOUNT = Account("me", TOKEN, 42)


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path_factory, monkeypatch):
    """Keep the real inventory and the developer's Git settings out of every test."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("REPOBRIDGE_DATA_DIR", str(home / "data"))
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


@pytest.fixture
def github(tmp_path):
    fake = FakeGitHub(tmp_path / "remote")
    yield fake
    fake.close()


@pytest.fixture
def work(tree, inventory, github, git):
    """A project in the inventory, with shortcuts to review and publish it."""

    class Work:
        root = tree({"p/requirements.txt": "flask\n", "p/app.py": "print('hi')\n",
                     "p/node_modules/x.js": "x", "p/.venv/y.py": "y"}) / "p"
        project = inventory.register(str(root))
        remote = github
        db = inventory.db

        def write(self, name, text, mode="w"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8", newline="\n")

        def git(self, *args):
            return git(self.root, *args)

        def commit_all(self, message="old"):
            self.git("add", "-A", "-f")
            self.git("commit", "-m", message)

        def prepare(self, **options):
            return prepare(inventory.db.project(self.project.key), **options)

        def approve(self, prepared, slug="me/demo", create=True, private=True, selected=None, **options):
            owner, name = slug.split("/")
            if selected is None:
                selected = {f.path for f in prepared.files if f.level is Level.OK}
            return Approval(Destination(owner, name, private, create), selected, "First version", **options)

        def publish(self, prepared=None, approval=None, **options):
            prepared = prepared or self.prepare()
            keys = {k: options.pop(k) for k in ("report", "cancelled") if k in options}
            return inventory.publish(prepared, approval or self.approve(prepared, **options), ACCOUNT,
                                     client=GitHubClient(TOKEN, github.base), url_for=github.url,
                                     protocol="http", **keys)

        def status(self):
            return inventory.db.project(self.project.key).status

    return Work()
