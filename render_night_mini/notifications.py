"""Desktop notifications for the shutdown countdown.

Uses desktop-notifier on Windows, macOS and Linux. Notification I/O and button
callbacks run on a dedicated asyncio thread so the UI stays responsive.
``RNM_DISABLE_NOTIFICATIONS`` turns every method into a no-op for tests and
automated runs.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal

from . import APP_NAME, package_dir

try:
    from desktop_notifier import Button, DesktopNotifier, Icon, Urgency
except Exception as exc:  # pragma: no cover - only when a build misses the dependency
    Button = DesktopNotifier = Icon = Urgency = None  # type: ignore[assignment]
    _IMPORT_ERROR: str | None = f"{type(exc).__name__}: {exc}"
else:
    _IMPORT_ERROR = None

DISABLE_ENV = "RNM_DISABLE_NOTIFICATIONS"
NOTIFICATION_TITLE = "Render finished."
NOTIFICATION_BUTTON_TITLE = "Do not shut down"
NOTIFICATION_BUTTON_ID = "do-not-shut-down"


def is_notifications_disabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(DISABLE_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


def shutdown_notification_message(seconds: int) -> str:
    count = max(1, int(seconds))
    return f"Shutting down in {count} second{'s' if count != 1 else ''}."


def _format_exception(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class _WarningCapture(logging.Handler):
    """Collect desktop-notifier warnings, including swallowed send errors."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def error_text(self) -> str:
        if not self.records:
            return ""
        record = self.records[-1]
        text = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            detail = _format_exception(record.exc_info[1])
            text = f"{text}: {detail}" if text else detail
        return text


class NotificationService(QObject):
    """Shutdown notifications backed by desktop-notifier.

    The notifier and its asyncio loop are created lazily on a worker thread.
    Tests can inject ``notifier_factory`` with a fake that has the same async
    ``request_authorisation``, ``send`` and ``clear`` methods.
    """

    cancel_requested = Signal()
    send_failed = Signal(str)
    permission_failed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        notifier_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self._factory = notifier_factory or self._default_notifier
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._notifier: Any | None = None
        self._lock: asyncio.Lock | None = None
        self._ready = threading.Event()
        self._startup_error: str | None = None
        self._active_identifier: str | None = None

    @staticmethod
    def _default_notifier() -> Any:
        if _IMPORT_ERROR is not None:
            raise RuntimeError(f"desktop-notifier is not available ({_IMPORT_ERROR})")
        icon_path = package_dir() / "resources" / "icon.png"
        icon = Icon(path=icon_path) if icon_path.is_file() else None
        return DesktopNotifier(app_name=APP_NAME, app_icon=icon)

    # ------------------------------------------------------------- worker
    def _start_worker(self) -> bool:
        if self._thread is None:
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._worker, name="rnm-notifications", daemon=True
            )
            self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._startup_error is not None:
            return False
        if self._loop is None or self._thread is None or not self._thread.is_alive():
            self._startup_error = "notification worker did not start"
            return False
        return True

    def _worker(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._lock = asyncio.Lock()
        try:
            self._notifier = self._factory()
        except Exception as exc:
            self._startup_error = _format_exception(exc)
            self._ready.set()
            loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the worker loop. Used on shutdown and by tests."""

        loop = self._loop
        thread = self._thread
        if loop is not None and thread is not None and thread.is_alive():
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout)

    # --------------------------------------------------------- permission
    def request_permission(self) -> None:
        if is_notifications_disabled():
            return
        if not self._start_worker():
            self.permission_failed.emit(self._startup_error or "notification service is unavailable")
            return
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(self._request_permission(), self._loop)
        future.add_done_callback(self._permission_done)

    async def _request_permission(self) -> Any:
        if self._notifier is None:
            raise RuntimeError("notification service is unavailable")
        return await self._notifier.request_authorisation()

    def _permission_done(self, future: Any) -> None:
        try:
            future.result()
        except Exception as exc:
            self.permission_failed.emit(_format_exception(exc))

    # ------------------------------------------------------------- sending
    def show_shutdown_countdown(self, seconds: int) -> None:
        if is_notifications_disabled():
            return
        if not self._start_worker():
            self.send_failed.emit(self._startup_error or "notification service is unavailable")
            return
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(self._send_countdown(seconds), self._loop)
        future.add_done_callback(self._send_done)

    async def _send_countdown(self, seconds: int) -> str | None:
        if self._notifier is None or self._lock is None:
            raise RuntimeError("notification service is unavailable")
        async with self._lock:
            await self._clear_locked()
            dispatched = threading.Event()
            capture = _WarningCapture()
            logger = logging.getLogger("desktop_notifier")
            logger.addHandler(capture)
            try:
                button = Button(
                    title=NOTIFICATION_BUTTON_TITLE,
                    identifier=NOTIFICATION_BUTTON_ID,
                    on_pressed=self._on_button_pressed,
                )
                identifier = await self._notifier.send(
                    title=NOTIFICATION_TITLE,
                    message=shutdown_notification_message(seconds),
                    urgency=Urgency.Critical,
                    buttons=[button],
                    on_dispatched=dispatched.set,
                    on_dismissed=self._on_dismissed,
                    sound=None,
                    timeout=-1,
                )
            finally:
                logger.removeHandler(capture)
            if dispatched.is_set():
                self._active_identifier = identifier
                return None
            return capture.error_text() or "the notification service did not accept the notification"

    def _send_done(self, future: Any) -> None:
        try:
            error = future.result()
        except Exception as exc:
            error = _format_exception(exc)
        if error:
            self.send_failed.emit(str(error))

    # ------------------------------------------------------------- closing
    def clear_shutdown_notification(self) -> None:
        if is_notifications_disabled():
            return
        loop = self._loop
        thread = self._thread
        if (
            loop is None
            or thread is None
            or not thread.is_alive()
            or self._startup_error is not None
        ):
            return
        asyncio.run_coroutine_threadsafe(self._clear(), loop)

    async def _clear(self) -> None:
        if self._lock is None:
            return
        async with self._lock:
            await self._clear_locked()

    async def _clear_locked(self) -> None:
        identifier = self._active_identifier
        self._active_identifier = None
        if not identifier or self._notifier is None:
            return
        try:
            await self._notifier.clear(identifier)
        except Exception:
            pass

    # ----------------------------------------------------------- callbacks
    def _on_button_pressed(self) -> None:
        # Only the explicit button cancels the countdown. Dismissal and clicks
        # on the notification body are deliberately ignored.
        self._active_identifier = None
        self.cancel_requested.emit()

    def _on_dismissed(self) -> None:
        self._active_identifier = None
