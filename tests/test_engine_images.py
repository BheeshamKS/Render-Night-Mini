from __future__ import annotations

import pytest
from PySide6.QtCore import QObject, Slot

from render_night_mini.engine import STATE_IDLE, QueueEngine
from render_night_mini.models import FrameRange, RenderItem

from .blender_support import (
    BLENDER,
    HAS_BLENDER,
    clear_outputs,
    create_fixture,
    pixel_at,
    png_names,
    wait_until,
    wait_for_log,
)

pytestmark = pytest.mark.skipif(not HAS_BLENDER, reason="Blender is not installed")


@pytest.fixture(scope="module")
def blend_file(tmp_path_factory):
    directory = tmp_path_factory.mktemp("image_fixture")
    return create_fixture(directory, "clip.blend", start=1, end=7, step=2, color=[0.2, 0.4, 0.8])


class Collector(QObject):
    def __init__(self):
        super().__init__()
        self.finished: list[bool] = []
        self.file_finished: list[str] = []
        self.states: list[str] = []

    @Slot(bool)
    def on_finished(self, ok: bool) -> None:
        self.finished.append(ok)

    @Slot(str)
    def on_file_finished(self, item_id: str) -> None:
        self.file_finished.append(item_id)

    @Slot(str)
    def on_state(self, state: str) -> None:
        self.states.append(state)


def _attach(window, engine, collector: Collector | None = None):
    window.attach_engine(engine)
    window.set_blender_installations([{"path": BLENDER, "version": "test"}])
    if collector is not None:
        engine.queue_finished.connect(collector.on_finished)
        engine.file_finished.connect(collector.on_file_finished)
        engine.state_changed.connect(collector.on_state)


def _run(window, qapp, timeout=150.0) -> str:
    window.render_button.click()
    log = wait_for_log(qapp, window, "Queue finished", timeout=timeout)
    wait_until(qapp, lambda: window.engine.state == STATE_IDLE and not window.engine._thread.is_alive(), timeout=5)
    return log


def _item(blend, **kwargs) -> RenderItem:
    return RenderItem(str(blend), **kwargs)


CASES = [
    ("default_original", "default", None, [1, 3, 5, 7]),
    ("default_override", "default", True, [1, 3, 5, 7]),
    ("single_original", "single", None, [4]),
    ("single_override", "single", True, [4]),
    ("range_original", "range", None, [2, 4, 6]),
    ("range_override", "range", True, [2, 4, 6]),
    ("ranges_original", "ranges", None, [1, 3, 5, 7]),
    ("ranges_override", "ranges", True, [1, 3, 5, 7]),
]


@pytest.mark.parametrize("case,mode,use_override,expected_frames", CASES)
def test_all_frame_modes_with_and_without_folder_override(
    window, store, tmp_path, qapp, blend_file, case, mode, use_override, expected_frames
):
    engine = QueueEngine(store, tmp_path / "paused.json")
    collector = Collector()
    _attach(window, engine, collector)
    renders_dir = blend_file.parent / "renders"
    clear_outputs(renders_dir)
    override_dir = tmp_path / ("override_" + case)

    kwargs = {"mode": mode}
    if mode == "single":
        kwargs["single_frame"] = "4"
    elif mode == "range":
        kwargs["ranges"] = [FrameRange("2", "6")]
    elif mode == "ranges":
        kwargs["ranges"] = [FrameRange("1", "4"), FrameRange("5", "7")]
    if use_override:
        kwargs["output_dir"] = str(override_dir)
    item = _item(blend_file, **kwargs)
    window.file_list.set_items([item])
    qapp.processEvents()
    assert window.render_button.isEnabled()

    log = _run(window, qapp)

    output_dir = override_dir if use_override else renders_dir
    expected_names = [f"frame_{frame:04d}.png" for frame in expected_frames]
    assert png_names(output_dir) == expected_names
    for frame in expected_frames:
        assert pixel_at(output_dir / f"frame_{frame:04d}.png") == (124, 170, 231)

    if not use_override:
        # The folder was kept from the file; override outputs stay isolated.
        assert png_names(override_dir) == []

    assert collector.states[0] == "running" and collector.states[-1] == "idle"
    assert collector.finished == [True]
    assert len(collector.file_finished) == 1
    assert "Finished: clip.blend" in log
    row = window.file_list.rows[0]
    assert row.property("state") == "done"
    assert window.render_button.isEnabled() is True
    assert window.progress_bar.value() == 1000
    # The first entry in history is the queue that just ran.
    history = store.history_entries()
    assert history and history[0].items[0].path == str(blend_file)
    # The plan log contains resolved start, end, step and output path.
    segment = (mode, expected_frames)
    if mode in ("default", "single") or (mode in ("range", "ranges") and not use_override):
        first = expected_frames[0]
        if mode == "default":
            assert "start 1, end 7, step 2 (4 frames)" in log
        elif mode == "single":
            assert "start 4, end 4, step 1 (1 frame)" in log
        assert f"frame_{first:04d}.png" in log


def test_overwrite_existing_frames(window, store, tmp_path, qapp, blend_file):
    engine = QueueEngine(store, tmp_path / "paused.json")
    _attach(window, engine)
    renders_dir = blend_file.parent / "renders"
    renders_dir.mkdir(exist_ok=True)
    clear_outputs(renders_dir)
    sentinels = [renders_dir / f"frame_{frame:04d}.png" for frame in (1, 3, 5, 7)]
    for path in sentinels:
        path.write_bytes(b"old placeholder that must be overwritten")

    window.file_list.set_items([_item(blend_file, mode="default")])
    qapp.processEvents()
    log = _run(window, qapp)

    assert "skipped" not in log.lower()
    for frame in (1, 3, 5, 7):
        path = renders_dir / f"frame_{frame:04d}.png"
        assert path.stat().st_size > 500
        assert pixel_at(path) == (124, 170, 231)


def test_unchecked_file_is_not_rendered(window, store, tmp_path, qapp, blend_file):
    engine = QueueEngine(store, tmp_path / "paused.json")
    _attach(window, engine)
    renders_dir = blend_file.parent / "renders"
    clear_outputs(renders_dir)
    unchecked_dir = tmp_path / "unchecked"
    checked = _item(blend_file, mode="single", single_frame="2")
    unchecked = _item(blend_file, mode="single", single_frame="5", checked=False, output_dir=str(unchecked_dir))
    window.file_list.set_items([checked, unchecked])
    qapp.processEvents()
    _run(window, qapp)
    assert png_names(renders_dir) == ["frame_0002.png"]
    assert png_names(unchecked_dir) == []


def test_failed_file_is_red_logged_and_queue_continues(window, store, tmp_path, qapp, blend_file):
    engine = QueueEngine(store, tmp_path / "paused.json")
    collector = Collector()
    _attach(window, engine, collector)
    broken = tmp_path / "broken.blend"
    broken.write_bytes(b"this is not a blend file")
    out_dir = tmp_path / "good_output"
    window.file_list.set_items(
        [
            _item(broken, mode="default"),
            _item(blend_file, mode="single", single_frame="3", output_dir=str(out_dir)),
        ]
    )
    qapp.processEvents()
    log = _run(window, qapp)

    assert "Failed: broken.blend" in log
    assert "#ff6b5e" in window.log_output.toHtml()
    bad_row, good_row = window.file_list.rows
    assert bad_row.property("state") == "failed"
    assert bad_row.toolTip() != ""
    assert good_row.property("state") == "done"
    assert png_names(out_dir) == ["frame_0003.png"]
    assert pixel_at(out_dir / "frame_0003.png") == (124, 170, 231)
    assert collector.finished == [False]
    assert len(collector.file_finished) == 2
    assert window.render_button.isEnabled() is True


def test_missing_blend_path_fails_without_blocking_other_files(window, store, tmp_path, qapp, blend_file):
    engine = QueueEngine(store, tmp_path / "paused.json")
    _attach(window, engine)
    missing = tmp_path / "does_not_exist.blend"
    out_dir = tmp_path / "after_missing"
    window.file_list.set_items(
        [
            _item(missing, mode="single", single_frame="1", output_dir=str(tmp_path / "never")),
            _item(blend_file, mode="single", single_frame="6", output_dir=str(out_dir)),
        ]
    )
    qapp.processEvents()
    log = _run(window, qapp)
    assert "Failed: does_not_exist.blend" in log
    assert png_names(out_dir) == ["frame_0006.png"]
