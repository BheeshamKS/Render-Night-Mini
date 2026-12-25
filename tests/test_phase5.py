from __future__ import annotations

import os
import stat
import time
import wave
from datetime import datetime

import pytest
from PySide6.QtCore import QObject, Slot

import render_night_mini.power as power
import render_night_mini.sound as sound
from render_night_mini.config import PAUSED_FILE
from render_night_mini.engine import STATE_IDLE, STATE_PAUSED, STATE_RUNNING, QueueEngine
from render_night_mini.models import RenderItem
from render_night_mini.stay_awake import StayAwake
from render_night_mini.ui.main_window import MainWindow

from .blender_support import BLENDER, HAS_BLENDER, create_fixture, wait_for_log, wait_until

pytestmark = pytest.mark.skipif(not HAS_BLENDER, reason="Blender is not installed")


# --------------------------------------------------------------------- fakes
class FakeStayAwake:
    def __init__(self):
        self.acquires = 0
        self.releases = 0
        self.active = False

    def acquire(self) -> bool:
        self.acquires += 1
        self.active = True
        return True

    def release(self) -> None:
        self.releases += 1
        self.active = False


class FakeProc:
    def __init__(self, poll_result=None):
        self.returncode = poll_result
        self.terminated = False
        self.killed = False
        self.waits = 0

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.waits += 1
        return self.returncode


class FakeKernel32:
    def __init__(self):
        self.calls: list[int] = []

    def SetThreadExecutionState(self, flags: int) -> int:
        self.calls.append(flags)
        return 1


class FakeEngine:
    pass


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


@pytest.fixture(scope="module")
def fast_blend(tmp_path_factory):
    directory = tmp_path_factory.mktemp("phase5_fast")
    return create_fixture(
        directory,
        "one.blend",
        media="IMAGE",
        format="PNG",
        out="//renders/frame_",
        start=1,
        end=1,
        step=1,
        resolution=[32, 24],
        color=[0.2, 0.4, 0.8],
    )


@pytest.fixture(scope="module")
def slow_blend(tmp_path_factory):
    directory = tmp_path_factory.mktemp("phase5_slow")
    return create_fixture(
        directory,
        "slow.blend",
        media="IMAGE",
        format="PNG",
        out="//renders/frame_",
        start=1,
        end=4,
        step=1,
        resolution=[192, 144],
        taa_samples=16,
        color=[0.2, 0.4, 0.8],
    )


def attach(window, engine, action: FrameAction | None = None) -> None:
    window.attach_engine(engine)
    window.set_blender_installations([{"path": BLENDER, "version": "test"}])
    if action is not None:
        engine.progress_changed.connect(action.on_progress)


def start_queue(window, qapp, blend, tmp_path, *, failed_extra: bool = False) -> None:
    items = []
    if failed_extra:
        broken = tmp_path / "broken.blend"
        broken.write_bytes(b"not a blend file")
        items.append(RenderItem(str(broken), mode="default", output_dir=str(tmp_path / "out_bad")))
    items.append(RenderItem(str(blend), mode="single", single_frame="1", output_dir=str(tmp_path / "out")))
    window.file_list.set_items(items)
    qapp.processEvents()
    window.render_button.click()


# ------------------------------------------------------------- power dry run
def test_power_commands_and_dry_run(monkeypatch):
    assert power.shutdown_command("win32") == ["shutdown", "/s", "/t", "0"]
    assert power.shutdown_command("linux") == ["systemctl", "poweroff"]
    mac = power.shutdown_command("darwin")
    assert mac[0] == "osascript" and "shut down" in mac[-1]
    for platform in ("linux", "darwin", "win32"):
        for command in power.shutdown_commands(platform):
            assert isinstance(command, list) and command

    def forbidden_run(*args, **kwargs):  # a real shutdown must never run here
        raise AssertionError("subprocess.run must not be called in dry-run mode")

    monkeypatch.setattr(power.subprocess, "run", forbidden_run)
    dry = power.perform_shutdown(dry_run=True)
    assert dry["dry_run"] is True and dry["ok"] is True
    assert dry["command"] == power.shutdown_command()
    monkeypatch.setenv(power.DRY_RUN_ENV, "1")
    assert power.is_dry_run() is True
    assert power.perform_shutdown()["dry_run"] is True
    monkeypatch.setenv(power.DRY_RUN_ENV, "0")
    assert power.is_dry_run() is False


def test_power_real_command_path_uses_argument_lists(monkeypatch):
    calls = []

    class Completed:
        returncode = 0
        stderr = ""

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return Completed()

    monkeypatch.setattr(power.subprocess, "run", fake_run)
    result = power.perform_shutdown(dry_run=False)
    assert result["ok"] is True and result["dry_run"] is False
    assert calls and calls[0][0] == power.shutdown_command()
    assert calls[0][1]["shell"] is False

    # If the first command is missing, try the fallback command.
    calls.clear()

    def missing_first(command, **kwargs):
        if len(calls) == 0:
            calls.append((command, kwargs))
            raise FileNotFoundError("systemctl not found")
        calls.append((command, kwargs))
        return Completed()

    monkeypatch.setattr(power.subprocess, "run", missing_first)
    result = power.perform_shutdown(dry_run=False)
    assert result["ok"] is True
    assert len(calls) == 2
    assert calls[1][0] == power.shutdown_commands()[-1]


# ---------------------------------------------------------------- stay awake
def test_stay_awake_linux_inhibitor_lifecycle(monkeypatch):
    monkeypatch.delenv("RNM_DISABLE_STAY_AWAKE", raising=False)
    procs: list[FakeProc] = []

    def fake_popen(command, **kwargs):
        proc = FakeProc()
        procs.append(proc)
        procs[-1].command = command
        procs[-1].kwargs = kwargs
        return proc

    awake = StayAwake(
        platform_name="linux",
        popen=fake_popen,
        which=lambda name: f"/usr/bin/{name}",
        respect_env=False,
    )
    assert awake.acquire() is True
    assert awake.active is True
    assert len(procs) == 1
    command = procs[0].command
    assert command[0] == "/usr/bin/systemd-inhibit"
    assert "--what=idle:sleep" in command
    assert command[-2:] == ["sleep", "infinity"]
    assert procs[0].kwargs["shell"] is False
    # A second acquire does not start a second inhibitor.
    assert awake.acquire() is True and len(procs) == 1
    awake.release()
    assert awake.active is False
    assert procs[0].terminated is True
    awake.release()  # idempotent


def test_stay_awake_windows_and_macos_backends(monkeypatch):
    monkeypatch.delenv("RNM_DISABLE_STAY_AWAKE", raising=False)
    api = FakeKernel32()
    awake = StayAwake(platform_name="win32", kernel32=api, respect_env=False)
    assert awake.acquire() is True
    assert api.calls == [0x80000000 | 0x00000001]
    assert awake.active is True
    awake.acquire()
    assert api.calls == [0x80000000 | 0x00000001]  # already active
    awake.release()
    assert api.calls[-1] == 0x80000000
    assert awake.active is False

    procs: list[FakeProc] = []

    def fake_popen(command, **kwargs):
        proc = FakeProc()
        proc.command = command
        procs.append(proc)
        return proc

    awake = StayAwake(
        platform_name="darwin",
        popen=fake_popen,
        which=lambda name: "/usr/bin/caffeinate" if name == "caffeinate" else None,
        respect_env=False,
    )
    assert awake.acquire() is True
    assert procs[0].command[:2] == ["/usr/bin/caffeinate", "-i"]
    assert "-w" in procs[0].command and str(os.getpid()) in procs[0].command
    awake.release()
    assert procs[0].terminated is True


def test_stay_awake_env_disable_skips_real_inhibitor(monkeypatch):
    monkeypatch.setenv("RNM_DISABLE_STAY_AWAKE", "1")

    def forbidden_popen(*args, **kwargs):
        raise AssertionError("no inhibitor process should start when disabled")

    awake = StayAwake(platform_name="linux", popen=forbidden_popen)
    assert awake.acquire() is True
    assert awake.active is True
    awake.release()
    assert awake.active is False


# --------------------------------------------------------------------- sound
def test_todung_asset_is_short_and_loud():
    path = sound.sound_asset_path()
    assert path.is_file()
    with wave.open(str(path)) as handle:
        frames = handle.getnframes()
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(frames)
    duration = frames / rate
    assert 0.15 <= duration <= 0.8
    assert channels in (1, 2) and width == 2
    values = []
    step = channels * width
    for offset in range(0, len(raw), step):
        values.append(int.from_bytes(raw[offset : offset + 2], "little", signed=True))
    assert max(abs(v) for v in values) >= 25000  # loud


def test_sound_player_respects_disable_flag(monkeypatch):
    monkeypatch.setenv("RNM_DISABLE_SOUND", "1")

    def forbidden_popen(*args, **kwargs):
        raise AssertionError("sound must not start when disabled")

    monkeypatch.setattr(sound.subprocess, "Popen", forbidden_popen)
    assert sound.play_todung() is False
    assert sound.player_command("win32", sound.sound_asset_path()) is None

    monkeypatch.delenv("RNM_DISABLE_SOUND", raising=False)
    monkeypatch.setattr(sound.shutil, "which", lambda name: "/usr/bin/pw-play" if name == "pw-play" else None)
    calls = []

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs))
        return FakeProc()

    monkeypatch.setattr(sound.subprocess, "Popen", fake_popen)
    assert sound.play_todung() is True
    assert calls[0][0][0] == "/usr/bin/pw-play"
    assert calls[0][0][1] == str(sound.sound_asset_path())
    assert calls[0][1]["shell"] is False


# ------------------------------------------------------- UI: finish features
def test_finish_acquires_and_releases_stay_awake_and_history_reloads(window, store, tmp_path, qapp, fast_blend):
    awake = FakeStayAwake()
    window.stay_awake = awake
    played = []
    window.sound_player = lambda: played.append(True)
    window.sound_check.setChecked(False)
    engine = QueueEngine(store, tmp_path / PAUSED_FILE)
    attach(window, engine)
    out_dir = tmp_path / "history_out"
    item = RenderItem(
        str(fast_blend),
        checked=True,
        mode="single",
        single_frame="1",
        output_dir=str(out_dir),
    )
    window.file_list.set_items([item])
    qapp.processEvents()
    window.render_button.click()
    log = wait_for_log(qapp, window, "Queue finished: 1 file done.", timeout=120)
    wait_until(qapp, lambda: engine.state == STATE_IDLE and not engine._thread.is_alive(), timeout=5)
    assert awake.acquires == 1
    assert awake.releases >= 1
    assert awake.active is False
    assert played == []  # sound off
    assert "Queue finished" in log

    # History stored the files, frame settings, folder and date, and the
    # dropdown reloads it without starting a queue.
    entries = store.history_entries()
    assert len(entries) == 1
    saved = entries[0]
    datetime.fromisoformat(saved.created_at)
    assert len(saved.items) == 1
    assert saved.items[0].path == str(fast_blend)
    assert saved.items[0].mode == "single" and saved.items[0].single_frame == "1"
    assert saved.items[0].output_dir == str(out_dir)
    assert window.history_combo.count() == 2
    window.history_combo.activated.emit(1)
    qapp.processEvents()
    loaded = window.file_list.items()
    assert len(loaded) == 1
    assert loaded[0].path == str(fast_blend)
    assert loaded[0].output_dir == str(out_dir)
    assert loaded[0].mode == "single" and loaded[0].single_frame == "1"
    assert engine.state == STATE_IDLE
    assert window.render_button.isEnabled() is True
    assert "Loaded saved queue" in window.log_output.toPlainText()


def test_sound_plays_once_for_each_finished_file_including_failed(window, store, tmp_path, qapp, fast_blend):
    window.stay_awake = FakeStayAwake()
    calls = []
    window.sound_player = lambda: calls.append(time.time())
    window.sound_check.setChecked(True)
    engine = QueueEngine(store, tmp_path / PAUSED_FILE)
    attach(window, engine)
    start_queue(window, qapp, fast_blend, tmp_path, failed_extra=True)
    log = wait_for_log(qapp, window, "Queue finished", timeout=120)
    wait_until(qapp, lambda: engine.state == STATE_IDLE and not engine._thread.is_alive(), timeout=5)
    assert "1 done, 1 failed" in log
    assert len(calls) == 2
    assert window.file_list.rows[0].property("state") == "failed"
    assert window.file_list.rows[1].property("state") == "done"


# ---------------------------------------------------------- shutdown countdown
def _setup_shutdown(window, store, tmp_path, seconds=1):
    calls = []

    def fake_shutdown():
        calls.append(time.time())
        return {"dry_run": True, "ok": True, "command": power.shutdown_command(), "error": None}

    window.shutdown_handler = fake_shutdown
    window.shutdown_countdown_seconds = seconds
    window.shutdown_check.setChecked(True)
    engine = QueueEngine(store, tmp_path / PAUSED_FILE)
    attach(window, engine)
    return engine, calls


def test_shutdown_timeout_triggers_after_countdown(window, store, tmp_path, qapp, fast_blend):
    assert window.shutdown_countdown_seconds == 10
    assert MainWindow.SHUTDOWN_DEFAULT_SECONDS == 10
    assert window.is_shutdown_countdown_active() is False
    engine, calls = _setup_shutdown(window, store, tmp_path, seconds=1)
    start_queue(window, qapp, fast_blend, tmp_path)
    wait_for_log(qapp, window, "Queue finished: 1 file done.", timeout=120)
    assert wait_until(qapp, lambda: window.shutdown_overlay.isVisible(), timeout=2)
    assert window.shutdown_countdown_label.text() == "Shutting down in 1 second"
    assert window.shutdown_cancel_button.text() == "Do not shut down"
    assert window.shutdown_cancel_button.minimumHeight() >= 50
    assert "Queue finished. Shutting down in 1 second." in window.log_output.toPlainText()
    assert calls == []  # not before the countdown ends
    assert wait_until(qapp, lambda: len(calls) == 1, timeout=5), window.log_output.toPlainText()
    assert window.is_shutdown_countdown_active() is False
    assert window.shutdown_overlay.isVisible() is False
    assert window._shutdown_timer.isActive() is False
    assert "Shutdown dry run: would run" in window.log_output.toPlainText()
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=2)


def test_shutdown_cancel_button_prevents_shutdown(window, store, tmp_path, qapp, fast_blend):
    engine, calls = _setup_shutdown(window, store, tmp_path, seconds=1)
    start_queue(window, qapp, fast_blend, tmp_path)
    wait_for_log(qapp, window, "Queue finished: 1 file done.", timeout=120)
    assert wait_until(qapp, lambda: window.shutdown_overlay.isVisible(), timeout=2)
    window.shutdown_cancel_button.click()
    qapp.processEvents()
    assert window.shutdown_overlay.isVisible() is False
    assert window.is_shutdown_countdown_active() is False
    assert window._shutdown_timer.isActive() is False
    assert "Shutdown cancelled." in window.log_output.toPlainText()
    deadline = time.time() + 1.4
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert calls == []
    assert window.shutdown_overlay.isVisible() is False
    engine.cancel = None


def test_shutdown_countdown_still_runs_when_a_file_failed(window, store, tmp_path, qapp, fast_blend):
    engine, calls = _setup_shutdown(window, store, tmp_path, seconds=1)
    start_queue(window, qapp, fast_blend, tmp_path, failed_extra=True)
    wait_for_log(qapp, window, "Queue finished", timeout=120)
    assert window.file_list.rows[0].property("state") == "failed"
    assert wait_until(qapp, lambda: window.shutdown_overlay.isVisible(), timeout=2)
    assert wait_until(qapp, lambda: len(calls) == 1, timeout=5), window.log_output.toPlainText()
    assert window.shutdown_overlay.isVisible() is False


def test_stop_and_pause_prevent_shutdown_and_release_stay_awake(window, store, tmp_path, qapp, slow_blend):
    awake = FakeStayAwake()
    window.stay_awake = awake
    engine, calls = _setup_shutdown(window, store, tmp_path, seconds=1)
    window.file_list.set_items([RenderItem(str(slow_blend), mode="default", output_dir=str(tmp_path / "stop_out"))])
    qapp.processEvents()

    # Pause mid-render: stay-awake is released and no countdown starts.
    pause_action = FrameAction(engine, 2, "pause")
    engine.progress_changed.connect(pause_action.on_progress)
    window.render_button.click()
    assert wait_until(qapp, lambda: awake.acquires >= 1, timeout=10)
    assert awake.active is True
    assert wait_until(qapp, lambda: engine.state == STATE_PAUSED, timeout=120), window.log_output.toPlainText()
    wait_for_log(qapp, window, "Paused at frame", timeout=5)
    assert awake.active is False and awake.releases >= 1
    wait_until(qapp, lambda: window.render_button.text() == "Resume", timeout=5)
    deadline = time.time() + 1.3
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert calls == []
    assert window.shutdown_overlay.isVisible() is False

    # Stop while paused: still no shutdown.
    window.stop_button.click()
    qapp.processEvents()
    wait_for_log(qapp, window, "Stopped.", timeout=5)
    assert engine.state == STATE_IDLE
    deadline = time.time() + 1.3
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert calls == []
    assert window.shutdown_overlay.isVisible() is False
    assert awake.active is False

    # Stop while running: no shutdown, stay-awake released.
    stop_action = FrameAction(engine, 2, "stop")
    engine.progress_changed.connect(stop_action.on_progress)
    window.render_button.click()
    assert wait_until(qapp, lambda: awake.acquires >= 2, timeout=10)
    assert wait_until(qapp, lambda: engine.state == STATE_IDLE, timeout=60), window.log_output.toPlainText()
    assert wait_until(qapp, lambda: stop_action.triggered, timeout=2)
    assert awake.active is False
    deadline = time.time() + 1.3
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert calls == []
    assert window.shutdown_overlay.isVisible() is False
    assert "Queue finished. Shutting down" not in window.log_output.toPlainText()


def test_closing_during_countdown_cancels_shutdown(store, tmp_path, qapp, fast_blend):
    win = MainWindow(store)
    win.show()
    qapp.processEvents()
    calls = []
    win.shutdown_handler = lambda: calls.append(True) or {"dry_run": True, "ok": True, "command": ["x"], "error": None}
    win.shutdown_countdown_seconds = 1
    win.shutdown_check.setChecked(True)
    engine = QueueEngine(store, tmp_path / PAUSED_FILE)
    attach(win, engine)
    start_queue(win, qapp, fast_blend, tmp_path)
    wait_for_log(qapp, win, "Queue finished: 1 file done.", timeout=120)
    assert wait_until(qapp, lambda: win.shutdown_overlay.isVisible(), timeout=2)
    win.close()
    qapp.processEvents()
    assert win._shutdown_timer.isActive() is False
    assert win.shutdown_overlay.isVisible() is False
    deadline = time.time() + 1.4
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert calls == []
    win.deleteLater()
    qapp.processEvents()
