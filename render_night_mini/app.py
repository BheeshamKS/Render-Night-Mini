"""Application bootstrap."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from . import APP_NAME, __version__
from .config import SettingsStore
from .engine import QueueEngine
from .ui.main_window import MainWindow
from .ui.theme import stylesheet


def create_application(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("BheeshamKS")
    app.setApplicationVersion(__version__)
    try:
        app.setStyle("Fusion")
    except Exception:
        pass
    app.setStyleSheet(stylesheet())
    return app


def main(argv: list[str] | None = None) -> int:
    app = create_application(argv)
    store = SettingsStore()
    window = MainWindow(store)
    engine = QueueEngine(store)
    window.attach_engine(engine)
    window.start_blender_scan()
    window.show()
    return app.exec()
