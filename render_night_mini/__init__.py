"""Render Night Mini: a small queue renderer for Blender files."""

from __future__ import annotations

import sys
from pathlib import Path

__version__ = "0.1.0a0"
APP_NAME = "Render Night Mini"


def package_dir() -> Path:
    """Folder that holds bundled resources and Blender helper scripts.

    In a PyInstaller/AppImage build the data files live under ``sys._MEIPASS``
    at ``render_night_mini/``; in a source checkout they sit next to this file.
    """

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "render_night_mini"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent
