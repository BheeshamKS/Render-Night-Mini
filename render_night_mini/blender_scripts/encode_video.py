"""Second Blender pass: encode intermediate frames and audio into a video.

Runs in a new empty scene. It never opens or saves the user's .blend file.

    blender -b --python-exit-code 1 --python encode_video.py -- '<json spec>'

Machine-readable lines:
    RNM_ENCODED {...}   video file exists, is non-empty, and the render finished
    RNM_ERROR {...}     failure message

Color rules:
- SDR PNG intermediates already contain the original view transform. This
  scene uses Standard / None / exposure 0 / gamma 1 and sRGB strips, so the
  transform is not applied twice.
- HDR/EXR intermediates contain scene-linear values. This scene applies the
  original display device and view settings (transform, look, exposure,
  gamma, white balance) exactly once.
"""

from __future__ import annotations

import json
import os
import sys
import traceback

import bpy


def emit(kind: str, payload: dict) -> None:
    print("RNM_" + kind + " " + json.dumps(payload, separators=(",", ":"), ensure_ascii=False), flush=True)


def read_spec() -> dict:
    argv = sys.argv
    if "--" not in argv:
        raise RuntimeError("Missing encoder arguments")
    rest = argv[argv.index("--") + 1 :]
    if not rest:
        raise RuntimeError("Missing encoder spec")
    spec = json.loads(rest[0])
    if not isinstance(spec, dict):
        raise RuntimeError("Encoder spec must be an object")
    return spec


def apply_view(scene, spec: dict) -> None:
    view = spec.get("view") or {}
    settings = scene.view_settings
    if spec.get("linear"):
        scene.display_settings.display_device = str(spec.get("display") or "sRGB")
        settings.view_transform = str(view.get("view_transform") or "Standard")
        settings.look = str(view.get("look") or "None")
        settings.exposure = float(view.get("exposure", 0.0))
        settings.gamma = float(view.get("gamma", 1.0))
        settings.use_curve_mapping = bool(view.get("use_curve_mapping", False))
        try:
            settings.use_white_balance = bool(view.get("use_white_balance", False))
            if settings.use_white_balance:
                settings.white_balance_temperature = float(view.get("white_balance_temperature", 6500.0))
                settings.white_balance_tint = float(view.get("white_balance_tint", 10.0))
                whitepoint = view.get("white_balance_whitepoint")
                if isinstance(whitepoint, list) and len(whitepoint) == 3:
                    settings.white_balance_whitepoint = tuple(float(c) for c in whitepoint)
        except Exception:
            # Older builds may lack white balance; the other view settings still apply.
            pass
    else:
        # PNG intermediates are already display-referred: no second view transform.
        scene.display_settings.display_device = "sRGB"
        settings.view_transform = "Standard"
        settings.look = "None"
        settings.exposure = 0.0
        settings.gamma = 1.0
        settings.use_curve_mapping = False
        try:
            settings.use_white_balance = False
        except Exception:
            pass


def apply_ffmpeg(scene, spec: dict, has_audio: bool) -> None:
    ff = scene.render.ffmpeg
    ff.format = str(spec.get("container") or "MPEG4")
    ff.codec = str(spec.get("codec") or "H264")
    ff.ffmpeg_preset = str(spec.get("preset") or "GOOD")
    try:
        ff.constant_rate_factor = str(spec.get("constant_rate_factor") or spec.get("crf") or "HIGH")
        ff.custom_constant_rate_factor = int(spec.get("custom_constant_rate_factor", 23))
    except Exception:
        pass
    for key in ("video_bitrate", "minrate", "maxrate", "muxrate"):
        if key in spec:
            try:
                setattr(ff, key, int(spec[key]))
            except Exception:
                pass
    try:
        ff.use_autosplit = False
        ff.use_lossless_output = bool(spec.get("use_lossless_output", False))
    except Exception:
        pass

    ff.audio_mixrate = int(spec.get("audio_mixrate") or 48000)
    ff.audio_channels = str(spec.get("audio_channels") or "STEREO")
    ff.audio_bitrate = int(spec.get("audio_bitrate") or 128)
    try:
        ff.audio_volume = float(spec.get("audio_volume", 1.0))
    except Exception:
        pass
    if has_audio:
        ff.audio_codec = str(spec.get("audio_codec") or "AAC")
        if ff.audio_codec == "NONE":
            ff.audio_codec = "AAC"
    else:
        ff.audio_codec = "NONE"


def frame_dimensions(frames: list[str], spec: dict) -> tuple[int, int]:
    try:
        image = bpy.data.images.load(frames[0], check_existing=False)
        width, height = int(image.size[0]), int(image.size[1])
        bpy.data.images.remove(image)
        if width > 0 and height > 0:
            return width, height
    except Exception:
        pass
    return int(spec.get("res_x") or 1920), int(spec.get("res_y") or 1080)


def encode(spec: dict) -> None:
    output = str(spec.get("output") or "")
    frames = [str(path) for path in (spec.get("frames") or [])]
    if not output:
        raise RuntimeError("No output path was given to the encoder")
    if not frames:
        raise RuntimeError("No intermediate frames were given to the encoder")
    missing = [path for path in frames if not os.path.isfile(path) or os.path.getsize(path) <= 0]
    if missing:
        raise RuntimeError("Intermediate frame is missing: " + missing[0])

    bpy.ops.wm.read_homefile(use_empty=True)
    scene = bpy.context.scene
    if scene is None:
        raise RuntimeError("Could not create a new empty encode scene")
    scene.name = "RNM Encode"
    width, height = frame_dimensions(frames, spec)
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.fps = int(spec.get("fps") or 24)
    scene.render.fps_base = float(spec.get("fps_base") or 1.0)
    scene.frame_start = 1
    scene.frame_end = len(frames)
    scene.frame_step = 1
    apply_view(scene, spec)

    linear = bool(spec.get("linear"))
    audio_path = str(spec.get("audio") or "")
    has_audio = bool(audio_path) and str(spec.get("audio_codec") or "NONE") != "NONE"
    if has_audio and (not os.path.isfile(audio_path) or os.path.getsize(audio_path) <= 0):
        raise RuntimeError("Mixed-down audio file is missing: " + audio_path)
    apply_ffmpeg(scene, spec, has_audio)

    image_settings = scene.render.image_settings
    image_settings.media_type = "VIDEO"
    image_settings.file_format = "FFMPEG"
    image_settings.color_mode = "RGB"

    editor = scene.sequence_editor_create()
    strip = editor.strips.new_image("Frames", frames[0], channel=1, frame_start=1, fit_method="ORIGINAL")
    for path in frames[1:]:
        strip.elements.append(os.path.basename(path))
    try:
        strip.colorspace_settings.name = "Linear Rec.709" if linear else "sRGB"
    except Exception as exc:
        raise RuntimeError("Could not set intermediate colorspace: {}".format(exc))
    if int(strip.frame_duration) != len(frames):
        raise RuntimeError(
            "Sequencer loaded {} of {} intermediate frames".format(int(strip.frame_duration), len(frames))
        )
    if has_audio:
        sound = editor.strips.new_sound("Audio", audio_path, channel=2, frame_start=1)
        if int(sound.frame_duration) <= 0:
            raise RuntimeError("Mixed-down audio strip is empty")

    scene.sequencer_colorspace_settings.name = "sRGB"
    scene.render.use_sequencer = True
    try:
        scene.render.use_compositing = False
    except Exception:
        pass
    scene.render.filepath = output
    scene.render.use_file_extension = True
    scene.render.use_overwrite = True
    scene.render.use_placeholder = False
    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    # Remove only the target we are about to write, so an old file cannot be
    # mistaken for a fresh encode if Blender fails.
    if os.path.exists(output):
        try:
            os.remove(output)
        except OSError as exc:
            raise RuntimeError("Cannot overwrite video {}: {}".format(output, exc))

    result = bpy.ops.render.render(animation=True, scene=scene.name)
    if result != {"FINISHED"}:
        raise RuntimeError("Blender did not finish encoding: {}".format(result))
    if not os.path.isfile(output) or os.path.getsize(output) <= 0:
        raise RuntimeError("Blender did not write the video file: " + output)
    emit(
        "ENCODED",
        {"path": output, "size": os.path.getsize(output), "frames": len(frames)},
    )


if __name__ == "__main__":
    try:
        encode(read_spec())
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - report every Blender/Python failure
        traceback.print_exc()
        emit("ERROR", {"message": str(exc) or exc.__class__.__name__})
        sys.stdout.flush()
        sys.stderr.flush()
        sys.exit(1)
