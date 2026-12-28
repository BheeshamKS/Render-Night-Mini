# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Render Night Mini.

Linux and Windows build a single portable executable. macOS builds a windowed
``Render Night Mini.app`` bundle. Helper scripts and resources are bundled
under ``render_night_mini/`` so ``package_dir()`` finds them in ``_MEIPASS``.
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

project = Path(SPECPATH).parent
datas = [
    (str(project / "render_night_mini" / "resources"), "render_night_mini/resources"),
    (str(project / "render_night_mini" / "blender_scripts"), "render_night_mini/blender_scripts"),
]
datas += collect_data_files("desktop_notifier")

hiddenimports = ["PySide6.QtSvg"]
if sys.platform == "darwin":
    hiddenimports += ["desktop_notifier.backends.macos", "desktop_notifier.backends.macos_support"]
elif sys.platform.startswith("win"):
    hiddenimports += ["desktop_notifier.backends.winrt"]
else:
    hiddenimports += ["desktop_notifier.backends.dbus"]

a = Analysis(
    [str(project / "run_app.py")],
    pathex=[str(project)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "PIL"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    icns_path = project / "packaging" / "icon.icns"
    icon = str(icns_path) if icns_path.exists() else None
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="RenderNightMini",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=icon,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="RenderNightMini",
    )
    app = BUNDLE(
        coll,
        name="Render Night Mini.app",
        icon=icon,
        bundle_identifier="com.bheeshamks.rendernightmini",
        info_plist={
            "CFBundleName": "Render Night Mini",
            "CFBundleDisplayName": "Render Night Mini",
            "CFBundleShortVersionString": "0.2.0",
            "CFBundleVersion": "0.2.0",
            "CFBundlePackageType": "APPL",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
else:
    icon = str(project / "packaging" / "icon.ico") if sys.platform == "win32" else None
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="RenderNightMini",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        icon=icon,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
