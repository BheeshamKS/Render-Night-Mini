"""Build the helper spec and command line for one queued file."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .models import RenderItem, parse_frame


def helper_script_path() -> Path:
    return Path(__file__).resolve().parent / "blender_scripts" / "render_helper.py"


def encode_script_path() -> Path:
    return Path(__file__).resolve().parent / "blender_scripts" / "encode_video.py"


def build_helper_spec(item: RenderItem, job_id: str, completed: set[tuple[int, int]]) -> dict:
    """Return the JSON spec consumed by ``render_helper.py``.

    Raises ValueError only when user input cannot form a command.
    """

    problem = item.validation_error()
    if problem:
        raise ValueError(problem)

    spec: dict = {
        "job_id": job_id,
        "mode": item.mode,
        "single": None,
        "ranges": [],
        "output_dir": item.output_dir or None,
        "completed": sorted([int(seg), int(idx)] for seg, idx in completed),
    }
    if item.mode == "single":
        spec["single"] = parse_frame(item.single_frame)
    elif item.mode == "range":
        item.ensure_ranges()
        first = item.ranges[0]
        spec["ranges"] = [{"start": parse_frame(first.start), "end": parse_frame(first.end)}]
    elif item.mode == "ranges":
        spec["ranges"] = [
            {"start": parse_frame(pair.start), "end": parse_frame(pair.end)} for pair in item.ranges
        ]
    return spec


def build_helper_invocation(
    blender_path: str,
    blend_path: str,
    helper_script: str | os.PathLike[str],
    spec: dict,
) -> list[str]:
    """Blender argument list. File and script come before any render work.

    The helper receives the output folder and overrides inside its spec and sets
    the output before rendering. No shell is involved.
    """

    return [
        str(blender_path),
        "-b",
        str(blend_path),
        "--python-exit-code",
        "1",
        "--python",
        str(helper_script),
        "--",
        json.dumps(spec, separators=(",", ":"), ensure_ascii=False),
    ]


def expected_keys(plan: dict | None) -> set[tuple[int, int]]:
    """All (segment, frame index) pairs this plan must produce."""

    if not isinstance(plan, dict):
        return set()
    keys: set[tuple[int, int]] = set()
    for segment in plan.get("segments", []) or []:
        try:
            index = int(segment["index"])
            count = int(segment["count"])
        except (KeyError, TypeError, ValueError):
            continue
        for frame_index in range(max(0, count)):
            keys.add((index, frame_index))
    return keys


def segment_frames(segment: dict) -> list[int]:
    start = int(segment["start"])
    end = int(segment["end"])
    step = max(1, int(segment.get("step", 1)))
    return list(range(start, end + 1, step))
