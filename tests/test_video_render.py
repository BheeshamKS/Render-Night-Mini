from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import time
import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Slot

from render_night_mini.config import PAUSED_FILE
from render_night_mini.engine import STATE_IDLE, STATE_PAUSED, STATE_RUNNING, QueueEngine
from render_night_mini.models import FrameRange, RenderItem

from .blender_support import (
    BLENDER,
    HAS_BLENDER,
    create_fixture,
    wait_for_log,
    wait_until,
)

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
HAS_FFMPEG = bool(FFMPEG and FFPROBE)

pytestmark = pytest.mark.skipif(
    not (HAS_BLENDER and HAS_FFMPEG),
    reason="Real Blender and ffmpeg/ffprobe are needed for video tests",
)

EXPECTED_PNG = (124, 170, 231)


def make_envelope_wav(path: Path, frames: int, fps: int = 24, rate: int = 48000) -> Path:
    """Tone whose amplitude grows every frame, to identify audio sections."""

    per_frame = rate // fps
    data = bytearray()
    for frame in range(1, frames + 1):
        amplitude = 1000 + 300 * (frame - 1)
        for index in range(per_frame):
            sample = int(amplitude * math.sin(2 * math.pi * 440 * index / rate))
            data += struct.pack("<hh", sample, sample)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(data))
    return path


def probe(path: Path | str) -> dict:
    completed = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", "-count_frames", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        raise AssertionError(f"ffprobe failed for {path}: {completed.stderr}")
    info = json.loads(completed.stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    result = {
        "format": info.get("format", {}),
        "video": video,
        "audio": audio,
    }
    if video:
        result["nb_frames"] = int(video.get("nb_read_frames") or video.get("nb_frames") or 0)
        result["v_duration"] = float(video.get("duration") or info["format"].get("duration") or 0)
        result["width"] = int(video["width"])
        result["height"] = int(video["height"])
        result["fps"] = video.get("r_frame_rate")
        result["v_codec"] = video.get("codec_name")
    if audio:
        result["a_duration"] = float(audio.get("duration") or 0)
        result["a_codec"] = audio.get("codec_name")
        result["sample_rate"] = str(audio.get("sample_rate"))
        result["channels"] = int(audio.get("channels") or 0)
    return result


def video_center_pixels(path: Path | str) -> list[tuple[int, int, int]]:
    info = probe(path)
    width, height = info["width"], info["height"]
    completed = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        timeout=60,
    )
    if completed.returncode != 0:
        raise AssertionError(f"ffmpeg frame decode failed for {path}: {completed.stderr.decode(errors='replace')}")
    data = completed.stdout
    frame_size = width * height * 3
    offset_in_frame = (height // 2 * width + width // 2) * 3
    pixels = []
    for start in range(0, len(data) - frame_size + 1, frame_size):
        i = start + offset_in_frame
        pixels.append((data[i], data[i + 1], data[i + 2]))
    return pixels


def decode_audio_rms(path: Path | str) -> tuple[float, float]:
    """Return (decoded duration seconds, overall RMS of the left channel)."""

    completed = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-vn", "-f", "s16le", "-ac", "2", "-ar", "48000", "-"],
        capture_output=True,
        timeout=60,
    )
    if completed.returncode != 0:
        raise AssertionError(f"ffmpeg audio decode failed for {path}: {completed.stderr.decode(errors='replace')}")
    raw = completed.stdout
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    left = samples[0::2]
    if not left:
        return 0.0, 0.0
    rms = math.sqrt(sum(value * value for value in left) / len(left))
    return len(left) / 48000.0, rms


def expected_envelope_rms(first_frame: int, count: int) -> float:
    amplitudes = [1000 + 300 * (frame - 1) for frame in range(first_frame, first_frame + count)]
    return math.sqrt(sum((amp * amp) / 2.0 for amp in amplitudes) / len(amplitudes))


def color_close(actual, expected, tolerance: int = 6) -> bool:
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(actual, expected))


class FrameAction(QObject):
    def __init__(self, engine: QueueEngine, frame: int, action: str):
        super().__init__()
        self.engine = engine
        self.frame = frame
        self.action = action
        self.triggered = False

    @Slot(float, object)
    def on_progress(self, _fraction: float, frame: object) -> None:
        if self.triggered or frame != self.frame or self.engine.state != STATE_RUNNING:
            return
        self.triggered = True
        getattr(self.engine, self.action)()


def attach(window, engine, action: FrameAction | None = None) -> None:
    window.attach_engine(engine)
    window.set_blender_installations([{"path": BLENDER, "version": "test"}])
    if action is not None:
        engine.progress_changed.connect(action.on_progress)


def direct_render(blend: Path, output: Path) -> Path:
    """Render a reference video with plain `blender -b file -a`."""

    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    completed = subprocess.run(
        [BLENDER, "-b", str(blend), "-a"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=180,
    )
    if completed.returncode != 0 or not output.exists():
        raise AssertionError(
            "Direct Blender render failed:\n" + "\n".join((completed.stdout + completed.stderr).splitlines()[-25:])
        )
    return output


@pytest.fixture(scope="module")
def talk_blend(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("video_talk")
    wav = make_envelope_wav(root / "tone.wav", 12)
    return create_fixture(
        root,
        "clip.blend",
        media="VIDEO",
        audio=str(wav),
        audio_codec="AAC",
        container="MPEG4",
        codec="H264",
        crf="HIGH",
        preset="GOOD",
        start=1,
        end=12,
        step=1,
        fps=24,
        resolution=[32, 24],
        color=[0.2, 0.4, 0.8],
        out="//renders/clip.mp4",
    )


@pytest.fixture(scope="module")
def slow_video_blend(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("video_slow")
    wav = make_envelope_wav(root / "tone.wav", 7)
    return create_fixture(
        root,
        "slow.blend",
        media="VIDEO",
        audio=str(wav),
        audio_codec="AAC",
        container="MPEG4",
        codec="H264",
        crf="HIGH",
        preset="GOOD",
        start=1,
        end=7,
        step=1,
        fps=24,
        resolution=[192, 144],
        taa_samples=16,
        color=[0.2, 0.4, 0.8],
        out="//renders/slow.mp4",
    )


@pytest.fixture(scope="module")
def seq_blend(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("video_seq")
    return create_fixture(
        root,
        "seq.blend",
        media="VIDEO",
        audio_codec="NONE",
        container="MPEG4",
        codec="H264",
        crf="HIGH",
        preset="GOOD",
        start=1,
        end=9,
        step=2,
        fps=24,
        resolution=[32, 24],
        color=[0.2, 0.4, 0.8],
        out="//renders/seq_",
    )


@pytest.fixture(scope="module")
def p3_blend(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("video_p3")
    return create_fixture(
        root,
        "p3.blend",
        media="VIDEO",
        audio_codec="NONE",
        container="MPEG4",
        codec="H264",
        crf="HIGH",
        preset="GOOD",
        display="Display P3",
        view="Standard",
        start=1,
        end=3,
        step=1,
        fps=24,
        resolution=[32, 24],
        color=[0.2, 0.4, 0.8],
        out="//renders/p3.mp4",
    )


def run_queue(window, store, tmp_path, qapp, blend: Path, **item_kwargs) -> str:
    output_dir = tmp_path / "out"
    engine = QueueEngine(store, tmp_path / PAUSED_FILE)
    attach(window, engine)
    item = RenderItem(str(blend), output_dir=str(output_dir), **item_kwargs)
    window.file_list.set_items([item])
    qapp.processEvents()
    window.render_button.click()
    log = wait_for_log(qapp, window, "Queue finished", timeout=240)
    wait_until(qapp, lambda: engine.state == STATE_IDLE and not engine._thread.is_alive(), timeout=5)
    return log


def hidden_entries(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.name.startswith(".rnm-"))


def test_video_matches_direct_blender_render(window, store, tmp_path, qapp, talk_blend):
    reference = direct_render(talk_blend, talk_blend.parent / "renders" / "clip.mp4")
    log = run_queue(window, store, tmp_path, qapp, talk_blend, mode="default")

    out_dir = tmp_path / "out"
    result = out_dir / "clip.mp4"
    assert result.is_file()
    assert [p.name for p in out_dir.iterdir()] == ["clip.mp4"]
    assert "Intermediate frames: 16-bit PNG" in log
    assert "Encoding video: clip.mp4 (12 frames)" in log
    assert f"Video written: {result}" in log
    assert "Removed temporary frames:" in log
    assert window.file_list.rows[0].property("state") == "done"

    app = probe(result)
    ref = probe(reference)
    assert app["v_codec"] == ref["v_codec"] == "h264"
    assert app["nb_frames"] == ref["nb_frames"] == 12
    assert abs(app["v_duration"] - ref["v_duration"]) < 0.01
    assert abs(app["v_duration"] - 12 / 24) < 0.01
    assert (app["width"], app["height"]) == (ref["width"], ref["height"]) == (32, 24)
    assert app["fps"] == ref["fps"] == "24/1"

    assert app["audio"] is not None and ref["audio"] is not None
    assert app["a_codec"] == ref["a_codec"] == "aac"
    assert app["sample_rate"] == ref["sample_rate"] == "48000"
    assert app["channels"] == ref["channels"] == 2
    assert abs(app["a_duration"] - ref["a_duration"]) < 0.05
    assert app["a_duration"] >= app["v_duration"] - 0.02

    app_pixels = video_center_pixels(result)
    ref_pixels = video_center_pixels(reference)
    assert len(app_pixels) == len(ref_pixels) == 12
    for actual, expected in zip(app_pixels, ref_pixels):
        assert color_close(actual, expected, tolerance=6), (actual, expected)
        assert color_close(actual, (122, 169, 229), tolerance=5), actual

    # Audio starts at frame 1 and spans the 12 frames (envelope rises each frame).
    app_audio_duration, app_rms = decode_audio_rms(result)
    assert 0.48 <= app_audio_duration <= 0.56
    expected_rms = expected_envelope_rms(1, 12)
    assert abs(app_rms - expected_rms) / expected_rms < 0.18, (app_rms, expected_rms)


def test_clip_properties_follow_original_file(window, store, tmp_path, qapp, talk_blend):
    """A non-default range uses the matching audio section, not the start of the file."""

    log = run_queue(window, store, tmp_path, qapp, talk_blend, mode="range", ranges=[FrameRange("5", "8")])
    result = tmp_path / "out" / "clip.mp4"
    info = probe(result)
    assert info["nb_frames"] == 4
    assert abs(info["v_duration"] - 4 / 24) < 0.01
    assert info["fps"] == "24/1"
    assert info["a_codec"] == "aac"
    assert "Encoding video: clip.mp4 (4 frames)" in log

    audio_duration, rms = decode_audio_rms(result)
    assert 0.14 <= audio_duration <= 0.22
    expected = expected_envelope_rms(5, 4)
    assert abs(rms - expected) / expected < 0.18, (rms, expected)
    # Starting from frame 1 by mistake would give an RMS near 1050, far below this.
    assert rms > 1500
    for pixel in video_center_pixels(result):
        assert color_close(pixel, (122, 169, 229), tolerance=5)


def test_each_range_becomes_its_own_video_named_like_blender(window, store, tmp_path, qapp, seq_blend):
    log = run_queue(
        window,
        store,
        tmp_path,
        qapp,
        seq_blend,
        mode="ranges",
        ranges=[FrameRange("1", "5"), FrameRange("6", "9")],
    )
    out_dir = tmp_path / "out"
    names = sorted(p.name for p in out_dir.iterdir())
    assert names == ["seq_0001-0005.mp4", "seq_0006-0009.mp4"], names
    first = probe(out_dir / "seq_0001-0005.mp4")
    second = probe(out_dir / "seq_0006-0009.mp4")
    assert first["nb_frames"] == 3  # frames 1, 3, 5 (file step 2)
    assert second["nb_frames"] == 2  # frames 6, 8 (file step 2)
    assert abs(first["v_duration"] - 3 / 24) < 0.01
    assert abs(second["v_duration"] - 2 / 24) < 0.01
    assert first["audio"] is None and second["audio"] is None
    for pixel in video_center_pixels(out_dir / "seq_0001-0005.mp4"):
        assert color_close(pixel, (122, 169, 229), tolerance=5)
    for pixel in video_center_pixels(out_dir / "seq_0006-0009.mp4"):
        assert color_close(pixel, (122, 169, 229), tolerance=5)
    assert "Range 1/2: start 1, end 5, step 2 (3 frames)" in log
    assert "Range 2/2: start 6, end 9, step 2 (2 frames)" in log
    assert log.count("Video written:") == 2
    assert "Removed temporary frames:" in log
    assert hidden_entries(out_dir) == []


def test_wide_gamut_uses_exr_intermediate_and_matches_direct_render(window, store, tmp_path, qapp, p3_blend):
    reference = direct_render(p3_blend, p3_blend.parent / "renders" / "p3.mp4")
    log = run_queue(window, store, tmp_path, qapp, p3_blend, mode="default")
    result = tmp_path / "out" / "p3.mp4"
    assert "Intermediate frames: 16-bit float OpenEXR" in log
    assert hidden_entries(tmp_path / "out") == []

    app = probe(result)
    ref = probe(reference)
    assert app["nb_frames"] == ref["nb_frames"] == 3
    assert abs(app["v_duration"] - ref["v_duration"]) < 0.01
    assert app["audio"] is None and ref["audio"] is None
    app_pixels = video_center_pixels(result)
    ref_pixels = video_center_pixels(reference)
    assert len(app_pixels) == len(ref_pixels) == 3
    for actual, expected in zip(app_pixels, ref_pixels):
        # Display P3 values differ from sRGB; both paths must agree.
        assert color_close(actual, expected, tolerance=2), (actual, expected)
    assert color_close(app_pixels[0], ref_pixels[0], tolerance=2)
    assert not color_close(app_pixels[0], (122, 169, 229), tolerance=6)  # really P3, not sRGB


def test_pause_encodes_partial_video_and_resume_completes(window, store, tmp_path, qapp, slow_video_blend):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out_slow"
    engine = QueueEngine(store, paused_path)
    action = FrameAction(engine, 3, "pause")
    attach(window, engine, action)
    window.file_list.set_items(
        [RenderItem(str(slow_video_blend), mode="default", output_dir=str(out_dir))]
    )
    qapp.processEvents()
    window.render_button.click()
    assert wait_until(qapp, lambda: engine.state == STATE_PAUSED, timeout=180), window.log_output.toPlainText()
    assert action.triggered
    wait_for_log(qapp, window, "Paused at frame", timeout=5)

    paused = json.loads(paused_path.read_text(encoding="utf-8"))
    job = paused["jobs"][0]
    completed = {tuple(pair) for pair in job["completed"]}
    finished = sorted(idx for seg, idx in completed if seg == 0)
    k = len(finished)
    assert 1 <= k < 7
    assert finished == list(range(k))
    assert job["partials_ok"] is True
    assert paused["blender_path"] == BLENDER

    partial = out_dir / "slow_partial.mp4"
    final = out_dir / "slow.mp4"
    assert partial.is_file() and not final.exists()
    partial_info = probe(partial)
    assert partial_info["nb_frames"] == k
    assert abs(partial_info["v_duration"] - k / 24) < 0.02
    assert partial_info["a_codec"] == "aac"
    assert partial_info["a_duration"] > 0 and partial_info["a_duration"] <= k / 24 + 0.12
    for pixel in video_center_pixels(partial):
        assert color_close(pixel, (122, 169, 229), tolerance=5)

    job_dir = Path(job["plan"]["job_dir"])
    assert job_dir.is_dir()
    frame_files = sorted((job_dir / "seg_000").glob("frame_*.png"))
    assert len(frame_files) == k
    assert (job_dir / "seg_000.wav").is_file()
    log_paused = window.log_output.toPlainText()
    assert "Encoding partial video: slow_partial.mp4 ({} of 7 frames)".format(k) in log_paused
    assert f"Partial video written: {partial}" in log_paused

    # Resume: remaining frames are rendered, complete video written, then cleanup.
    window.render_button.click()
    log = wait_for_log(qapp, window, "Queue finished: 1 file done.", timeout=240)
    assert "Resuming queue: 1 file left." in log
    assert "Encoding video: slow.mp4 (7 frames)" in log
    assert f"Video written: {final}" in log
    assert f"Removed partial video: {partial}" in log
    assert f"Removed temporary frames: {job_dir}" in log
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=5)

    assert final.is_file()
    assert not partial.exists()
    assert not paused_path.exists()
    assert not job_dir.exists()
    assert [p.name for p in out_dir.iterdir()] == ["slow.mp4"]
    info = probe(final)
    assert info["nb_frames"] == 7
    assert abs(info["v_duration"] - 7 / 24) < 0.01
    assert info["a_codec"] == "aac"
    assert info["a_duration"] >= 7 / 24 - 0.02
    for pixel in video_center_pixels(final):
        assert color_close(pixel, (122, 169, 229), tolerance=5)
    assert window.file_list.rows[0].property("state") == "done"


def test_stop_encodes_partial_video_then_removes_temp_frames(window, store, tmp_path, qapp, slow_video_blend):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out_stop_video"
    engine = QueueEngine(store, paused_path)
    action = FrameAction(engine, 3, "stop")
    attach(window, engine, action)
    window.file_list.set_items(
        [RenderItem(str(slow_video_blend), mode="default", output_dir=str(out_dir))]
    )
    qapp.processEvents()
    window.render_button.click()
    assert wait_until(qapp, lambda: action.triggered, timeout=180), window.log_output.toPlainText()
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=60), window.log_output.toPlainText()
    log = wait_for_log(qapp, window, "Stopped.", timeout=5)

    assert "Queue finished" not in log
    assert not paused_path.exists()
    partial = out_dir / "slow_partial.mp4"
    final = out_dir / "slow.mp4"
    assert partial.is_file()
    assert not final.exists()
    added = [p.name for p in out_dir.iterdir() if p.name.startswith(".rnm-")]
    assert added == []
    # Completed frames are deleted only after the partial video is written.
    assert "Partial video written:" in log
    assert "Removed temporary frames:" in log
    assert "Temporary frames kept at:" not in log

    # Find how many frames were confirmed when Stop was pressed.
    line = next(l for l in log.splitlines() if "Encoding partial video: slow_partial.mp4 (" in l)
    k = int(line.split("(")[1].split(" ")[0])
    assert 1 <= k <= 6
    info = probe(partial)
    assert info["nb_frames"] == k
    assert abs(info["v_duration"] - k / 24) < 0.02
    assert info["a_codec"] == "aac"
    for pixel in video_center_pixels(partial):
        assert color_close(pixel, (122, 169, 229), tolerance=5)
    assert window.render_button.isEnabled() is True
    assert window.file_list.rows[0].property("state") == ""


def test_stop_while_paused_removes_temp_frames_after_partial_was_written(
    window, store, tmp_path, qapp, slow_video_blend
):
    paused_path = tmp_path / PAUSED_FILE
    out_dir = tmp_path / "out_paused_stop_video"
    engine = QueueEngine(store, paused_path)
    action = FrameAction(engine, 3, "pause")
    attach(window, engine, action)
    window.file_list.set_items([RenderItem(str(slow_video_blend), mode="default", output_dir=str(out_dir))])
    qapp.processEvents()
    window.render_button.click()
    assert wait_until(qapp, lambda: engine.state == STATE_PAUSED, timeout=180), window.log_output.toPlainText()
    wait_for_log(qapp, window, "Partial video written:", timeout=5)
    partial = out_dir / "slow_partial.mp4"
    assert partial.is_file()
    job_dir = Path(json.loads(paused_path.read_text(encoding="utf-8"))["jobs"][0]["plan"]["job_dir"])
    assert job_dir.is_dir()
    assert window.render_button.text() == "Resume"

    window.stop_button.click()
    qapp.processEvents()
    assert engine.state == STATE_IDLE
    assert wait_for_log(qapp, window, "Stopped.", timeout=5)
    assert window.render_button.text() == "Render"
    assert not paused_path.exists()
    assert partial.is_file()
    assert not job_dir.exists()
    assert not (out_dir / "slow.mp4").exists()
    assert "Temporary frames kept at:" not in window.log_output.toPlainText()
    assert window.file_list.rows[0].property("state") == ""
    assert hidden_entries(out_dir) == []


def test_encoding_failure_keeps_temp_frames_and_reports_where(tmp_path, store, qapp):
    root = tmp_path / "bad_fixture"
    blend = create_fixture(
        root,
        "bad.blend",
        media="VIDEO",
        audio_codec="NONE",
        container="WEBM",
        codec="H264",  # invalid combination: makes the encoder fail after frames render
        crf="HIGH",
        preset="GOOD",
        start=1,
        end=3,
        step=1,
        fps=24,
        resolution=[32, 24],
        color=[0.2, 0.4, 0.8],
        out="//renders/bad.webm",
    )
    out_dir = tmp_path / "bad_out"
    from render_night_mini.ui.main_window import MainWindow

    win = MainWindow(store)
    win.show()
    qapp.processEvents()
    engine = QueueEngine(store, tmp_path / PAUSED_FILE)
    attach(win, engine)
    win.file_list.set_items([RenderItem(str(blend), mode="default", output_dir=str(out_dir))])
    qapp.processEvents()
    try:
        win.render_button.click()
        log = wait_for_log(qapp, win, "Queue finished", timeout=240)
        wait_until(qapp, lambda: engine.state == STATE_IDLE and not engine._thread.is_alive(), timeout=5)
        row_state = win.file_list.rows[0].property("state")
    finally:
        win.close()
        win.deleteLater()
        qapp.processEvents()

    assert "Failed: bad.blend" in log
    assert "Video encode failed for bad.webm" in log
    assert "Temporary frames kept at: " in log
    assert "Intermediate frames: 16-bit PNG" in log
    # The broken partial output from the failed encode must not remain.
    assert not (out_dir / "bad.webm").exists()
    kept = hidden_entries(out_dir)
    assert len(kept) == 1
    job_dir = kept[0]
    frames = sorted((job_dir / "seg_000").glob("frame_*.png"))
    assert len(frames) == 3
    kept_line = next(l for l in log.splitlines() if "Temporary frames kept at: " in l)
    assert str(job_dir) in kept_line
    assert row_state == "failed"
    assert "removed" not in kept_line.lower()
    shutil.rmtree(job_dir, ignore_errors=True)
