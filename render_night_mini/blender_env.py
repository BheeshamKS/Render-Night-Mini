"""Environment cleanup for Blender child processes."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

# Variables injected by PyInstaller, AppImage (AppRun) and Qt bundles.  A
# packaged Blender must not load our bundled libraries or Python.
_PACKAGED_REMOVE = {
    "LD_LIBRARY_PATH",
    "LD_PRELOAD",
    "LD_AUDIT",
    "DYLD_LIBRARY_PATH",
    "DYLD_FRAMEWORK_PATH",
    "DYLD_INSERT_LIBRARIES",
    "APPDIR",
    "APPIMAGE",
    "OWD",
    "ARGV0",
    "_MEIPASS2",
    "_PYI_ARCHIVE_FILE",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_PARENT_PROCESS_LEVEL",
    "PYTHONHOME",
    "PYTHONPATH",
    "QT_PLUGIN_PATH",
    "QML2_IMPORT_PATH",
    "QTWEBENGINEPROCESS_PATH",
    "TCL_LIBRARY",
    "TK_LIBRARY",
}


def is_packaged(env: Mapping[str, str] | None = None) -> bool:
    """True inside a PyInstaller build or an AppImage."""

    values = os.environ if env is None else env
    if getattr(sys, "frozen", False):
        return True
    if values.get("APPIMAGE") or values.get("APPDIR"):
        return True
    if values.get("RNM_PACKAGED") == "1":
        return True
    return False


def _remove_path_roots(env: Mapping[str, str] | None = None) -> list[str]:
    values = os.environ if env is None else env
    roots: list[str] = []
    for key in ("APPDIR", "APPIMAGE"):
        value = values.get(key)
        if value:
            roots.append(os.path.dirname(value) if key == "APPIMAGE" else value)
            if key == "APPIMAGE":
                roots.append(value)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(str(meipass))
    return [os.path.normpath(root) for root in roots if root]


def clean_env_for_blender(
    base: Mapping[str, str] | None = None, packaged: bool | None = None
) -> dict[str, str]:
    """Return the environment for a Blender process.

    When the app is not packaged, the environment is passed through unchanged.
    When packaged, PyInstaller and AppImage library/Python variables are
    removed so the system Blender starts with its own libraries.  ``PATH`` is
    kept, minus entries that point into our bundle.
    """

    env = dict(os.environ if base is None else base)
    packaged_now = is_packaged(env) if packaged is None else bool(packaged)
    if not packaged_now:
        return env

    upper_to_real = {key.upper(): key for key in list(env.keys())}
    path_key = upper_to_real.get("PATH")

    bad_roots = _remove_path_roots(env)
    # Add the PyInstaller extraction folder of this process, if any.
    if getattr(sys, "_MEIPASS", None):
        bad_roots.append(os.path.normpath(str(sys._MEIPASS)))
    # Also drop any leftover _MEIxxxxx folders baked into PATH.
    if path_key and env.get(path_key):
        kept: list[str] = []
        for part in env[path_key].split(os.pathsep):
            if not part:
                continue
            norm = os.path.normpath(part)
            base_name = os.path.basename(norm)
            if base_name.startswith("_MEI") and len(base_name) > 4:
                continue
            components = norm.replace("\\", "/").split("/")
            if any(part.startswith("_MEI") and len(part) > 4 for part in components):
                continue
            if any(norm == root or norm.startswith(root + os.sep) for root in bad_roots):
                continue
            kept.append(part)
        env[path_key] = os.pathsep.join(kept)

    for upper in _PACKAGED_REMOVE:
        real = upper_to_real.get(upper)
        if real is not None:
            env.pop(real, None)
    # Some PyInstaller versions use mixed-case names.
    for key in list(env.keys()):
        upper = key.upper()
        if upper.startswith("_PYI_") or upper.startswith("_MEIPASS"):
            env.pop(key, None)
    return env
