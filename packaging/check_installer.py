"""Install RepoBridge like a user, start it twice, update it, and uninstall it again.

Meant for a throwaway machine such as a GitHub runner: it changes the current user's installation.

Usage: python packaging/check_installer.py dist/RepoBridge-3.0.0-setup.exe screenshot.png
"""

import os
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

from check_exe import wait_for
from PIL import ImageGrab
from pywinauto import Desktop

from repobridge import autostart, updates
from repobridge.database import Database

APP = Path(os.environ["LOCALAPPDATA"]) / "Programs/RepoBridge"
SHORTCUT = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/RepoBridge.lnk"


def window_of_app():
    window = Desktop(backend="uia").window(title="RepoBridge", control_type="Window")
    wait_for(lambda: window.exists() and window.is_visible(), "the window")
    return window


def running():
    listed = subprocess.run(["tasklist", "/fi", "imagename eq RepoBridge.exe"], capture_output=True, text=True).stdout
    return "RepoBridge.exe" in listed


def close(window):
    window.close()
    wait_for(lambda: not running(), "the application to end")


def main():
    setup, screenshot = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    data = Path(tempfile.mkdtemp()) / "data"
    data.mkdir()
    os.environ["REPOBRIDGE_DATA_DIR"] = str(data)
    exe = APP / "RepoBridge.exe"

    subprocess.run(updates.installer_command(setup), check=True, timeout=300)
    assert exe.is_file() and (APP / "unins000.exe").is_file() and SHORTCUT.is_file()
    window = window_of_app()
    with Database(data / "repobridge.db") as database:
        database.set_setting("theme", "light")
        database.save_collection("Kept")

    # A second start must not open a second window
    assert subprocess.run([exe], timeout=60).returncode == 0
    windows = [w for w in Desktop(backend="uia").windows() if w.window_text() == "RepoBridge"]
    assert len(windows) == 1, windows
    close(window)

    # The way an update from within RepoBridge starts
    installed_at = exe.stat().st_ctime_ns, (APP / "_internal").stat().st_ctime_ns
    time.sleep(1)
    updates.start_installer(setup)
    wait_for(running, "the application after the update", 300)
    window = window_of_app()
    assert installed_at != (exe.stat().st_ctime_ns, (APP / "_internal").stat().st_ctime_ns)
    window.child_window(title_re=r"\s*Settings", control_type="CheckBox", found_index=0).click_input()
    wait_for(lambda: window.child_window(title="Check for updates", control_type="Button").exists(), "the settings")
    time.sleep(1)
    ImageGrab.grab().save(screenshot)
    close(window)

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, autostart._RUN) as key:
        winreg.SetValueEx(key, autostart.NAME, 0, winreg.REG_SZ, f'"{exe}"')
    subprocess.run([APP / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=120)
    wait_for(lambda: not exe.exists() and not SHORTCUT.exists(), "the removal")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, autostart._RUN) as key:
        names = [winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])]
    assert autostart.NAME not in names, names
    with Database(data / "repobridge.db") as database:
        assert [c.name for c in database.collections()] == ["Kept"]
    print("Installed, started once, updated, and uninstalled. The inventory was kept.")


if __name__ == "__main__":
    main()
