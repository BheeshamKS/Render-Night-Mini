"""Queue data model and command validation.

The model keeps user input as text so an unfinished edit can be saved and shown
plainly.  Validation is limited to what is needed to form a Blender command:
empty frame fields and an end frame below its start frame.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

FRAME_MODES: tuple[tuple[str, str], ...] = (
    ("default", "Default"),
    ("single", "Single frame"),
    ("range", "Range"),
    ("ranges", "Multiple ranges"),
)
MODE_LABELS = dict(FRAME_MODES)
MODE_IDS = tuple(mode for mode, _ in FRAME_MODES)

_INT_RE = re.compile(r"^[+-]?\d+$")


def new_id() -> str:
    return uuid.uuid4().hex


def parse_frame(value: Any) -> int | None:
    """Return an integer frame, or None when the text cannot form a frame."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not _INT_RE.match(text):
        return None
    try:
        return int(text)
    except ValueError:
        return None


@dataclass
class FrameRange:
    start: str = "1"
    end: str = "1"

    def to_dict(self) -> dict[str, str]:
        return {"start": str(self.start), "end": str(self.end)}

    @classmethod
    def from_dict(cls, raw: Any) -> "FrameRange":
        if not isinstance(raw, dict):
            return cls()
        return cls(start=str(raw.get("start", "")), end=str(raw.get("end", "")))

    def copy(self) -> "FrameRange":
        return FrameRange(self.start, self.end)


def range_error(frame_range: FrameRange) -> str | None:
    """Return why this pair cannot form a range, or None when it is usable."""

    start = parse_frame(frame_range.start)
    end = parse_frame(frame_range.end)
    if start is None or end is None:
        return "Enter start and end frames"
    if end < start:
        return "End is lower than start"
    return None


@dataclass
class RenderItem:
    """One ``.blend`` file in the queue."""

    path: str
    checked: bool = True
    mode: str = "default"
    single_frame: str = "1"
    ranges: list[FrameRange] = field(default_factory=lambda: [FrameRange()])
    output_dir: str | None = None
    id: str = field(default_factory=new_id)

    @property
    def display_name(self) -> str:
        name = os.path.basename(self.path.rstrip("/\\"))
        return name or self.path

    @property
    def folder_label(self) -> str:
        return self.output_dir if self.output_dir else "From .blend"

    def ensure_ranges(self) -> None:
        if not self.ranges:
            self.ranges = [FrameRange()]

    def validation_error(self) -> str | None:
        """Return a blocking error, or None when a command can be formed."""

        if self.mode == "default":
            return None
        if self.mode == "single":
            if parse_frame(self.single_frame) is None:
                return "Enter a frame"
            return None
        if self.mode == "range":
            self.ensure_ranges()
            return range_error(self.ranges[0])
        if self.mode == "ranges":
            if not self.ranges:
                return "Add a range"
            for number, frame_range in enumerate(self.ranges, start=1):
                problem = range_error(frame_range)
                if problem:
                    return f"Range {number}: {problem}" if len(self.ranges) > 1 else problem
            return None
        return f"Unknown frame mode: {self.mode}"

    def set_output_dir(self, folder: str | None) -> None:
        self.output_dir = folder if folder else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "path": self.path,
            "checked": bool(self.checked),
            "mode": self.mode,
            "single_frame": str(self.single_frame),
            "ranges": [frame_range.to_dict() for frame_range in self.ranges],
            "output_dir": self.output_dir or None,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "RenderItem":
        if not isinstance(raw, dict):
            raise ValueError("A queue item must be an object")
        item = cls(
            path=str(raw.get("path", "")),
            checked=bool(raw.get("checked", True)),
            mode=str(raw.get("mode", "default")),
            single_frame=str(raw.get("single_frame", "1")),
            ranges=[FrameRange.from_dict(entry) for entry in raw.get("ranges", [])],
            output_dir=(str(raw["output_dir"]) if raw.get("output_dir") else None),
            id=str(raw.get("id") or new_id()),
        )
        item.ensure_ranges()
        if item.mode not in MODE_IDS:
            item.mode = "default"
        return item

    def copy(self) -> "RenderItem":
        return RenderItem.from_dict(self.to_dict())


@dataclass
class HistoryEntry:
    created_at: str
    items: list[RenderItem]
    id: str = field(default_factory=new_id)

    def label(self) -> str:
        try:
            stamp = datetime.fromisoformat(self.created_at).strftime("%d %b %H:%M")
        except ValueError:
            stamp = self.created_at
        count = len(self.items)
        noun = "file" if count == 1 else "files"
        if self.items:
            first = self.items[0].display_name
            names = first if count == 1 else f"{first} +{count - 1}"
        else:
            names = "empty"
        return f"{stamp}  ·  {count} {noun}  ·  {names}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "HistoryEntry":
        if not isinstance(raw, dict):
            raise ValueError("A history entry must be an object")
        return cls(
            created_at=str(raw.get("created_at", "")),
            items=[RenderItem.from_dict(entry) for entry in raw.get("items", [])],
            id=str(raw.get("id") or new_id()),
        )

    def copy(self) -> "HistoryEntry":
        return HistoryEntry(self.created_at, [item.copy() for item in self.items], self.id)
