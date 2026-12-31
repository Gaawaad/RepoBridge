"""Drive the finished .exe like a user: scan, close, reopen, and look for the saved list.

The folder choice is planted in a ProjectSync 1.0.0 inventory, so this also proves the carry-over.

Usage: python packaging/check_exe.py dist/RepoBridge.exe screenshot.png
"""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import ImageGrab
from pywinauto import Desktop

from repobridge.database import Database
from repobridge.settings import Settings


def wait_for(check, what, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if result := check():
                return result
        except Exception:  # The window may still be building
            pass
        time.sleep(0.5)
    raise SystemExit(f"Timed out waiting for {what}")


def open_app(exe):
    # Without Git on PATH, like an app that was opened before Git was installed.
    environment = {**os.environ, "PATH": r"C:\Windows\System32;C:\Windows"}
    process = subprocess.Popen([exe], cwd=tempfile.gettempdir(), env=environment)
    window = Desktop(backend="uia").window(title="RepoBridge", control_type="Window")
    wait_for(lambda: window.exists() and window.is_visible(), "the window")
    return process, window


def check_connection(window):
    """A made-up token must be refused by the real GitHub: proof that the .exe can reach it securely."""
    window.child_window(title_re=r"\s*GitHub", control_type="CheckBox", found_index=0).click_input()
    window.child_window(title="Use a token…", control_type="Button").click_input()
    dialog = window.child_window(title="Connect with a token", control_type="Window")
    wait_for(lambda: dialog.exists(), "the token window")
    dialog.child_window(control_type="Edit", found_index=0).type_keys("not-a-real-token")
    dialog.child_window(title="Connect", control_type="Button").click_input()
    wait_for(lambda: window.child_window(title="GitHub did not accept this token.").exists(),
             "GitHub's answer")


def main():
    exe, screenshot = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    base = Path(tempfile.mkdtemp())
    os.environ["REPOBRIDGE_DATA_DIR"] = str(base / "data")
    (base / "data").mkdir()
    code = base / "Code"
    (code / "shop").mkdir(parents=True)
    (code / "shop/package.json").write_text('{"name": "shop", "dependencies": {"react": "19"}}')
    (code / "api").mkdir()
    (code / "api/pyproject.toml").write_text('[project]\nname = "orders-api"\ndependencies = ["fastapi"]')
    subprocess.run(["git", "init", "-q", str(code / "api")], check=True)
    old = Database(base / "data/projectsync.db")
    Settings(old).custom_folders = [str(code)]
    Settings(old).scan_folders = [str(code)]
    old.close()

    process, window = open_app(exe)
    database = Database(base / "data/repobridge.db")
    window.child_window(title="Scan Projects", control_type="Button", found_index=0).click_input()
    wait_for(lambda: any("Scan finished" in a.message for a in database.activity()), "the scan")
    found = {p.name: p for p in database.projects()}
    assert set(found) == {"shop", "orders-api"}, found
    assert found["shop"].framework == "React" and found["orders-api"].framework == "FastAPI"
    git = found["orders-api"].git
    assert git.is_repo and not git.error, git
    window.close()
    process.wait(30)

    process, window = open_app(exe)
    navigation = window.child_window(title_re=r"\s*All Projects", control_type="CheckBox", found_index=0)
    if not navigation.exists():
        navigation = window.child_window(title_re=r"\s*All Projects", control_type="Button", found_index=0)
    navigation.click_input()
    wait_for(lambda: window.child_window(title="orders-api", found_index=0).exists(), "the restored list")
    window.child_window(title="orders-api", found_index=0).click_input()
    time.sleep(1)
    ImageGrab.grab().save(screenshot)
    check_connection(window)
    window.child_window(title_re=r"\s*Synchronization", control_type="CheckBox", found_index=0).click_input()
    wait_for(lambda: window.child_window(title="No connected projects").exists(), "the synchronization page")
    window.child_window(title_re=r"\s*AI Assistant", control_type="CheckBox", found_index=0).click_input()
    wait_for(lambda: window.child_window(title="The assistant is off").exists(), "the assistant page")
    window.child_window(title_re=r"\s*Storage", control_type="CheckBox", found_index=0).click_input()
    window.child_window(title="Measure now", control_type="Button").click_input()
    wait_for(lambda: len(database.usage()) == 2, "the storage measurement")
    window.close()
    process.wait(30)
    database.close()
    print("The .exe scanned, saved, restarted, restored its list and reached GitHub")


if __name__ == "__main__":
    main()
