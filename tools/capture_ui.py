#!/usr/bin/env python3
"""Capture Render Night Mini UI states offscreen with widget.grab().

Usage: python tools/capture_ui.py OUT_DIR [--scale 1.0]
Set QT_SCALE_FACTOR before the process starts to check other display scales.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("RNM_DRY_RUN_SHUTDOWN", "1")
os.environ.setdefault("RNM_DISABLE_STAY_AWAKE", "1")
os.environ.setdefault("RNM_DISABLE_SOUND", "1")
os.environ.setdefault("RNM_DISABLE_NOTIFICATIONS", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from render_night_mini.app import create_application  # noqa: E402
from render_night_mini.config import SettingsStore  # noqa: E402
from render_night_mini.models import FrameRange, RenderItem  # noqa: E402
from render_night_mini.ui.main_window import MainWindow  # noqa: E402

PROJECT = "/home/bheesham/Projects/Blender/Night_Queue"
FILES = [
    f"{PROJECT}/scene_01.blend",
    f"{PROJECT}/product_turntable_4k.blend",
    f"{PROJECT}/Character_Rig_WalkCycle.blend",
    f"{PROJECT}/Client_Work/2026-12-24_Night_Render/hero_shot_final_v12_logo_cleanup.blend",
    f"{PROJECT}/interior_archviz_wide.blend",
    f"{PROJECT}/logo_sting.blend",
    f"{PROJECT}/smoke_test.blend",
    f"{PROJECT}/fluid_sim_cache_bake.blend",
    f"{PROJECT}/vehicle_paint_studio.blend",
    f"{PROJECT}/title_sequence.blend",
]


def _pump(qapp: QApplication, rounds: int = 6) -> None:
    for _ in range(rounds):
        qapp.processEvents()


def _new_window(tmpdir: str, files: list[RenderItem], *, busy: bool = False, paused: bool = False) -> MainWindow:
    store = SettingsStore(Path(tmpdir) / "settings.json")
    window = MainWindow(store)
    window.set_blender_installations([{"path": "/usr/bin/blender", "version": "5.3.1"}])
    window.file_list.set_items(files)
    window.resize(420, 840)
    window.show()
    window.set_busy(busy, paused)
    return window


def _items(paths: list[str], **overrides) -> list[RenderItem]:
    items = []
    for index, path in enumerate(paths):
        item = RenderItem(path=path)
        for key, value in overrides.items():
            if key == "mode" and index == 0:
                item.mode = value
            elif key == "ranges" and index == 0:
                item.ranges = [FrameRange(*pair) for pair in value]
            elif key == "output_dir" and index == 0:
                item.output_dir = value
            elif key == "single_frame" and index == 0:
                item.single_frame = value
        items.append(item)
    return items


def capture_state(name: str, out_dir: Path, qapp: QApplication) -> None:
    with tempfile.TemporaryDirectory(prefix="rnm-ui-") as tmpdir:
        if name == "empty":
            window = _new_window(tmpdir, [])
        elif name == "one_file":
            window = _new_window(tmpdir, _items(FILES[:1]))
        elif name == "ten_files":
            items = _items(FILES[:10])
            items[3].output_dir = "/mnt/SSD_Storage/renders/hero_shot_final_v12"
            window = _new_window(tmpdir, items)
        elif name == "multiple_ranges":
            items = _items(FILES[:3])
            items[0].mode = "ranges"
            items[0].ranges = [FrameRange("1", "120"), FrameRange("200", "260"), FrameRange("300", "300")]
            items[1].mode = "range"
            items[1].ranges = [FrameRange("12", "48")]
            items[1].output_dir = "/mnt/SSD_Storage/renders/turntable"
            items[2].mode = "single"
            items[2].single_frame = "36"
            window = _new_window(tmpdir, items)
        elif name == "rendering":
            items = _items(FILES[:3])
            window = _new_window(tmpdir, items, busy=True)
            window.file_list.rows[0].set_state("done")
            window.file_list.rows[1].set_state("running")
            window.set_progress(0.42, 37)
            window.append_log("Found 1 Blender installation.", "muted")
            window.append_log("Added 3 files to the queue", "muted")
            window.append_log("Started queue with 3 files.", "info")
            window.append_log("Blender: scene_01.blend", "command")
            window.append_log("Finished product_turntable_4k.blend (240 frames).", "success")
            window.append_log("product_turntable_4k.blend: rendering frame 37", "info")
            window.log_toggle.click()
        elif name == "paused":
            items = _items(FILES[:3])
            window = _new_window(tmpdir, items, busy=True, paused=True)
            window.file_list.rows[0].set_state("done")
            window.set_progress(0.49, 21)
            window.append_log("Paused queue restored. Press Resume to continue, or Stop.", "warning")
            window.log_toggle.click()
        elif name == "shutdown":
            items = _items(FILES[:2])
            window = _new_window(tmpdir, items)
            window.file_list.rows[0].set_state("done")
            window.file_list.rows[1].set_state("done")
            window.set_progress(1.0, None)
            window.append_log("Queue finished: 2 files done.", "success")
            window.start_shutdown_countdown()
        else:
            raise ValueError(f"Unknown state: {name}")

        _pump(qapp)
        target = out_dir / f"{name}.png"
        pixmap = window.grab()
        pixmap.save(str(target), "PNG")
        ratio = pixmap.devicePixelRatio()
        print(f"{name}: {pixmap.width()}x{pixmap.height()} px (ratio {ratio:g}) -> {target}")
        window.cancel_shutdown_countdown(log=False) if name == "shutdown" else None
        window.close()
        window.deleteLater()
        _pump(qapp, 2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    qapp = create_application(["render-night-mini-capture"])
    qapp.setQuitOnLastWindowClosed(False)
    states = args.only or ["empty", "one_file", "ten_files", "multiple_ranges", "rendering", "paused", "shutdown"]
    for state in states:
        capture_state(state, args.out_dir, qapp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
