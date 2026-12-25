"""Helper that runs INSIDE Blender to render one queued .blend file.

It never saves the .blend file. It sets overwrite on and placeholders off,
resolves the frame lists from the scene, prints machine-readable progress lines,
and renders frames one at a time. For video outputs it renders an intermediate
image sequence into a hidden job folder; a second Blender process encodes it.

Run with:
    blender -b <file.blend> --python-exit-code 1 --python render_helper.py -- '<json spec>'

Machine-readable lines (stdout, JSON after the marker):
    RNM_PLAN {...}         resolved segments, output paths, video info
    RNM_FRAME_START {...}  frame is about to render
    RNM_FRAME {...}        frame was written (only printed after it exists)
    RNM_ERROR {...}        fatal error message
"""

from __future__ import annotations

import json
import os
import sys
import traceback

import bpy

FMT_EXT = {
    "MPEG4": ".mp4",
    "MKV": ".mkv",
    "WEBM": ".webm",
    "AVI": ".avi",
    "QUICKTIME": ".mov",
    "DV": ".dv",
    "FLASH": ".flv",
    "MPEG1": ".mpg",
    "MPEG2": ".mpg",
    "OGG": ".ogv",
}


def emit(kind: str, payload: dict) -> None:
    print("RNM_" + kind + " " + json.dumps(payload, separators=(",", ":"), ensure_ascii=False), flush=True)


def die(message: str, code: int = 1) -> None:
    emit("ERROR", {"message": message})
    print("RNM_FATAL: " + message, file=sys.stderr, flush=True)
    sys.exit(code)


def read_spec() -> dict:
    argv = sys.argv
    if "--" not in argv:
        raise RuntimeError("Missing helper arguments")
    rest = argv[argv.index("--") + 1 :]
    if not rest:
        raise RuntimeError("Missing helper spec")
    spec = json.loads(rest[0])
    if not isinstance(spec, dict):
        raise RuntimeError("Helper spec must be an object")
    return spec


def resolve_path(path: str) -> str:
    """Resolve Blender '//' relative paths and native relative paths."""

    resolved = bpy.path.abspath(path or "")
    if not resolved:
        resolved = bpy.path.abspath("//")
    if not os.path.isabs(resolved):
        resolved = os.path.abspath(resolved)
    return resolved


def output_base(scene, override_dir: str | None) -> str:
    """The output path from the file, with only the directory replaced.

    The file-name prefix (everything after the last path separator) is kept
    when a per-file output folder is chosen. If the original output path is a
    directory, the override stays a directory.
    """

    raw = resolve_path(scene.render.filepath)
    ends_separator = raw.endswith("/") or raw.endswith("\\")
    stripped = raw.rstrip("/\\")
    dir_intent = ends_separator or os.path.isdir(stripped) or not os.path.basename(stripped)
    if override_dir:
        override = os.path.abspath(os.path.expanduser(override_dir))
        if dir_intent:
            return override + os.sep, True
        return os.path.join(override, os.path.basename(stripped)), False
    if dir_intent and not ends_separator:
        return raw + os.sep, True
    return raw, dir_intent


def frames_spec(scene, spec: dict) -> list[dict]:
    """Return [{'start','end','step'}] before expanding to frame numbers."""

    mode = str(spec.get("mode", "default"))
    step = max(1, int(scene.frame_step or 1))
    if mode == "default":
        return [{"start": int(scene.frame_start), "end": int(scene.frame_end), "step": step}]
    if mode == "single":
        frame = int(spec.get("single"))
        return [{"start": frame, "end": frame, "step": 1}]
    if mode == "range":
        ranges = spec.get("ranges") or []
        if not ranges:
            raise RuntimeError("Range mode needs a start and end frame")
        first = ranges[0]
        return [{"start": int(first["start"]), "end": int(first["end"]), "step": step}]
    if mode == "ranges":
        ranges = spec.get("ranges") or []
        if not ranges:
            raise RuntimeError("Multiple ranges mode needs at least one range")
        return [{"start": int(item["start"]), "end": int(item["end"]), "step": step} for item in ranges]
    raise RuntimeError("Unknown frame mode: " + mode)


def expand_frames(segments: list[dict]) -> list[list[int]]:
    result: list[list[int]] = []
    for segment in segments:
        frames = list(range(segment["start"], segment["end"] + 1, segment["step"]))
        if not frames:
            raise RuntimeError(
                "Frame range is empty (start {} is higher than end {})".format(segment["start"], segment["end"])
            )
        result.append(frames)
    return result


def is_video_scene(scene) -> bool:
    image = scene.render.image_settings
    try:
        if getattr(image, "media_type", None) == "VIDEO":
            return True
    except Exception:
        pass
    try:
        return image.file_format == "FFMPEG"
    except Exception:
        return False


def choose_intermediate(scene, orig_depth: str) -> dict:
    """Pick the video-intermediate format.

    SDR output uses 16-bit RGB PNGs (they already contain the view transform).
    32-bit float output, HDR displays and non-sRGB displays use half-float
    OpenEXR so values and gamut survive the intermediate step.
    """

    display = str(scene.display_settings.display_device)
    is_hdr = bool(getattr(scene.view_settings, "is_hdr", False))
    depth = str(orig_depth or "")
    if is_hdr or depth == "32" or display not in ("sRGB", "None", "NONE"):
        return {
            "format": "OPEN_EXR",
            "ext": ".exr",
            "color_depth": "16",
            "color_mode": "RGB",
            "exr_codec": "ZIP",
            "linear": True,
            "hdr": True,
            "display": display,
        }
    return {
        "format": "PNG",
        "ext": ".png",
        "color_depth": "16",
        "color_mode": "RGB",
        "compression": 15,
        "linear": False,
        "hdr": False,
        "display": display,
    }


def apply_intermediate(scene, intermediate: dict) -> None:
    image = scene.render.image_settings
    image.media_type = "IMAGE"
    image.file_format = intermediate["format"]
    image.color_mode = intermediate["color_mode"]
    image.color_depth = intermediate["color_depth"]
    if intermediate["format"] == "PNG":
        image.compression = int(intermediate.get("compression", 15))
    elif intermediate["format"] == "OPEN_EXR":
        image.exr_codec = intermediate.get("exr_codec", "ZIP")


def _safe_value(getter, default=None):
    try:
        return getter()
    except Exception:
        return default


def collect_encode_info(scene) -> dict:
    """Original video/color settings the second Blender process needs."""

    ff = scene.render.ffmpeg
    view = scene.view_settings
    width = int(scene.render.resolution_x)
    height = int(scene.render.resolution_y)
    percent = float(scene.render.resolution_percentage or 100)
    whitepoint = _safe_value(lambda: [float(c) for c in view.white_balance_whitepoint], None)
    return {
        "format": str(ff.format),
        "codec": str(ff.codec),
        "constant_rate_factor": str(ff.constant_rate_factor),
        "custom_constant_rate_factor": int(_safe_value(lambda: ff.custom_constant_rate_factor, 23)),
        "ffmpeg_preset": str(ff.ffmpeg_preset),
        "video_bitrate": int(_safe_value(lambda: ff.video_bitrate, 0)),
        "minrate": int(_safe_value(lambda: ff.minrate, 0)),
        "maxrate": int(_safe_value(lambda: ff.maxrate, 0)),
        "muxrate": int(_safe_value(lambda: ff.muxrate, 0)),
        "use_lossless_output": bool(_safe_value(lambda: ff.use_lossless_output, False)),
        "audio_codec": str(ff.audio_codec),
        "audio_bitrate": int(ff.audio_bitrate),
        "audio_volume": float(_safe_value(lambda: ff.audio_volume, 1.0)),
        "audio_mixrate": int(ff.audio_mixrate),
        "audio_channels": str(ff.audio_channels),
        "fps": int(scene.render.fps),
        "fps_base": float(scene.render.fps_base or 1.0),
        "res_x": max(1, int(round(width * percent / 100.0))),
        "res_y": max(1, int(round(height * percent / 100.0))),
        "display": str(scene.display_settings.display_device),
        "view": {
            "view_transform": str(view.view_transform),
            "look": str(view.look),
            "exposure": float(view.exposure),
            "gamma": float(view.gamma),
            "use_curve_mapping": bool(_safe_value(lambda: view.use_curve_mapping, False)),
            "use_white_balance": bool(_safe_value(lambda: view.use_white_balance, False)),
            "white_balance_temperature": float(_safe_value(lambda: view.white_balance_temperature, 6500.0)),
            "white_balance_tint": float(_safe_value(lambda: view.white_balance_tint, 10.0)),
            "white_balance_whitepoint": whitepoint if isinstance(whitepoint, list) and len(whitepoint) == 3 else None,
        },
    }


def mix_segment_audio(scene, segment: dict, wav_path: str) -> None:
    """Mix down the scene audio section matching this video segment.

    Blender's mixdown ignores frame_step, so the range is the segment start
    through ``start + count - 1``: the audio has the same start and the same
    duration as the segment's video (count / FPS).
    """

    os.makedirs(os.path.dirname(wav_path) or ".", exist_ok=True)
    if os.path.exists(wav_path):
        os.remove(wav_path)
    saved_start = scene.frame_start
    saved_end = scene.frame_end
    saved_step = scene.frame_step
    saved_frame = scene.frame_current
    try:
        scene.frame_start = int(segment["start"])
        scene.frame_end = int(segment["start"]) + int(segment["count"]) - 1
        scene.frame_step = 1
        result = bpy.ops.sound.mixdown(
            filepath=wav_path,
            container="WAV",
            codec="PCM",
            format="S16",
            accuracy=1024,
        )
    finally:
        scene.frame_start = saved_start
        scene.frame_end = saved_end
        scene.frame_step = saved_step
        try:
            scene.frame_set(saved_frame)
        except Exception:
            pass
    if result != {"FINISHED"} or not os.path.isfile(wav_path) or os.path.getsize(wav_path) <= 0:
        raise RuntimeError("Could not mix down scene audio (result {})".format(result))


def video_extension(scene, path_hint: str) -> str:
    ext = os.path.splitext(path_hint)[1]
    if ext:
        return ext
    try:
        fmt = str(scene.render.ffmpeg.format)
        return FMT_EXT.get(fmt, ".mp4")
    except Exception:
        return ".mp4"


def video_output_paths(scene, base: str, segments: list[dict]) -> list[dict]:
    """Name each range's video the way Blender names video output.

    Blender's own ``frame_path`` gives e.g. ``clip0001-0005.mp4`` when the
    output path has no extension and ``clip.mp4`` when it does. When several
    ranges would collide on one explicit file name, each range gets Blender's
    automatic ``<prefix><start>-<end><ext>`` name instead.
    """

    saved_start, saved_end, saved_path = scene.frame_start, scene.frame_end, scene.render.filepath
    raw_paths: list[str] = []
    try:
        for segment in segments:
            scene.frame_start = segment["start"]
            scene.frame_end = segment["end"]
            scene.render.filepath = base
            raw_paths.append(scene.render.frame_path(frame=segment["start"]))
    finally:
        scene.frame_start, scene.frame_end, scene.render.filepath = saved_start, saved_end, saved_path

    ext = video_extension(scene, raw_paths[0] if raw_paths else base)
    base_ext = video_extension(scene, raw_paths[0] if raw_paths else base)
    if raw_paths and len({os.path.normcase(p) for p in raw_paths}) == len(raw_paths):
        names = list(raw_paths)
    else:
        # Explicit extension (or duplicate ranges): use Blender's auto naming.
        prefix = base
        if prefix.lower().endswith(base_ext.lower()):
            prefix = prefix[: -len(base_ext)]
        names = []
        for segment in segments:
            names.append("{}{:04d}-{:04d}{}".format(prefix, segment["start"], segment["end"], ext))

    used: dict[str, int] = {}
    result: list[dict] = []
    for index, (segment, name) in enumerate(zip(segments, names)):
        key = os.path.normcase(name)
        duplicate = used.get(key, 0)
        used[key] = duplicate + 1
        unique_name = name
        if duplicate:
            stem, tail = os.path.splitext(name)
            unique_name = "{}_{}{}".format(stem, index + 1, tail)
        stem, tail = os.path.splitext(unique_name)
        if not tail:
            # Blender's "file extensions off" case: keep the same behavior.
            stem, tail = unique_name, ""
        partial = stem + "_partial" + tail
        result.append({"final_output": unique_name, "partial_output": partial})
    return result


def make_job_dir(output_dir: str, job_id: str) -> str:
    safe = "".join(ch for ch in str(job_id) if ch.isalnum() or ch in "-_") or "job"
    job_dir = os.path.join(output_dir, ".rnm-" + safe)
    os.makedirs(job_dir, exist_ok=True)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(job_dir), 0x02)
        except Exception:
            pass
    return job_dir


def pick_blender_output(scene, base: str, frame: int) -> str:
    saved = scene.render.filepath
    try:
        scene.render.filepath = base
        return scene.render.frame_path(frame=frame)
    finally:
        scene.render.filepath = saved


def render_one_image(scene, out_path: str) -> None:
    """Render the current scene frame to an exact path via write_still."""

    if os.path.abspath(out_path) == os.path.abspath(bpy.data.filepath):
        raise RuntimeError("Refusing to overwrite the open .blend file: " + out_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    # Remove only the frame we are about to overwrite. This proves the new
    # file was written even if Blender returns without writing anything.
    if os.path.exists(out_path):
        try:
            os.remove(out_path)
        except OSError as exc:
            raise RuntimeError("Cannot overwrite existing frame {}: {}".format(out_path, exc))
    scene.render.filepath = out_path
    result = bpy.ops.render.render(write_still=True)
    if result != {"FINISHED"}:
        raise RuntimeError("Blender did not finish rendering frame {}: {}".format(scene.frame_current, result))
    if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
        raise RuntimeError("Blender did not write the frame file: " + out_path)


def main() -> None:
    spec = read_spec()
    scene = bpy.context.scene
    if scene is None:
        raise RuntimeError("No active scene in this .blend file")
    if bpy.data.filepath and not os.path.isfile(bpy.data.filepath):
        raise RuntimeError("Blender did not load a file")
    if not bpy.data.filepath:
        raise RuntimeError("No .blend file was opened")

    job_id = str(spec.get("job_id") or "job")
    override_dir = spec.get("output_dir") or None
    completed = {(int(pair[0]), int(pair[1])) for pair in spec.get("completed", []) if len(pair) == 2}

    scene.render.use_overwrite = True
    scene.render.use_placeholder = False

    resolved_specs = frames_spec(scene, spec)
    expanded = expand_frames(resolved_specs)
    segments = []
    for index, (segment_spec, frames) in enumerate(zip(resolved_specs, expanded)):
        segments.append(
            {
                "index": index,
                "start": segment_spec["start"],
                "end": segment_spec["end"],
                "step": segment_spec["step"],
                "count": len(frames),
            }
        )

    video = is_video_scene(scene)
    base, _dir_intent = output_base(scene, override_dir)
    image = scene.render.image_settings
    orig_format = str(image.file_format)
    orig_depth = str(image.color_depth)
    intermediate = None
    job_dir = None
    final_dir = os.path.dirname(base.rstrip("/\\")) or base
    if base.endswith(("/", "\\")):
        final_dir = base.rstrip("/\\") or base

    encode_info = None
    encode_audio_codec = str(scene.render.ffmpeg.audio_codec)
    if video:
        video_paths = video_output_paths(scene, base, segments)
        intermediate = choose_intermediate(scene, orig_depth)
        job_dir = make_job_dir(final_dir, job_id)
        encode_info = collect_encode_info(scene)
        for index, (segment, paths) in enumerate(zip(segments, video_paths)):
            frame_dir = os.path.join(job_dir, "seg_{:03d}".format(index))
            os.makedirs(frame_dir, exist_ok=True)
            segment["output_path"] = paths["final_output"]
            segment["final_output"] = paths["final_output"]
            segment["partial_output"] = paths["partial_output"]
            segment["frame_dir"] = frame_dir
            segment["frame_ext"] = intermediate["ext"]
            segment["audio_wav"] = (
                os.path.join(job_dir, "seg_{:03d}.wav".format(index))
                if encode_audio_codec != "NONE"
                else None
            )
        apply_intermediate(scene, intermediate)
    else:
        for segment, frames in zip(segments, expanded):
            segment["output_path"] = pick_blender_output(scene, base, frames[0])
            segment["final_output"] = None
            segment["partial_output"] = None
            segment["frame_dir"] = None
            segment["audio_wav"] = None

    plan = {
        "job_id": job_id,
        "video": video,
        "intermediate": intermediate,
        "format": orig_format,
        "orig_depth": orig_depth,
        "blend": bpy.data.filepath,
        "scene": scene.name,
        "base": base,
        "output_dir": final_dir,
        "job_dir": job_dir,
        "segments": segments,
        "completed": sorted([seg, idx] for seg, idx in completed),
        "encode": encode_info,
    }
    emit("PLAN", plan)

    if video and encode_info and encode_info.get("audio_codec") != "NONE":
        for segment in segments:
            mix_segment_audio(scene, segment, segment["audio_wav"])

    for seg_index, (segment, frames) in enumerate(zip(segments, expanded)):
        for frame_index, frame in enumerate(frames):
            key = (seg_index, frame_index)
            if key in completed:
                continue
            scene.frame_set(frame)
            if video:
                frame_path = os.path.join(
                    segment["frame_dir"], "frame_{:06d}{}".format(frame_index + 1, segment["frame_ext"])
                )
            else:
                frame_path = pick_blender_output(scene, base, frame)
            emit("FRAME_START", {"segment": seg_index, "index": frame_index, "frame": frame})
            if video:
                render_one_image(scene, frame_path)
                scene.render.filepath = base
            else:
                render_one_image(scene, frame_path)
                scene.render.filepath = base
            emit(
                "FRAME",
                {
                    "segment": seg_index,
                    "index": frame_index,
                    "frame": frame,
                    "path": frame_path,
                    "video": video,
                    "written": True,
                },
            )


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - report every Blender/Python failure
        traceback.print_exc()
        emit("ERROR", {"message": str(exc) or exc.__class__.__name__})
        sys.stdout.flush()
        sys.stderr.flush()
        sys.exit(1)
