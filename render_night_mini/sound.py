"""Play the finished-file "todung" and the soft shutdown chime.

Both sounds are bundled WAV assets played asynchronously through the platform's
usual command-line player (or winsound on Windows). ``RNM_DISABLE_SOUND`` makes
both no-ops for tests and automated runs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from . import package_dir

DISABLE_ENV = "RNM_DISABLE_SOUND"
_players: list[subprocess.Popen] = []
_players_lock = threading.Lock()


def sound_asset_path() -> Path:
    return package_dir() / "resources" / "todung.wav"


def shutdown_chime_asset_path() -> Path:
    return package_dir() / "resources" / "shutdown_chime.wav"


def is_sound_disabled() -> bool:
    return str(os.environ.get(DISABLE_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


def _prune_players() -> None:
    with _players_lock:
        alive = []
        for proc in _players:
            try:
                if proc.poll() is None:
                    alive.append(proc)
            except Exception:
                pass
        _players[:] = alive


def player_command(platform: str | None = None, asset: Path | None = None) -> list[str] | None:
    """Return the player argument list for this platform, or None."""

    name = platform or sys.platform
    path = str(asset or sound_asset_path())
    if name.startswith("win"):
        return None  # played through winsound
    if name == "darwin":
        exe = shutil.which("afplay") or ("/usr/bin/afplay" if os.path.exists("/usr/bin/afplay") else None)
        return [exe, path] if exe else None
    for candidate in ("pw-play", "paplay", "aplay", "ffplay"):
        exe = shutil.which(candidate)
        if not exe:
            continue
        if candidate == "ffplay":
            return [exe, "-nodisp", "-autoexit", "-loglevel", "quiet", path]
        if candidate == "aplay":
            return [exe, "-q", path]
        return [exe, path]
    return None


def _play_asset(path: Path) -> bool:
    """Start playing one bundled WAV without blocking the UI."""

    if is_sound_disabled():
        return False
    if not path.is_file():
        return False
    if sys.platform.startswith("win"):
        try:
            import winsound

            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return True
        except Exception:
            return False
    command = player_command(asset=path)
    if not command:
        return False
    _prune_players()
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            start_new_session=os.name != "nt",
        )
    except OSError:
        return False
    with _players_lock:
        _players.append(proc)
    return True


def play_todung() -> bool:
    """Start playing the finished-file sound without blocking the UI."""

    return _play_asset(sound_asset_path())


def play_shutdown_chime() -> bool:
    """Start playing the soft shutdown countdown chime without blocking the UI."""

    return _play_asset(shutdown_chime_asset_path())
