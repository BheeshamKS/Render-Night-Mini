"""Subprocess helpers shared by Blender detection, rendering and encoding."""

from __future__ import annotations

import os
import signal
import subprocess


def spawn_kwargs() -> dict:
    """Keyword arguments that put Blender in its own process group/session."""

    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
        "shell": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    return kwargs


def kill_process_tree(proc: subprocess.Popen | None, timeout: float = 2.0) -> None:
    """Immediately kill a Blender process and its children.

    On POSIX the child was started in a new session, so its process group id is
    its pid. On Windows ``taskkill /T /F`` kills the whole process tree. No
    shell is used.
    """

    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=5,
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass
    try:
        proc.wait(timeout=timeout)
    except Exception:
        pass
