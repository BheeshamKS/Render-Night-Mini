"""Shared helpers for integration tests that use the real Blender binary."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_SCRIPT = REPO_ROOT / "tests" / "blender_scripts" / "make_fixture.py"
BLENDER = shutil.which("blender") or "/usr/bin/blender"
HAS_BLENDER = bool(shutil.which("blender") and Path(BLENDER).exists())


def create_fixture(directory: Path | str, name: str = "clip.blend", timeout: float = 90, **overrides) -> Path:
    """Create a tiny .blend file and return its path."""

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    blend = directory / name
    spec = {
        "blend": str(blend),
        "media": "IMAGE",
        "format": "PNG",
        "out": "//renders/frame_",
        "start": 1,
        "end": 7,
        "step": 2,
        "resolution": [32, 24],
        "color": [0.2, 0.4, 0.8],
        "fps": 24,
    }
    spec.update(overrides)
    completed = subprocess.run(
        [BLENDER, "-b", "--python-exit-code", "1", "--python", str(FIXTURE_SCRIPT), "--", json.dumps(spec)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
    )
    output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    if completed.returncode != 0 or "FIXTURE_OK" not in output:
        tail = "\n".join(output.splitlines()[-25:])
        raise AssertionError(f"Fixture creation failed (rc={completed.returncode}):\n{tail}")
    return blend


def make_tone_wav(path: Path | str, freq: float = 440.0, seconds: float = 1.0, rate: int = 48000) -> Path:
    import math
    import struct
    import wave

    path = Path(path)
    count = int(rate * seconds)
    amplitude = 12000
    frames = bytearray()
    for index in range(count):
        sample = int(amplitude * math.sin(2 * math.pi * freq * index / rate))
        frames += struct.pack("<hh", sample, sample)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))
    return path


def pixel_at(path: Path | str, x: int = 16, y: int = 12) -> tuple[int, int, int]:
    with Image.open(path) as image:
        return image.convert("RGB").getpixel((x, y))


def png_names(directory: Path | str) -> list[str]:
    directory = Path(directory)
    if not directory.is_dir():
        return []
    return sorted(path.name for path in directory.glob("*.png"))


def clear_outputs(directory: Path | str) -> None:
    directory = Path(directory)
    if not directory.is_dir():
        return
    for pattern in ("frame_*.png", "frame_*.exr"):
        for path in directory.glob(pattern):
            try:
                path.unlink()
            except OSError:
                pass


def wait_until(app, predicate, timeout: float = 120.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(interval)
    app.processEvents()
    return bool(predicate())


def wait_for_log(app, window, needle: str, timeout: float = 120.0) -> str:
    if not wait_until(app, lambda: needle in window.log_output.toPlainText(), timeout=timeout):
        raise AssertionError(f"Log never contained {needle!r}:\n{window.log_output.toPlainText()}")
    return window.log_output.toPlainText()
