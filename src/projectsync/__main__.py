"""Start the desktop application."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, paths
from .database import Database, DatabaseError
from .ui import theme
from .ui.main_window import MainWindow


def _log_crash(kind, value, trace) -> None:
    logging.critical("Unhandled error", exc_info=(kind, value, trace))
    sys.__excepthook__(kind, value, trace) if sys.stderr else None


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("ProjectSync")
    app.setApplicationVersion(__version__)
    theme.apply(app)
    try:
        folder = paths.data_dir()
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(folder / "projectsync.log", maxBytes=500_000, backupCount=1,
                                          encoding="utf-8")])
        sys.excepthook = _log_crash
        database = Database(paths.database_path())
    except (DatabaseError, OSError) as error:
        QMessageBox.critical(None, "ProjectSync cannot start", str(error))
        return 1
    window = MainWindow(database)
    window.show()
    code = app.exec()
    database.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
