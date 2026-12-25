"""Find Blender executables and read their versions."""

from __future__ import annotations

import glob
import ntpath
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .blender_env import clean_env_for_blender, is_packaged

_BLENDER_VERSION_RE = re.compile(r"\bBlender\s+(\d+(?:\.\d+)+)", re.IGNORECASE)


@dataclass(frozen=True)
class BlenderInstall:
    path: str
    version: str
    version_tuple: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not self.version_tuple and self.version:
            object.__setattr__(self, "version_tuple", version_key(self.version))

    @property
    def label(self) -> str:
        return f"{self.version}  ·  {self.path}" if self.version else self.path


def version_key(version: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", version or "")
    return tuple(int(number) for number in numbers[:4])


def parse_version(output: str) -> str | None:
    match = _BLENDER_VERSION_RE.search(output or "")
    if not match:
        return None
    return match.group(1)


def _home(env: Mapping[str, str]) -> str:
    if os.name == "nt" or env.get("ProgramFiles"):
        return env.get("USERPROFILE") or env.get("HOME") or os.path.expanduser("~")
    return env.get("HOME") or os.path.expanduser("~")


def _glob_paths(pattern: str, globber=glob.glob) -> list[str]:
    return sorted(globber(pattern))


def _path_candidates(env: Mapping[str, str], globber=glob.glob) -> list[str]:
    path_value = env.get("PATH", "")
    found = shutil.which("blender", path=path_value)
    candidates = [found] if found else []
    # A second name is used by some Windows package managers.
    if os.name == "nt":
        found_exe = shutil.which("blender.exe", path=path_value)
        if found_exe:
            candidates.append(found_exe)
    return candidates


def _linux_candidates(env: Mapping[str, str], globber=glob.glob) -> list[str]:
    candidates: list[str] = []
    candidates.extend(_path_candidates(env, globber))
    candidates += ["/usr/bin/blender", "/usr/local/bin/blender"]
    for pattern in ("/opt/blender*/blender", "/opt/Blender*/blender", "/opt/blender/blender"):
        candidates.extend(_glob_paths(pattern, globber))

    home = _home(env)
    # Flatpak (system and per-user exports).
    candidates += [
        "/var/lib/flatpak/exports/bin/org.blender.Blender",
        os.path.join(home, ".local/share/flatpak/exports/bin/org.blender.Blender"),
        "/var/lib/flatpak/app/org.blender.Blender/current/active/files/bin/blender",
    ]
    # Snap.
    candidates += ["/snap/bin/blender", "/snap/blender/current/blender"]
    # Steam libraries.
    steam_roots = [
        os.path.join(home, ".steam/steam"),
        os.path.join(home, ".steam/root"),
        os.path.join(home, ".local/share/Steam"),
    ]
    for root in steam_roots:
        candidates.append(os.path.join(root, "steamapps/common/Blender/blender"))
        for match in _glob_paths(os.path.join(root, "steamapps/common/Blender*/blender"), globber):
            candidates.append(match)
    # Some distributions link Steam under /usr/share.
    candidates += ["/usr/share/steam/steamapps/common/Blender/blender"]
    return candidates


def _windows_candidates(env: Mapping[str, str], globber=glob.glob) -> list[str]:
    candidates: list[str] = []
    candidates.extend(_path_candidates(env, globber))
    join = ntpath.join
    program_dirs = [
        value
        for value in (env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("ProgramW6432"))
        if value
    ]
    for base in program_dirs:
        for pattern in (
            join(base, "Blender Foundation", "Blender *", "blender.exe"),
            join(base, "Blender Foundation", "Blender", "blender.exe"),
        ):
            candidates.extend(_glob_paths(pattern, globber))
        for pattern in (
            join(base, "Steam", "steamapps", "common", "Blender*", "blender.exe"),
            join(base, "SteamLibrary", "steamapps", "common", "Blender*", "blender.exe"),
        ):
            candidates.extend(_glob_paths(pattern, globber))
    # Steam can live in a user profile folder too.
    home = _home(env)
    if home:
        candidates.extend(
            _glob_paths(join(home, "Steam", "steamapps", "common", "Blender*", "blender.exe"), globber)
        )
    return candidates


def _macos_candidates(env: Mapping[str, str], globber=glob.glob) -> list[str]:
    candidates: list[str] = []
    candidates.extend(_path_candidates(env, globber))
    for base in ("/Applications", os.path.join(_home(env), "Applications")):
        candidates.append(os.path.join(base, "Blender.app/Contents/MacOS/Blender"))
        for match in _glob_paths(os.path.join(base, "Blender*/Blender.app/Contents/MacOS/Blender"), globber):
            candidates.append(match)
    steam = os.path.join(
        _home(env), "Library/Application Support/Steam/steamapps/common/Blender/Blender.app/Contents/MacOS/Blender"
    )
    candidates.append(steam)
    return candidates


def find_blender_candidates(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    globber=glob.glob,
) -> list[str]:
    """Return candidate Blender paths in search order (not yet probed)."""

    platform_name = platform or sys.platform
    values = dict(os.environ if env is None else env)
    if platform_name.startswith("win"):
        raw = _windows_candidates(values, globber)
    elif platform_name == "darwin":
        raw = _macos_candidates(values, globber)
    else:
        raw = _linux_candidates(values, globber)

    seen: set[str] = set()
    result: list[str] = []
    for item in raw:
        if not item:
            continue
        key = os.path.normcase(item) if platform_name.startswith("win") else item
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _subprocess_env(env: Mapping[str, str]) -> dict[str, str]:
    base = dict(env)
    # On non-Windows hosts this is a no-op; on Windows it keeps inherited env.
    return clean_env_for_blender(base, packaged=is_packaged(base))


def probe_blender(
    path: str,
    env: Mapping[str, str] | None = None,
    timeout: float = 8.0,
    runner=subprocess.run,
) -> BlenderInstall | None:
    """Run ``<path> --version`` and parse the version. Return None on failure."""

    values = dict(os.environ if env is None else env)
    if not path:
        return None
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "errors": "replace",
        "timeout": timeout,
        "env": _subprocess_env(values),
        "stdin": subprocess.DEVNULL,
        "shell": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = runner([path, "--version"], **kwargs)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if getattr(completed, "returncode", 1) != 0:
        return None
    text = (completed.stdout or "") + "\n" + (completed.stderr or "")
    version = parse_version(text)
    if not version:
        return None
    return BlenderInstall(path=path, version=version)


def detect_blenders(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float = 8.0,
    prober=probe_blender,
    candidates: Sequence[str] | None = None,
) -> list[BlenderInstall]:
    """Find working Blender installs, newest version first."""

    values = dict(os.environ if env is None else env)
    paths = list(candidates) if candidates is not None else find_blender_candidates(platform, values)
    installs: list[BlenderInstall] = []
    seen_real: set[str] = set()
    for path in paths:
        if not path:
            continue
        if not (os.path.isfile(path) or os.name == "nt" and path.lower().endswith(".exe")):
            # On Windows, a path returned from tests may not exist; probing it
            # still works when the prober is faked. Keep the check out of that case.
            if prober is probe_blender:
                continue
        install = prober(path, env=values, timeout=timeout)
        if install is None:
            continue
        try:
            real = os.path.realpath(path)
        except OSError:
            real = path
        key = os.path.normcase(real) if (platform or sys.platform).startswith("win") else real
        if key in seen_real:
            continue
        seen_real.add(key)
        installs.append(install)

    indexed = list(enumerate(installs))
    indexed.sort(key=lambda pair: (pair[1].version_tuple, -pair[0]), reverse=True)
    return [install for _index, install in indexed]
