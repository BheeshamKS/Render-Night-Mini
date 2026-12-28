"""Shutdown notification, chime and 30-second countdown tests.

Every test runs offscreen with a fake notification service or a fake
desktop-notifier backend. No real notification is sent and no sound plays.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
import wave
from array import array
from typing import Any

import pytest
from PySide6.QtCore import QObject, Signal

import render_night_mini.notifications as notifications
import render_night_mini.power as power
import render_night_mini.sound as sound
from render_night_mini.config import SettingsStore
from render_night_mini.ui.main_window import MainWindow


def pump(qapp, milliseconds: int = 0) -> None:
    if not milliseconds:
        qapp.processEvents()
        return
    deadline = time.monotonic() + milliseconds / 1000.0
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)


def wait_until(qapp, predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(predicate())


class FakeNotificationService(QObject):
    cancel_requested = Signal()
    send_failed = Signal(str)
    permission_failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.permission_calls = 0
        self.permission_error: str | None = None
        self.sent_seconds: list[int] = []
        self.clear_calls = 0
        self.fail_send: str | None = None
        self.active = False

    def request_permission(self) -> None:
        self.permission_calls += 1
        if self.permission_error:
            raise RuntimeError(self.permission_error)

    def show_shutdown_countdown(self, seconds: int) -> None:
        self.sent_seconds.append(int(seconds))
        if self.fail_send:
            raise RuntimeError(self.fail_send)
        self.active = True

    def clear_shutdown_notification(self) -> None:
        self.clear_calls += 1
        self.active = False

    def press_notification_button(self) -> None:
        self.active = False
        self.cancel_requested.emit()

    def dismiss_notification(self) -> None:
        self.active = False

    def emit_send_failure(self, message: str) -> None:
        self.send_failed.emit(message)

    def emit_permission_failure(self, message: str) -> None:
        self.permission_failed.emit(message)


class FakeDesktopNotifier:
    def __init__(self):
        self.permission_calls = 0
        self.permission_error: str | None = None
        self.calls: list[dict[str, Any]] = []
        self.cleared: list[str] = []
        self.failure: str | None = None
        self.failure_swallowed = True
        self.press_button_later = False
        self._next = 0
        self._logger = logging.getLogger("desktop_notifier.backends.fake")

    async def request_authorisation(self) -> bool:
        self.permission_calls += 1
        if self.permission_error:
            raise OSError(self.permission_error)
        return True

    async def send(self, **kwargs) -> str:
        self.calls.append(kwargs)
        if self.failure:
            if self.failure_swallowed:
                try:
                    raise RuntimeError(self.failure)
                except RuntimeError:
                    self._logger.warning("Notification failed", exc_info=True)
                return "not-dispatched"
            raise OSError(self.failure)
        self._next += 1
        kwargs["on_dispatched"]()
        if self.press_button_later:
            loop = asyncio.get_running_loop()
            loop.call_later(0.01, kwargs["buttons"][0].on_pressed)
        return f"notification-{self._next}"

    async def clear(self, identifier: str) -> None:
        self.cleared.append(identifier)


def make_service(monkeypatch, backend):
    monkeypatch.setenv(notifications.DISABLE_ENV, "0")
    service = notifications.NotificationService(notifier_factory=lambda: backend)
    cancelled: list[bool] = []
    send_errors: list[str] = []
    permission_errors: list[str] = []
    service.cancel_requested.connect(lambda: cancelled.append(True))
    service.send_failed.connect(lambda message: send_errors.append(message))
    service.permission_failed.connect(lambda message: permission_errors.append(message))
    return service, cancelled, send_errors, permission_errors


@pytest.fixture
def notifier():
    return FakeNotificationService()


@pytest.fixture
def shutdown_window(qapp, tmp_path, notifier):
    window = MainWindow(SettingsStore(tmp_path / "settings.json"), notification_service=notifier)
    window.show()
    qapp.processEvents()
    yield window
    window.cancel_shutdown_countdown(log=False)
    window.close()
    window.deleteLater()
    qapp.processEvents()


# ------------------------------------------------------------------ service
def test_notification_service_sends_critical_action_without_sound(qapp, monkeypatch):
    backend = FakeDesktopNotifier()
    service, cancelled, send_errors, _permission_errors = make_service(monkeypatch, backend)
    try:
        service.show_shutdown_countdown(30)
        assert wait_until(qapp, lambda: len(backend.calls) == 1), send_errors
        call = backend.calls[0]
        assert call["title"] == "Render finished."
        assert call["message"] == "Shutting down in 30 seconds."
        assert call["urgency"] == notifications.Urgency.Critical
        assert call["sound"] is None
        assert call["timeout"] == -1
        assert [button.title for button in call["buttons"]] == ["Do not shut down"]
        assert call["on_dismissed"] is not None
        assert send_errors == []

        service.clear_shutdown_notification()
        assert wait_until(qapp, lambda: backend.cleared == ["notification-1"])

        service.show_shutdown_countdown(30)
        assert wait_until(qapp, lambda: len(backend.calls) == 2), send_errors
        backend.calls[1]["on_dismissed"]()
        pump(qapp, 50)
        assert cancelled == []  # dismissal never cancels
        backend.calls[1]["buttons"][0].on_pressed()
        assert wait_until(qapp, lambda: cancelled == [True])
        assert backend.cleared == ["notification-1"]
    finally:
        service.stop()


def test_notification_service_requests_permission_and_reports_errors(qapp, monkeypatch):
    backend = FakeDesktopNotifier()
    service, _cancelled, _send_errors, permission_errors = make_service(monkeypatch, backend)
    try:
        service.request_permission()
        assert wait_until(qapp, lambda: backend.permission_calls == 1)
        assert permission_errors == []
        backend.permission_error = "denied by test"
        service.request_permission()
        assert wait_until(
            qapp, lambda: permission_errors and "denied by test" in permission_errors[0]
        )
    finally:
        service.stop()


def test_notification_service_reports_swallowed_send_failure(qapp, monkeypatch):
    backend = FakeDesktopNotifier()
    backend.failure = "no notification daemon"
    service, _cancelled, send_errors, _permission_errors = make_service(monkeypatch, backend)
    try:
        service.show_shutdown_countdown(30)
        assert wait_until(qapp, lambda: len(send_errors) == 1)
        assert "Notification failed" in send_errors[0]
        assert "RuntimeError: no notification daemon" in send_errors[0]
    finally:
        service.stop()


def test_real_service_bridges_failure_and_button_to_window(qapp, tmp_path, monkeypatch):
    backend = FakeDesktopNotifier()
    service, _cancelled, _send_errors, _permission_errors = make_service(monkeypatch, backend)
    window = MainWindow(SettingsStore(tmp_path / "settings.json"), notification_service=service)
    chimes: list[bool] = []
    window.shutdown_chime_player = lambda: chimes.append(True)
    window.show()
    qapp.processEvents()
    try:
        backend.failure = "no notification daemon"
        window.shutdown_check.setChecked(True)
        assert wait_until(qapp, lambda: backend.permission_calls == 1)
        window.start_shutdown_countdown()
        assert wait_until(
            qapp,
            lambda: "Shutdown notification failed" in window.log_output.toPlainText(),
        )
        assert "RuntimeError: no notification daemon" in window.log_output.toPlainText()
        assert window.shutdown_overlay.isVisible()
        assert window.is_shutdown_countdown_active()
        assert len(chimes) == 1

        backend.failure = None
        backend.press_button_later = True
        window.start_shutdown_countdown()
        assert wait_until(qapp, lambda: window.shutdown_overlay.isVisible() is False)
        assert window._shutdown_timer.isActive() is False
        assert window._shutdown_chime_timer.isActive() is False
        assert "Shutdown cancelled." in window.log_output.toPlainText()
        assert len(chimes) == 2
    finally:
        window.cancel_shutdown_countdown(log=False)
        window.close()
        window.deleteLater()
        service.stop()
        qapp.processEvents()


def test_notification_service_respects_disable_env(qapp, monkeypatch):
    monkeypatch.setenv(notifications.DISABLE_ENV, "1")
    called: list[bool] = []

    def factory():
        called.append(True)
        raise AssertionError("a real notifier must not be created when disabled")

    service = notifications.NotificationService(notifier_factory=factory)
    errors: list[str] = []
    service.send_failed.connect(lambda message: errors.append(message))
    service.permission_failed.connect(lambda message: errors.append(message))
    try:
        service.request_permission()
        service.show_shutdown_countdown(30)
        service.clear_shutdown_notification()
        pump(qapp, 30)
        assert called == []
        assert errors == []
        assert service._thread is None
    finally:
        service.stop()


# ------------------------------------------------------------- sound asset
def test_shutdown_chime_asset_is_soft_and_different_from_todung():
    path = sound.shutdown_chime_asset_path()
    assert path.is_file()
    assert path != sound.sound_asset_path()
    with wave.open(str(path)) as handle:
        frames = handle.getnframes()
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(frames)
    assert channels == 1 and width == 2
    assert 0.6 <= frames / rate <= 1.5
    samples = array("h")
    samples.frombytes(raw)
    peak = max(abs(value) for value in samples)
    rms = math.sqrt(sum(value * value for value in samples) / len(samples))
    assert 6000 <= peak <= 14000  # soft: at most about 43% of full scale
    assert rms <= 4500
    assert path.read_bytes() != sound.sound_asset_path().read_bytes()


def test_shutdown_chime_player_uses_bundled_asset_and_respects_disable(monkeypatch):
    monkeypatch.setenv("RNM_DISABLE_SOUND", "1")

    def forbidden_popen(*args, **kwargs):
        raise AssertionError("sound must not start when disabled")

    monkeypatch.setattr(sound.subprocess, "Popen", forbidden_popen)
    assert sound.play_shutdown_chime() is False

    monkeypatch.delenv("RNM_DISABLE_SOUND", raising=False)
    monkeypatch.setattr(
        sound.shutil, "which", lambda name: "/usr/bin/pw-play" if name == "pw-play" else None
    )
    calls = []

    class Proc:
        def poll(self):
            return 0

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs))
        return Proc()

    monkeypatch.setattr(sound.subprocess, "Popen", fake_popen)
    assert sound.play_shutdown_chime() is True
    assert calls[0][0][0] == "/usr/bin/pw-play"
    assert calls[0][0][1] == str(sound.shutdown_chime_asset_path())
    assert calls[0][1]["shell"] is False


# ------------------------------------------------------------------ window
def test_shutdown_defaults_and_permission_requested_on_first_check(shutdown_window, notifier):
    window = shutdown_window
    assert window.shutdown_countdown_seconds == 30
    assert MainWindow.SHUTDOWN_DEFAULT_SECONDS == 30
    assert window.shutdown_countdown_label.text() == "Shutting down in 30 seconds"
    assert window.shutdown_cancel_button.text() == "Do not shut down"
    assert window._shutdown_chime_timer.interval() == 5000
    assert notifier.permission_calls == 0

    window.shutdown_check.setChecked(True)
    assert notifier.permission_calls == 1
    window.shutdown_check.setChecked(False)
    window.shutdown_check.setChecked(True)
    assert notifier.permission_calls == 1

    window.start_shutdown_countdown()
    assert notifier.sent_seconds == [30]
    assert notifier.permission_calls == 1  # permission was requested when checked, not at finish


def test_permission_request_failure_is_logged_and_not_repeated(shutdown_window, notifier):
    window = shutdown_window
    notifier.permission_error = "notification worker failed"
    window.shutdown_check.setChecked(True)
    assert notifier.permission_calls == 1
    assert "Notification permission request failed: notification worker failed" in (
        window.log_output.toPlainText()
    )
    window.shutdown_check.setChecked(False)
    window.shutdown_check.setChecked(True)
    assert notifier.permission_calls == 1


def test_countdown_notification_chime_and_dry_run_shutdown(
    shutdown_window, notifier, qapp, monkeypatch
):
    window = shutdown_window
    monkeypatch.setenv(power.DRY_RUN_ENV, "1")

    def forbidden_run(*args, **kwargs):
        raise AssertionError("a real shutdown command must not run in a dry run")

    monkeypatch.setattr(power.subprocess, "run", forbidden_run)
    window.shutdown_handler = lambda: power.perform_shutdown(dry_run=True)
    chimes: list[float] = []
    window.shutdown_chime_player = lambda: chimes.append(time.monotonic())

    window.shutdown_check.setChecked(True)
    assert notifier.permission_calls == 1
    window.start_shutdown_countdown()

    assert window.shutdown_overlay.isVisible()
    assert window.is_shutdown_countdown_active()
    assert window._shutdown_remaining == 30
    assert window.shutdown_countdown_label.text() == "Shutting down in 30 seconds"
    assert notifier.sent_seconds == [30]
    assert len(chimes) == 1  # chime at countdown start
    assert window._shutdown_chime_timer.isActive()
    assert window._shutdown_chime_timer.interval() == 5000

    # Prove the chime repeats while the timer runs without waiting five seconds.
    window._shutdown_chime_timer.setInterval(40)
    assert wait_until(qapp, lambda: len(chimes) >= 3, timeout=1.0)
    assert window.shutdown_overlay.isVisible()

    # Drive the countdown to zero faster than real time and check the dry-run shutdown.
    window._shutdown_timer.stop()
    for _ in range(29):
        window._on_shutdown_tick()
    qapp.processEvents()
    assert window.shutdown_overlay.isVisible()
    assert "Shutdown dry run" not in window.log_output.toPlainText()
    window._on_shutdown_tick()
    qapp.processEvents()

    text = window.log_output.toPlainText()
    assert "Queue finished. Shutting down in 30 seconds." in text
    assert "Shutdown dry run: would run" in text
    assert " ".join(power.shutdown_command()) in text
    assert window.shutdown_overlay.isVisible() is False
    assert window._shutdown_timer.isActive() is False
    assert window._shutdown_chime_timer.isActive() is False
    assert notifier.clear_calls >= 1
    assert notifier.active is False
    played = len(chimes)
    pump(qapp, 120)
    assert len(chimes) == played


def test_in_app_button_cancels_and_closes_notification(shutdown_window, notifier, qapp):
    window = shutdown_window
    chimes: list[bool] = []
    window.shutdown_chime_player = lambda: chimes.append(True)
    window.start_shutdown_countdown()
    assert notifier.sent_seconds == [30]
    assert notifier.active is True

    window.shutdown_cancel_button.click()
    qapp.processEvents()
    assert window.shutdown_overlay.isVisible() is False
    assert window.shutdown_cancel_button.isVisible() is False
    assert window._shutdown_timer.isActive() is False
    assert window._shutdown_chime_timer.isActive() is False
    assert window._shutdown_remaining == 0
    assert notifier.clear_calls >= 1
    assert notifier.active is False
    assert window.log_output.toPlainText().count("Shutdown cancelled.") == 1
    played = len(chimes)
    pump(qapp, 120)
    assert len(chimes) == played
    assert "Shutdown dry run" not in window.log_output.toPlainText()


def test_notification_button_cancels_and_closes_overlay(shutdown_window, notifier, qapp):
    window = shutdown_window
    window.shutdown_check.setChecked(True)
    window.start_shutdown_countdown()
    assert window.shutdown_overlay.isVisible()
    assert notifier.active is True

    notifier.press_notification_button()
    qapp.processEvents()
    assert notifier.active is False
    assert window.shutdown_overlay.isVisible() is False
    assert window.shutdown_cancel_button.isVisible() is False
    assert window._shutdown_timer.isActive() is False
    assert window._shutdown_chime_timer.isActive() is False
    assert window._shutdown_remaining == 0
    assert "Shutdown cancelled." in window.log_output.toPlainText()


def test_dismissing_notification_does_not_cancel_countdown(shutdown_window, notifier, qapp):
    window = shutdown_window
    chimes: list[bool] = []
    window.shutdown_chime_player = lambda: chimes.append(True)
    window.start_shutdown_countdown()

    notifier.dismiss_notification()
    qapp.processEvents()
    assert notifier.active is False
    assert window.shutdown_overlay.isVisible()
    assert window.shutdown_overlay.isEnabled()
    assert window._shutdown_timer.isActive()
    assert window._shutdown_chime_timer.isActive()
    assert window._shutdown_remaining == 30
    assert "Shutdown cancelled." not in window.log_output.toPlainText()
    assert len(chimes) == 1
    window._shutdown_chime_timer.timeout.emit()
    qapp.processEvents()
    assert len(chimes) == 2  # the chime still repeats after dismissal


def test_notification_failure_is_logged_and_countdown_continues(
    shutdown_window, notifier, qapp
):
    window = shutdown_window
    chimes: list[bool] = []
    window.shutdown_chime_player = lambda: chimes.append(True)
    handler_calls: list[bool] = []
    window.shutdown_handler = lambda: handler_calls.append(True) or {
        "dry_run": True,
        "ok": True,
        "command": power.shutdown_command(),
        "error": None,
    }

    notifier.fail_send = "no notification daemon"
    window.start_shutdown_countdown()
    qapp.processEvents()
    text = window.log_output.toPlainText()
    assert "Shutdown notification failed: no notification daemon" in text
    assert "#ff6b5e" in window.log_output.toHtml()
    assert window.shutdown_overlay.isVisible()
    assert window.is_shutdown_countdown_active()
    assert len(chimes) == 1

    # Async failure path: desktop-notifier swallows backend errors and returns.
    notifier.fail_send = None
    window.start_shutdown_countdown()
    notifier.emit_send_failure("Notification failed: DBusError")
    qapp.processEvents()
    assert "Shutdown notification failed: Notification failed: DBusError" in (
        window.log_output.toPlainText()
    )
    assert window.is_shutdown_countdown_active()

    notifier.emit_permission_failure("prompt failed")
    qapp.processEvents()
    assert "Notification permission request failed: prompt failed" in (
        window.log_output.toPlainText()
    )
    assert window.is_shutdown_countdown_active()

    window.shutdown_cancel_button.click()
    qapp.processEvents()
    assert handler_calls == []
