"""Application bootstrap."""

from __future__ import annotations

import sys

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from . import APP_NAME, __version__, package_dir
from .config import SettingsStore
from .engine import QueueEngine
from .ui import theme
from .ui.main_window import MainWindow


def load_fonts() -> None:
    """Register the bundled Inter fonts (source tree and frozen builds)."""

    fonts_dir = package_dir() / "resources" / "fonts"
    for path in sorted(fonts_dir.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))


def create_application(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("BheeshamKS")
    app.setApplicationVersion(__version__)
    load_fonts()
    app_font = QFont(theme.FONT_FAMILY)
    app_font.setPixelSize(theme.FONT_PIXEL_SIZE)
    app.setFont(app_font)
    try:
        app.setStyle("Fusion")
    except Exception:
        pass
    app.setStyleSheet(theme.stylesheet())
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
