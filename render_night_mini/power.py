"""System shutdown command with a dry-run switch.

No real shutdown is ever run while ``RNM_DRY_RUN_SHUTDOWN`` is set (or when
``dry_run=True`` is passed). Commands are argument lists, never a shell.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

DRY_RUN_ENV = "RNM_DRY_RUN_SHUTDOWN"


def is_dry_run(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(DRY_RUN_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


def shutdown_commands(platform: str | None = None) -> list[list[str]]:
    name = platform or sys.platform
    if name.startswith("win"):
        return [["shutdown", "/s", "/t", "0"]]
    if name == "darwin":
        return [
            ["osascript", "-e", 'tell application "System Events" to shut down'],
            ["shutdown", "-h", "now"],
        ]
    return [["systemctl", "poweroff"], ["shutdown", "-h", "now"]]


def shutdown_command(platform: str | None = None) -> list[str]:
    return shutdown_commands(platform)[0]


def perform_shutdown(dry_run: bool | None = None) -> dict[str, Any]:
    """Shut the computer down (or return the command in dry-run mode)."""

    dry = is_dry_run() if dry_run is None else bool(dry_run)
    commands = shutdown_commands()
    if dry:
        return {"dry_run": True, "ok": True, "command": commands[0], "error": None}
    last_error = ""
    for command in commands:
        try:
            completed = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
                timeout=15,
            )
        except FileNotFoundError as exc:
            last_error = str(exc)
            continue
        except (OSError, subprocess.SubprocessError) as exc:
            return {"dry_run": False, "ok": False, "command": command, "error": str(exc)}
        if completed.returncode == 0:
            return {"dry_run": False, "ok": True, "command": command, "error": None}
        last_error = (completed.stderr or f"exit code {completed.returncode}").strip()
    return {"dry_run": False, "ok": False, "command": commands[-1], "error": last_error or "command failed"}
