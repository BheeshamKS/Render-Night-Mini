"""Block system sleep while a queue is rendering or encoding.

- Linux: ``systemd-inhibit --what=idle:sleep ... sleep infinity``.
- macOS: ``caffeinate -i -w <app pid>``.
- Windows: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)``.

Call ``acquire`` and ``release`` from the same (UI) thread. ``release`` is safe
to call more than once. ``RNM_DISABLE_STAY_AWAKE`` turns this into a no-op for
tests and automated runs.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading

DISABLE_ENV = "RNM_DISABLE_STAY_AWAKE"
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _env_disabled() -> bool:
    return str(os.environ.get(DISABLE_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


class StayAwake:
    def __init__(
        self,
        platform_name: str | None = None,
        popen=None,
        which=None,
        kernel32=None,
        respect_env: bool = True,
    ) -> None:
        self.platform = platform_name or sys.platform
        self._popen = popen or subprocess.Popen
        self._which = which or shutil.which
        self._kernel32 = kernel32
        self._respect_env = respect_env
        self._proc = None
        self._windows_active = False
        self._disabled_active = False
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        if self._disabled_active:
            return True
        if self.platform.startswith("win"):
            return self._windows_active
        proc = self._proc
        return proc is not None and proc.poll() is None

    def _command(self) -> list[str] | None:
        if self.platform == "darwin":
            exe = self._which("caffeinate") or ("/usr/bin/caffeinate" if os.path.exists("/usr/bin/caffeinate") else None)
            if not exe:
                return None
            return [exe, "-i", "-w", str(os.getpid())]
        exe = self._which("systemd-inhibit")
        if not exe:
            return None
        return [
            exe,
            "--what=idle:sleep",
            "--who=Render Night Mini",
            "--why=Queue rendering",
            "sleep",
            "infinity",
        ]

    def _windows_api(self):
        if self._kernel32 is not None:
            return self._kernel32
        try:
            self._kernel32 = ctypes.windll.kernel32
        except Exception:
            self._kernel32 = None
        return self._kernel32

    def acquire(self) -> bool:
        if self._respect_env and _env_disabled():
            with self._lock:
                self._disabled_active = True
            return True
        with self._lock:
            if self.platform.startswith("win"):
                if self._windows_active:
                    return True
                api = self._windows_api()
                if api is None:
                    return False
                try:
                    result = api.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
                except Exception:
                    return False
                self._windows_active = bool(result)
                return self._windows_active
            if self._proc is not None and self._proc.poll() is None:
                return True
            self._proc = None
            command = self._command()
            if not command:
                return False
            try:
                proc = self._popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
            except (OSError, ValueError):
                return False
            try:
                if proc.poll() is not None:
                    return False
            except Exception:
                pass
            self._proc = proc
            return True

    def release(self) -> None:
        with self._lock:
            if self._disabled_active:
                self._disabled_active = False
                return
            if self.platform.startswith("win"):
                if not self._windows_active:
                    return
                api = self._windows_api()
                if api is not None:
                    try:
                        api.SetThreadExecutionState(ES_CONTINUOUS)
                    except Exception:
                        pass
                self._windows_active = False
                return
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
