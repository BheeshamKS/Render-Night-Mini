from __future__ import annotations

import json
from datetime import datetime

from render_night_mini.config import HISTORY_LIMIT, SettingsStore
from render_night_mini.models import FrameRange, HistoryEntry, RenderItem, parse_frame


def test_parse_frame_accepts_only_integers():
    assert parse_frame(" 12 ") == 12
    assert parse_frame("-3") == -3
    assert parse_frame(7) == 7
    for bad in ("", "   ", "1.5", "abc", None, True):
        assert parse_frame(bad) is None


def test_default_mode_never_blocks():
    item = RenderItem("/tmp/a.blend")
    assert item.validation_error() is None
    assert item.display_name == "a.blend"
    assert item.folder_label == "From .blend"


def test_single_mode_requires_a_frame():
    item = RenderItem("/tmp/a.blend", mode="single", single_frame="")
    assert item.validation_error() == "Enter a frame"
    item.single_frame = "42"
    assert item.validation_error() is None


def test_range_mode_checks_empty_and_order():
    item = RenderItem("/tmp/a.blend", mode="range")
    item.ranges = [FrameRange("", "10")]
    assert "Enter start and end" in (item.validation_error() or "")
    item.ranges = [FrameRange("10", "5")]
    assert item.validation_error() == "End is lower than start"
    item.ranges = [FrameRange("5", "5")]
    assert item.validation_error() is None


def test_ranges_mode_checks_every_range():
    item = RenderItem("/tmp/a.blend", mode="ranges", ranges=[FrameRange("1", "5"), FrameRange("8", "6")])
    assert item.validation_error() == "Range 2: End is lower than start"
    item.ranges[1] = FrameRange("6", "8")
    assert item.validation_error() is None
    item.ranges = []
    assert item.validation_error() == "Add a range"


def test_item_round_trip_and_copy_are_independent():
    item = RenderItem(
        "/tmp/a.blend",
        checked=False,
        mode="ranges",
        single_frame="9",
        ranges=[FrameRange("1", "5"), FrameRange("7", "9")],
        output_dir="/tmp/out",
    )
    clone = RenderItem.from_dict(item.to_dict())
    assert clone.to_dict() == item.to_dict()
    clone.ranges[0].start = "100"
    assert item.ranges[0].start == "1"


def test_history_entry_round_trip_and_label():
    stamp = datetime(2026, 12, 25, 21, 30).astimezone().isoformat(timespec="seconds")
    entry = HistoryEntry(stamp, [RenderItem("/tmp/clip.blend"), RenderItem("/tmp/second.blend")])
    clone = HistoryEntry.from_dict(entry.to_dict())
    assert [item.path for item in clone.items] == ["/tmp/clip.blend", "/tmp/second.blend"]
    assert "2 files" in clone.label()
    assert "clip.blend +1" in clone.label()


def test_settings_store_round_trip_and_corrupt_file(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert store.blender_path is None
    assert store.shutdown_when_done is False
    assert store.sound is False
    store.blender_path = "/usr/bin/blender"
    store.shutdown_when_done = True
    store.sound = True
    store.save()
    again = SettingsStore(path)
    assert again.blender_path == "/usr/bin/blender"
    assert again.shutdown_when_done is True
    assert again.sound is True

    path.write_text("{not json", encoding="utf-8")
    broken = SettingsStore(path)
    assert broken.blender_path is None
    assert broken.history_entries() == []


def test_history_keeps_last_50_queues(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    for number in range(60):
        store.add_history([RenderItem(f"/tmp/clip_{number}.blend")])
    entries = store.history_entries()
    assert len(entries) == HISTORY_LIMIT
    assert entries[0].items[0].path == "/tmp/clip_59.blend"
    assert entries[-1].items[0].path == "/tmp/clip_10.blend"
    raw = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert len(raw["history"]) == HISTORY_LIMIT
