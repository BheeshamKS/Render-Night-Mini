"""Plain JSON storage in the OS app-data folder."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import HistoryEntry, RenderItem

APP_DIR_NAME = "render-night-mini"
SETTINGS_FILE = "settings.json"
PAUSED_FILE = "paused.json"
HISTORY_LIMIT = 50


def app_data_dir() -> Path:
    """Return the per-user data folder. ``RNM_DATA_DIR`` overrides it."""

    override = os.environ.get("RNM_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "RenderNightMini"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RenderNightMini"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP_DIR_NAME


def paused_state_path() -> Path:
    return app_data_dir() / PAUSED_FILE


def read_json(path: Path, default: Any) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON through a temporary file so a stop never leaves half a file."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


class SettingsStore:
    """Settings and queue history backed by one JSON file."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else app_data_dir() / SETTINGS_FILE
        self.data: dict[str, Any] = {
            "blender_path": None,
            "shutdown_when_done": False,
            "sound": False,
            "history": [],
        }
        self.load()

    def load(self) -> None:
        raw = read_json(self.path, {})
        if not isinstance(raw, dict):
            raw = {}
        blender_path = raw.get("blender_path")
        self.data = {
            "blender_path": blender_path if isinstance(blender_path, str) and blender_path else None,
            "shutdown_when_done": bool(raw.get("shutdown_when_done", False)),
            "sound": bool(raw.get("sound", False)),
            "history": raw.get("history", []) if isinstance(raw.get("history"), list) else [],
        }

    def save(self) -> None:
        write_json_atomic(self.path, self.data)

    @property
    def blender_path(self) -> str | None:
        return self.data.get("blender_path")

    @blender_path.setter
    def blender_path(self, value: str | None) -> None:
        self.data["blender_path"] = value or None

    @property
    def shutdown_when_done(self) -> bool:
        return bool(self.data.get("shutdown_when_done", False))

    @shutdown_when_done.setter
    def shutdown_when_done(self, value: bool) -> None:
        self.data["shutdown_when_done"] = bool(value)

    @property
    def sound(self) -> bool:
        return bool(self.data.get("sound", False))

    @sound.setter
    def sound(self, value: bool) -> None:
        self.data["sound"] = bool(value)

    def history_entries(self) -> list[HistoryEntry]:
        entries: list[HistoryEntry] = []
        for raw in self.data.get("history", []):
            try:
                entries.append(HistoryEntry.from_dict(raw))
            except (ValueError, TypeError):
                continue
        return entries[:HISTORY_LIMIT]

    def add_history(self, items: list[RenderItem], created_at: str | None = None) -> HistoryEntry:
        entry = HistoryEntry(
            created_at=created_at or datetime.now().astimezone().isoformat(timespec="seconds"),
            items=[item.copy() for item in items],
        )
        raw_history = [entry.to_dict(), *list(self.data.get("history", []))]
        self.data["history"] = raw_history[:HISTORY_LIMIT]
        self.save()
        return entry

    def clear_history(self) -> None:
        self.data["history"] = []
        self.save()
