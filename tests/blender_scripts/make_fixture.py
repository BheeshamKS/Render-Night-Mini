"""Create tiny test .blend fixtures inside Blender (test helper, never shipped)."""

from __future__ import annotations

import json
import os
import sys

import bpy


def build(spec: dict) -> None:
    bpy.ops.wm.read_homefile(use_empty=True)
    scene = bpy.context.scene
    scene.name = spec.get("scene_name", "Clip")
    scene.render.engine = "BLENDER_EEVEE"
    width, height = spec.get("resolution", [32, 24])
    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.render.resolution_percentage = 100
    if "taa_samples" in spec and hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = int(spec["taa_samples"])
    scene.render.fps = int(spec.get("fps", 24))
    scene.render.fps_base = 1.0
    scene.frame_start = int(spec.get("start", 1))
    scene.frame_end = int(spec.get("end", 5))
    scene.frame_step = int(spec.get("step", 1))
    scene.render.use_file_extension = True
    scene.render.use_overwrite = False
    scene.render.use_placeholder = True

    scene.display_settings.display_device = spec.get("display", "sRGB")
    scene.view_settings.view_transform = spec.get("view", "Standard")
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    world = bpy.data.worlds.new("TestWorld")
    scene.world = world
    background = next(node for node in world.node_tree.nodes if node.bl_idname == "ShaderNodeBackground")
    color = spec.get("color", [0.2, 0.4, 0.8])
    background.inputs[0].default_value = (color[0], color[1], color[2], 1.0)
    if "color_end" in spec:
        background.inputs[0].keyframe_insert("default_value", frame=scene.frame_start)
        end_color = spec["color_end"]
        background.inputs[0].default_value = (end_color[0], end_color[1], end_color[2], 1.0)
        background.inputs[0].keyframe_insert("default_value", frame=scene.frame_end)

    camera_data = bpy.data.cameras.new("Camera")
    camera = bpy.data.objects.new("Camera", camera_data)
    scene.collection.objects.link(camera)
    camera.location = (0.0, -5.0, 0.0)
    camera.rotation_euler = (1.5708, 0.0, 0.0)
    scene.camera = camera

    audio = spec.get("audio")
    if audio:
        # A VSE sound strip is how Blender scenes carry audio for video output.
        editor = scene.sequence_editor or scene.sequence_editor_create()
        strip = editor.strips.new_sound("Tone", audio, channel=4, frame_start=1)
        if spec.get("audio_offset"):
            strip.frame_start = int(spec["audio_offset"]) + 1
        scene.render.use_sequencer = bool(spec.get("use_sequencer", True))

    image = scene.render.image_settings
    media = spec.get("media", "IMAGE")
    if media == "VIDEO":
        image.media_type = "VIDEO"
        image.file_format = "FFMPEG"
        image.color_mode = "RGB"
        ffmpeg = scene.render.ffmpeg
        ffmpeg.format = spec.get("container", "MPEG4")
        ffmpeg.codec = spec.get("codec", "H264")
        ffmpeg.constant_rate_factor = spec.get("crf", "HIGH")
        ffmpeg.ffmpeg_preset = spec.get("preset", "GOOD")
        ffmpeg.audio_codec = spec.get("audio_codec", "AAC" if audio else "NONE")
        ffmpeg.audio_bitrate = int(spec.get("audio_bitrate", 128))
        ffmpeg.audio_mixrate = int(spec.get("audio_mixrate", 48000))
        ffmpeg.audio_channels = spec.get("audio_channels", "STEREO")
    elif media == "VSE":
        # Picture comes from a VSE image sequence strip (plus optional sound).
        image.media_type = "VIDEO"
        image.file_format = "FFMPEG"
        image.color_mode = "RGB"
        ffmpeg = scene.render.ffmpeg
        ffmpeg.format = spec.get("container", "MPEG4")
        ffmpeg.codec = spec.get("codec", "H264")
        ffmpeg.constant_rate_factor = spec.get("crf", "HIGH")
        ffmpeg.ffmpeg_preset = spec.get("preset", "GOOD")
        ffmpeg.audio_codec = spec.get("audio_codec", "AAC" if audio else "NONE")
        ffmpeg.audio_bitrate = int(spec.get("audio_bitrate", 128))
        ffmpeg.audio_mixrate = int(spec.get("audio_mixrate", 48000))
        ffmpeg.audio_channels = spec.get("audio_channels", "STEREO")
        editor = scene.sequence_editor or scene.sequence_editor_create()
        frames_dir = spec["vse_frames_dir"]
        first = os.path.join(frames_dir, "frame_0001.png")
        strip = editor.strips.new_image("Clip", first, channel=1, frame_start=1)
        count = int(spec.get("vse_frame_count", scene.frame_end - scene.frame_start + 1))
        for index in range(2, count + 1):
            strip.elements.append("frame_{:06d}.png".format(index))
        scene.render.use_sequencer = True
    else:
        image.media_type = "IMAGE"
        image.file_format = spec.get("format", "PNG")
        image.color_mode = spec.get("color_mode", "RGB")
        image.color_depth = spec.get("color_depth", "8")
        if image.file_format == "OPEN_EXR":
            image.exr_codec = "ZIP"

    scene.render.filepath = spec.get("out", "//renders/frame_")
    os.makedirs(os.path.dirname(spec["blend"]), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=spec["blend"])


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    spec = json.loads(args[0])
    build(spec)
    print("FIXTURE_OK " + spec["blend"], flush=True)
