"""Shared pytest fixtures. All Qt tests run offscreen."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Never shut down, block sleep, notify or play sound on the developer's machine in tests.
os.environ.setdefault("RNM_DRY_RUN_SHUTDOWN", "1")
os.environ.setdefault("RNM_DISABLE_STAY_AWAKE", "1")
os.environ.setdefault("RNM_DISABLE_SOUND", "1")
os.environ.setdefault("RNM_DISABLE_NOTIFICATIONS", "1")

import pytest

from PySide6.QtWidgets import QApplication

from render_night_mini.app import create_application
from render_night_mini.config import SettingsStore
from render_night_mini.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = create_application(["render-night-mini-tests"])
    yield app


@pytest.fixture
def store(tmp_path) -> SettingsStore:
    return SettingsStore(tmp_path / "settings.json")


@pytest.fixture
def window(qapp, store):
    win = MainWindow(store)
    win.show()
    qapp.processEvents()
    yield win
    win.close()
    win.deleteLater()
    qapp.processEvents()
