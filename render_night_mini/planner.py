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


def build_encode_invocation(
    blender_path: str,
    spec: dict,
    encode_script: str | os.PathLike[str] | None = None,
) -> list[str]:
    """Blender argument list for the second (encode) pass.

    No user .blend is opened: the encoder creates a new empty scene from its
    spec. The script comes before the render work it performs.
    """

    script = encode_script if encode_script is not None else encode_script_path()
    return [
        str(blender_path),
        "-b",
        "--python-exit-code",
        "1",
        "--python",
        str(script),
        "--",
        json.dumps(spec, separators=(",", ":"), ensure_ascii=False),
    ]


def intermediate_frame_path(segment: dict, frame_index: int) -> str:
    """Path of one intermediate frame (frame_index is 0-based)."""

    frame_dir = str(segment.get("frame_dir") or "")
    ext = str(segment.get("frame_ext") or ".png")
    return os.path.join(frame_dir, "frame_{:06d}{}".format(int(frame_index) + 1, ext))


def build_encode_spec(plan: dict, segment: dict, frames: list[str], output_path: str) -> dict:
    """Spec for one encoder run using the original file's video settings."""

    enc = plan.get("encode") or {}
    intermediate = plan.get("intermediate") or {}
    linear = bool(intermediate.get("linear"))
    audio_codec = str(enc.get("audio_codec") or "NONE")
    audio_wav = segment.get("audio_wav") if audio_codec != "NONE" else None
    return {
        "job_id": plan.get("job_id"),
        "output": output_path,
        "frames": [str(frame) for frame in frames],
        "frame_count": len(frames),
        "fps": int(enc.get("fps") or 24),
        "fps_base": float(enc.get("fps_base") or 1.0),
        "res_x": int(enc.get("res_x") or 1920),
        "res_y": int(enc.get("res_y") or 1080),
        "linear": linear,
        "display": enc.get("display") if linear else "sRGB",
        "view": enc.get("view") or {},
        "strip_colorspace": "Linear Rec.709" if linear else "sRGB",
        "container": enc.get("format") or enc.get("container") or "MPEG4",
        "codec": enc.get("codec") or "H264",
        "constant_rate_factor": enc.get("constant_rate_factor") or "HIGH",
        "custom_constant_rate_factor": int(enc.get("custom_constant_rate_factor", 23)),
        "preset": enc.get("ffmpeg_preset") or "GOOD",
        "video_bitrate": int(enc.get("video_bitrate", 0)),
        "minrate": int(enc.get("minrate", 0)),
        "maxrate": int(enc.get("maxrate", 0)),
        "muxrate": int(enc.get("muxrate", 0)),
        "use_lossless_output": bool(enc.get("use_lossless_output", False)),
        "audio_codec": audio_codec if audio_wav else "NONE",
        "audio": audio_wav,
        "audio_bitrate": int(enc.get("audio_bitrate") or 128),
        "audio_mixrate": int(enc.get("audio_mixrate") or 48000),
        "audio_channels": str(enc.get("audio_channels") or "STEREO"),
        "audio_volume": float(enc.get("audio_volume", 1.0)),
    }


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
