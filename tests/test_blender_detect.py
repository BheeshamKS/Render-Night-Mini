from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from render_night_mini.blender_detect import (
    BlenderInstall,
    detect_blenders,
    find_blender_candidates,
    parse_version,
    probe_blender,
)
from render_night_mini.blender_env import clean_env_for_blender, is_packaged
from render_night_mini.models import FrameRange, RenderItem
from render_night_mini.planner import build_helper_invocation, build_helper_spec, helper_script_path

from .blender_support import BLENDER, HAS_BLENDER


def test_parse_version():
    assert parse_version("Blender 5.3.1\nbuild date: ...") == "5.3.1"
    assert parse_version("blender 4.2") == "4.2"
    assert parse_version("not blender") is None
    assert parse_version("") is None


def test_clean_env_keeps_environment_when_not_packaged():
    base = {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/opt/lib", "HOME": "/home/me"}
    assert clean_env_for_blender(base, packaged=False) == base


def test_clean_env_removes_bundle_library_variables_when_packaged(monkeypatch):
    monkeypatch.setattr("sys._MEIPASS", "/tmp/_MEI123456", raising=False)
    base = {
        "PATH": os.pathsep.join(["/tmp/_MEI123456", "/tmp/_MEI999/usr/bin", "/usr/bin", "/bin"]),
        "LD_LIBRARY_PATH": "/tmp/_MEI123456/lib",
        "LD_PRELOAD": "/tmp/_MEI123456/libhook.so",
        "APPDIR": "/tmp/.mount_RenderNight",
        "APPIMAGE": "/home/me/RenderNightMini.AppImage",
        "PYTHONHOME": "/tmp/_MEI123456",
        "PYTHONPATH": "/tmp/_MEI123456/base_library.zip",
        "QT_PLUGIN_PATH": "/tmp/_MEI123456/PySide6/Qt/plugins",
        "HOME": "/home/me",
        "PATH_EXTRA": "keep",
    }
    cleaned = clean_env_for_blender(base, packaged=True)
    for key in ("LD_LIBRARY_PATH", "LD_PRELOAD", "APPDIR", "APPIMAGE", "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH"):
        assert key not in cleaned
    assert cleaned["PATH"] == os.pathsep.join(["/usr/bin", "/bin"])
    assert cleaned["HOME"] == "/home/me"
    assert cleaned["PATH_EXTRA"] == "keep"


def test_packaged_detection_from_appimage_variable():
    assert is_packaged({"APPIMAGE": "/tmp/app.AppImage"}) is True
    assert is_packaged({"APPDIR": "/tmp/.mount_x"}) is True
    assert is_packaged({}) is False


def test_detection_lists_newest_first_and_deduplicates(tmp_path):
    # Fake prober, with real files so path handling matches normal use.
    a = tmp_path / "a" / "blender"
    b = tmp_path / "b" / "blender"
    c = tmp_path / "c" / "blender"
    for path, version in ((a, "4.2.1"), (b, "5.0.0"), (c, "4.2.1")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
    calls = []

    def fake_prober(path, env=None, timeout=8.0):
        calls.append(path)
        version = {str(a): "4.2.1", str(b): "5.0.0", str(c): "4.3.0", "/broken": None}[str(path)]
        return BlenderInstall(path, version) if version else None

    installs = detect_blenders(
        platform="linux",
        env={"PATH": ""},
        prober=fake_prober,
        candidates=[str(a), "/broken", str(b), str(a), str(c)],
    )
    assert [item.path for item in installs] == [str(b), str(c), str(a)]
    assert calls == [str(a), "/broken", str(b), str(a), str(c)]


def test_candidate_locations_linux_flatpak_snap_steam_and_opt(tmp_path):
    home = tmp_path / "home"
    steam = home / ".steam/steam/steamapps/common/Blender/blender"
    steam.parent.mkdir(parents=True)
    steam.write_text("#!/bin/sh\n", encoding="utf-8")
    opt_dir = tmp_path / "opt" / "blender-4.5"
    opt_dir.mkdir(parents=True)
    (opt_dir / "blender").write_text("#!/bin/sh\n", encoding="utf-8")

    found = find_blender_candidates(
        platform="linux",
        env={"HOME": str(home), "PATH": ""},
        globber=lambda pattern: [str(opt_dir / "blender")] if pattern.startswith("/opt/blender*") else [],
    )
    assert str(steam) in found
    assert str(opt_dir / "blender") in found
    for expected in (
        "/usr/bin/blender",
        "/snap/bin/blender",
        "/var/lib/flatpak/exports/bin/org.blender.Blender",
        str(home / ".local/share/flatpak/exports/bin/org.blender.Blender"),
    ):
        assert expected in found


def test_candidate_locations_windows_and_macos(tmp_path):
    patterns_seen = []

    def fake_glob(pattern):
        patterns_seen.append(pattern)
        if pattern.endswith("Blender *\\blender.exe"):
            return ["C:\\Program Files\\Blender Foundation\\Blender 5.0\\blender.exe"]
        if pattern.endswith("Blender*\\blender.exe"):
            return ["C:\\Program Files (x86)\\Steam\\steamapps\\common\\Blender\\blender.exe"]
        return []

    win = find_blender_candidates(
        platform="win32",
        env={"ProgramFiles": "C:\\Program Files", "ProgramFiles(x86)": "C:\\Program Files (x86)", "PATH": ""},
        globber=fake_glob,
    )
    assert "C:\\Program Files\\Blender Foundation\\Blender 5.0\\blender.exe" in win
    assert "C:\\Program Files (x86)\\Steam\\steamapps\\common\\Blender\\blender.exe" in win

    mac_patterns = []

    def mac_glob(pattern):
        mac_patterns.append(pattern)
        if pattern == "/Applications/Blender*/Blender.app/Contents/MacOS/Blender":
            return ["/Applications/Blender 5.0.app/Contents/MacOS/Blender"]
        return ["/Applications/Blender.app/Contents/MacOS/Blender"] if pattern.endswith("Blender.app/Contents/MacOS/Blender") else []

    mac = find_blender_candidates(platform="darwin", env={"HOME": str(tmp_path), "PATH": ""}, globber=mac_glob)
    assert "/Applications/Blender.app/Contents/MacOS/Blender" in mac
    assert "/Applications/Blender 5.0.app/Contents/MacOS/Blender" in mac


@pytest.mark.skipif(not HAS_BLENDER, reason="Blender is not installed")
def test_probe_real_blender_binary():
    install = probe_blender(BLENDER, timeout=20)
    assert install is not None
    assert install.path == BLENDER
    assert install.version_tuple >= (4, 0)


@pytest.mark.skipif(not HAS_BLENDER, reason="Blender is not installed")
def test_real_detection_finds_installed_blender():
    installs = detect_blenders(candidates=[BLENDER], timeout=20)
    assert installs and installs[0].path == BLENDER


def test_probe_rejects_failing_executable(tmp_path):
    bad = tmp_path / "blender"
    bad.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    bad.chmod(bad.stat().st_mode | stat.S_IXUSR)
    assert probe_blender(str(bad), timeout=5) is None


def test_helper_invocation_order_and_spec():
    item = RenderItem(
        "/tmp/my clip.blend",
        mode="ranges",
        ranges=[FrameRange("1", "5"), FrameRange("8", "10")],
        output_dir="/tmp/out folder",
    )
    spec = build_helper_spec(item, "abc123", {(0, 0), (1, 2)})
    assert spec["ranges"] == [{"start": 1, "end": 5}, {"start": 8, "end": 10}]
    assert spec["completed"] == [[0, 0], [1, 2]]
    assert spec["output_dir"] == "/tmp/out folder"
    argv = build_helper_invocation("/usr/bin/blender", item.path, helper_script_path(), spec)
    assert argv[0] == "/usr/bin/blender"
    assert argv[1:3] == ["-b", "/tmp/my clip.blend"]
    assert "--factory-startup" not in argv
    exit_code_at = argv.index("--python-exit-code")
    script_at = argv.index("--python")
    assert argv[exit_code_at + 1] == "1"
    assert exit_code_at < script_at
    assert argv[script_at + 1].endswith("render_helper.py")
    assert "--" in argv and argv[-1].startswith("{")


def test_helper_spec_rejects_invalid_input():
    item = RenderItem("/tmp/a.blend", mode="range", ranges=[FrameRange("9", "2")])
    with pytest.raises(ValueError):
        build_helper_spec(item, "job", set())
