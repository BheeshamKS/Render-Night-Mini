from __future__ import annotations

import json
import subprocess
import time

import pytest
from PySide6.QtCore import QObject, Slot

from render_night_mini.config import PAUSED_FILE
from render_night_mini.engine import STATE_IDLE, STATE_PAUSED, STATE_RUNNING, QueueEngine
from render_night_mini.models import FrameRange, RenderItem
from render_night_mini.ui.main_window import MainWindow

from .blender_support import (
    BLENDER,
    HAS_BLENDER,
    create_fixture,
    pixel_at,
    png_names,
    wait_for_log,
    wait_until,
)

pytestmark = pytest.mark.skipif(not HAS_BLENDER, reason="Blender is not installed")

EXPECTED_COLOR = (124, 170, 231)


@pytest.fixture(scope="module")
def pause_blend(tmp_path_factory):
    # A small, low-sample clip whose frames take long enough to interrupt reliably.
    directory = tmp_path_factory.mktemp("pause_fixture")
    return create_fixture(
        directory,
        "slow.blend",
        start=1,
        end=13,
        step=2,
        resolution=[320, 240],
        taa_samples=32,
        color=[0.2, 0.4, 0.8],
    )


class FrameAction(QObject):
    """Runs pause() or stop() on the engine when a chosen frame starts."""

    def __init__(self, engine: QueueEngine, frame: int, action: str):
        super().__init__()
        self.engine = engine
        self.frame = frame
        self.action = action
        self.triggered = False
        self.fired_at: float | None = None

    @Slot(float, object)
    def on_progress(self, _fraction: float, frame: object) -> None:
        if self.triggered or frame != self.frame or self.engine.state != STATE_RUNNING:
            return
        self.triggered = True
        self.fired_at = time.time()
        getattr(self.engine, self.action)()


def _attach(window: MainWindow, engine: QueueEngine, action: FrameAction | None = None) -> None:
    window.attach_engine(engine)
    window.set_blender_installations([{"path": BLENDER, "version": "test"}])
    if action is not None:
        engine.progress_changed.connect(action.on_progress)


def _mtime_ns(path) -> int:
    return path.stat().st_mtime_ns


def _processes_matching(token: str) -> list[str]:
    try:
        completed = subprocess.run(["pgrep", "-af", token], capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        return []
    lines = []
    for line in completed.stdout.splitlines():
        if "pgrep" in line or "pytest" in line:
            continue
        if line.strip():
            lines.append(line)
    return lines


def _read_paused(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_pause_kills_blender_and_resume_rerenders_cancelled_frame(window, store, tmp_path, qapp, pause_blend):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out"
    engine = QueueEngine(store, paused_path)
    action = FrameAction(engine, 5, "pause")
    _attach(window, engine, action)
    item = RenderItem(str(pause_blend), mode="default", output_dir=str(out_dir))
    window.file_list.set_items([item])
    qapp.processEvents()

    window.render_button.click()
    assert wait_until(qapp, lambda: engine.state == STATE_PAUSED, timeout=90), window.log_output.toPlainText()
    assert action.triggered, "Pause was never requested at frame 5"
    assert wait_until(qapp, lambda: window.render_button.text() == "Resume", timeout=5)

    paused = _read_paused(paused_path)
    job = paused["jobs"][0]
    job_id = job["job_id"]
    assert paused["paused_frame"] == 5
    assert paused["blender_path"] == BLENDER
    assert job["status"] == "pending"
    completed = {tuple(pair) for pair in job["completed"]}
    assert completed == {(0, 0), (0, 1)}
    assert (0, 2) not in completed  # frame 5 was cancelled, not counted as done

    # The cancelled frame was never written; earlier frames exist and are valid.
    assert not (out_dir / "frame_0005.png").exists()
    assert not (out_dir / "frame_0007.png").exists()
    assert png_names(out_dir) == ["frame_0001.png", "frame_0003.png"]
    assert pixel_at(out_dir / "frame_0001.png", 160, 120) == EXPECTED_COLOR
    before_1 = _mtime_ns(out_dir / "frame_0001.png")
    before_3 = _mtime_ns(out_dir / "frame_0003.png")

    # Blender and its children are gone (the job id is in Blender's argv).
    assert wait_until(qapp, lambda: not _processes_matching(job_id), timeout=5), _processes_matching(job_id)

    log = wait_for_log(qapp, window, "Paused at frame 5", timeout=5)
    assert "Paused at frame 5" in log
    assert window.pause_button.isEnabled() is False
    assert window.stop_button.isEnabled() is True
    assert window.render_button.isEnabled() is True
    assert window.add_files_button.isEnabled() is False
    assert window.file_list._container.isEnabled() is False  # locked while paused

    resume_time = time.time()
    window.render_button.click()
    log = wait_for_log(qapp, window, "Queue finished: 1 file done.", timeout=90)
    assert "Resuming queue: 1 file left." in log
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=5)

    all_frames = (1, 3, 5, 7, 9, 11, 13)
    assert png_names(out_dir) == [f"frame_{frame:04d}.png" for frame in all_frames]
    for frame in all_frames:
        assert pixel_at(out_dir / f"frame_{frame:04d}.png", 160, 120) == EXPECTED_COLOR
    # Completed frames were skipped; the cancelled frame was rendered after Resume.
    assert _mtime_ns(out_dir / "frame_0001.png") == before_1
    assert _mtime_ns(out_dir / "frame_0003.png") == before_3
    assert (out_dir / "frame_0005.png").stat().st_mtime > resume_time
    assert not paused_path.exists()
    assert window.render_button.text() == "Render"
    assert window.render_button.isEnabled() is True
    assert window.progress_bar.value() == 1000
    assert window.file_list.rows[0].property("state") == "done"


def test_pause_survives_app_close_and_resume_across_multiple_ranges(store, tmp_path, qapp, pause_blend):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out_ranges"
    blend = pause_blend

    engine1 = QueueEngine(store, paused_path)
    win1 = MainWindow(store)
    win1.show()
    qapp.processEvents()
    action = FrameAction(engine1, 11, "pause")
    _attach(win1, engine1, action)
    item = RenderItem(
        str(blend),
        mode="ranges",
        ranges=[FrameRange("1", "5"), FrameRange("9", "13")],
        output_dir=str(out_dir),
    )
    win1.file_list.set_items([item])
    qapp.processEvents()
    win1.render_button.click()
    assert wait_until(qapp, lambda: engine1.state == STATE_PAUSED, timeout=90), win1.log_output.toPlainText()
    assert action.triggered
    wait_for_log(qapp, win1, "Paused at frame 11", timeout=5)

    paused = _read_paused(paused_path)
    job = paused["jobs"][0]
    job_id = job["job_id"]
    assert paused["paused_frame"] == 11
    completed = {tuple(pair) for pair in job["completed"]}
    # Range 1 (1,3,5) finished, then frame 9; frame 11 was cancelled.
    assert completed == {(0, 0), (0, 1), (0, 2), (1, 0)}
    assert png_names(out_dir) == ["frame_0001.png", "frame_0003.png", "frame_0005.png", "frame_0009.png"]
    assert not (out_dir / "frame_0011.png").exists()
    assert not (out_dir / "frame_0013.png").exists()
    before = {frame: _mtime_ns(out_dir / f"frame_{frame:04d}.png") for frame in (1, 3, 5, 9)}

    # Closing the app must leave the paused position on disk.
    win1.close()
    qapp.processEvents()
    assert paused_path.exists()
    assert win1.engine.state == STATE_PAUSED
    assert wait_until(qapp, lambda: not _processes_matching(job_id), timeout=5)

    # A fresh window + engine (like a new app launch) restores the paused queue.
    engine2 = QueueEngine(store, paused_path)
    win2 = MainWindow(store)
    win2.attach_engine(engine2)
    win2.show()
    qapp.processEvents()
    try:
        assert engine2.state == STATE_PAUSED
        assert win2.render_button.text() == "Resume"
        assert win2.selected_blender_path() == BLENDER
        restored = win2.file_list.items()
        assert len(restored) == 1
        assert restored[0].id == item.id
        assert restored[0].mode == "ranges"
        assert [(r.start, r.end) for r in restored[0].ranges] == [("1", "5"), ("9", "13")]
        assert restored[0].output_dir == str(out_dir)
        assert win2.pause_button.isEnabled() is False
        assert win2.stop_button.isEnabled() is True
        assert win2.add_files_button.isEnabled() is False
        assert win2.file_list._container.isEnabled() is False

        resume_time = time.time()
        win2.render_button.click()
        log = wait_for_log(qapp, win2, "Queue finished: 1 file done.", timeout=90)
        assert "Resuming queue: 1 file left." in log
        assert wait_until(qapp, lambda: engine2.state == STATE_IDLE, timeout=5)
    finally:
        win2.close()
        win2.deleteLater()
        qapp.processEvents()

    assert png_names(out_dir) == [
        "frame_0001.png",
        "frame_0003.png",
        "frame_0005.png",
        "frame_0009.png",
        "frame_0011.png",
        "frame_0013.png",
    ]
    for frame in (1, 3, 5, 9, 11, 13):
        assert pixel_at(out_dir / f"frame_{frame:04d}.png", 160, 120) == EXPECTED_COLOR
    for frame, old_mtime in before.items():
        assert _mtime_ns(out_dir / f"frame_{frame:04d}.png") == old_mtime
    assert (out_dir / "frame_0011.png").stat().st_mtime > resume_time
    assert (out_dir / "frame_0013.png").stat().st_mtime > resume_time
    assert not paused_path.exists()
    # Resume must not add a second history entry for the same queue.
    assert len(store.history_entries()) == 1
    assert store.history_entries()[0].items[0].id == item.id


def test_stop_kills_blender_ends_queue_and_allows_new_render(window, store, tmp_path, qapp, pause_blend):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out_stop"
    engine = QueueEngine(store, paused_path)
    action = FrameAction(engine, 3, "stop")
    _attach(window, engine, action)
    # Use a range so later frames exist after the cancelled one.
    item = RenderItem(str(pause_blend), mode="range", ranges=[FrameRange("1", "9")], output_dir=str(out_dir))
    window.file_list.set_items([item])
    qapp.processEvents()

    window.render_button.click()
    job_id = engine._jobs[0].job_id
    assert wait_until(qapp, lambda: action.triggered, timeout=90), window.log_output.toPlainText()
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=15), window.log_output.toPlainText()
    log = wait_for_log(qapp, window, "Stopped.", timeout=5)
    assert "Queue finished" not in log
    assert "Stopped." in log

    assert not paused_path.exists()
    assert engine._jobs == []
    assert engine.paused_items() == []
    assert wait_until(qapp, lambda: not _processes_matching(job_id), timeout=5)
    # Frame 3 was cancelled; frame 1 finished; later frames were never started.
    assert "frame_0001.png" in png_names(out_dir)
    assert "frame_0003.png" not in png_names(out_dir)
    assert "frame_0009.png" not in png_names(out_dir)
    assert window.pause_button.isEnabled() is False
    assert window.stop_button.isEnabled() is False
    assert window.render_button.text() == "Render"
    assert window.render_button.isEnabled() is True
    assert window.add_files_button.isEnabled() is True
    assert window.file_list._container.isEnabled() is True
    assert window.file_list.rows[0].property("state") == ""

    # The engine can start a new queue after Stop (the old controller already fired).
    window.render_button.click()
    log = wait_for_log(qapp, window, "Queue finished: 1 file done.", timeout=150)
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=5)
    assert png_names(out_dir) == [f"frame_{frame:04d}.png" for frame in (1, 3, 5, 7, 9)]
    for frame in (1, 3, 5, 7, 9):
        assert pixel_at(out_dir / f"frame_{frame:04d}.png", 160, 120) == EXPECTED_COLOR
    assert window.file_list.rows[0].property("state") == "done"


def test_stop_while_paused_clears_saved_paused_state(window, store, tmp_path, qapp, pause_blend):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out_paused_stop"
    engine = QueueEngine(store, paused_path)
    action = FrameAction(engine, 3, "pause")
    _attach(window, engine, action)
    window.file_list.set_items([RenderItem(str(pause_blend), mode="default", output_dir=str(out_dir))])
    qapp.processEvents()

    window.render_button.click()
    job_id = engine._jobs[0].job_id
    assert wait_until(qapp, lambda: engine.state == STATE_PAUSED, timeout=90), window.log_output.toPlainText()
    assert paused_path.exists()
    wait_for_log(qapp, window, "Paused at frame 3", timeout=5)
    assert window.render_button.text() == "Resume"
    assert window.stop_button.isEnabled() is True

    window.stop_button.click()
    qapp.processEvents()
    assert engine.state == STATE_IDLE
    assert wait_until(qapp, lambda: window.render_button.text() == "Render", timeout=5)
    assert wait_for_log(qapp, window, "Stopped.", timeout=5)
    assert not paused_path.exists()
    assert engine.paused_items() == []
    assert wait_until(qapp, lambda: not _processes_matching(job_id), timeout=5)
    assert window.stop_button.isEnabled() is False
    assert window.pause_button.isEnabled() is False
    assert window.add_files_button.isEnabled() is True
    assert window.file_list._container.isEnabled() is True
    assert window.file_list.rows[0].property("state") == ""
    # No finished or failed state was recorded for the interrupted file.
    assert "Queue finished" not in window.log_output.toPlainText()
