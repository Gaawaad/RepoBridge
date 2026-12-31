"""Start the desktop application."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, autostart, paths, updates
from .database import Database, DatabaseError
from .settings import Settings
from .ui import theme
from .ui.instance import Instance
from .ui.main_window import MainWindow


def _log_crash(kind, value, trace) -> None:
    logging.critical("Unhandled error", exc_info=(kind, value, trace))
    sys.__excepthook__(kind, value, trace) if sys.stderr else None


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("RepoBridge")
    app.setApplicationVersion(__version__)
    theme.apply(app)
    try:
        folder = paths.data_dir()
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(folder / "repobridge.log", maxBytes=500_000, backupCount=1,
                                          encoding="utf-8")])
        sys.excepthook = _log_crash
        instance = Instance(folder)
        if not instance.acquire():
            instance.ask_to_show()
            return 0
        database = Database(paths.database_path())
    except (DatabaseError, OSError) as error:
        QMessageBox.critical(None, "RepoBridge cannot start", str(error))
        return 1
    theme.apply(app, Settings(database).theme)
    window = MainWindow(database)
    instance.show_requested.connect(window.bring_up)
    window.start(autostart.BACKGROUND in sys.argv[1:])
    code = app.exec()
    installer = window.installer
    database.close()
    instance.release()
    if installer:
        try:
            updates.start_installer(installer)
        except OSError:
            logging.exception("The update could not be started")
    return code


if __name__ == "__main__":
    sys.exit(main())
