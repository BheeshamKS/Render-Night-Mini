# Decisions

Short notes on choices made where the build prompt leaves room. Newest at the bottom.

## Phase 1 — UI shell

- **Single window, fixed width.** The window is locked to 420 px wide and can be resized vertically. The Log panel is the collapsible section and starts collapsed.
- **Only checked files block Render.** Frame fields are validated for checked files only: blank/non-integer fields and `end < start` disable Render. Unchecked files never block the queue. Nothing checks whether a `.blend` exists or is valid.
- **Defaults for new frame modes.** Single starts at frame `1`; Range starts at `1–1`; Multiple ranges starts with one `1–1` range. Ranges can all be removed while editing; the row then asks for at least one range.
- **Qt binding.** `PySide6-Essentials` is used instead of the full `PySide6` bundle. It provides QtCore, QtGui and QtWidgets and keeps the install and packaged builds smaller.
- **Look.** Fusion style with a generated dark stylesheet, orange primary actions and blue accents. Queue rows are cards with a drag grip on the left; order is changed by dragging the grip.
- **App data.** JSON lives in `RenderNightMini/` under `%APPDATA%` on Windows, `~/Library/Application Support/` on macOS, and `$XDG_CONFIG_HOME/render-night-mini` (or `~/.config/render-night-mini`) on Linux. `RNM_DATA_DIR` overrides the folder for tests.

## Phase 2 — detection and rendering

- **Detection order.** `PATH`, then platform locations: Linux `/usr/bin`, `/usr/local/bin`, `/opt/blender*`, Flatpak exports (system and user), Snap, and Steam libraries; Windows Program Files, Program Files (x86), Steam and SteamLibrary; macOS `/Applications`, user `Applications` and the Steam app. Each candidate is probed with `[path, "--version"]`; unreadable or non-Blender files are skipped. Results sort newest version first. A remembered custom path stays in the dropdown even when detection does not find it.
- **Helper script and argument order.** The helper is `render_night_mini/blender_scripts/render_helper.py`. The command is `blender -b <file.blend> --python-exit-code 1 --python render_helper.py -- '<spec json>'`. The file and helper come before any render arguments, and the helper sets the output and overrides before it renders. Everything uses argument lists, no shell, and no `--factory-startup`.
- **Per-frame stills.** Blender's `write_still=True` ignores `frame_path(frame=N)` and writes to the raw `filepath` (appending an extension). The helper first asks Blender for the native per-frame path (`scene.render.frame_path(frame=N)`), sets `scene.render.filepath` to that exact path for the write, then restores the base. This keeps Blender's own naming (for example `frame_0001.png`, `frame.png0001.png`, or a bare directory).
- **Output folder override.** Only the directory changes. If the file's output path is a file prefix, its basename is kept; if it is a directory, the override stays a directory. Relative `//` paths are resolved against the `.blend` location.
- **Frame steps.** Default, Range and Multiple ranges use the scene's `frame_step` (at least 1). Single frame always renders exactly one frame. Empty ranges (from a file with end below start) fail in the helper and are reported like any Blender error.
- **Overwrite is proven.** Before each still, only the target frame file is removed; the helper then renders and checks that the file exists and is non-empty before printing `RNM_FRAME`. Existing frames are never skipped. The open `.blend` path is never a target.
- **Machine-readable lines.** `RNM_PLAN`, `RNM_FRAME_START` (before rendering, drives the current-frame label), `RNM_FRAME` (only after the file is confirmed written) and `RNM_ERROR`. JSON follows the marker; `RNM_PLAN` contains each segment's resolved `start`, `end`, `step`, count and output path.
- **Failures.** A non-zero Blender exit, missing plan, or missing written frames marks the row red with the error in the Log; the queue moves on. Blender output is merged into one pipe to avoid deadlocks; only the relevant tail is logged on failure.
- **Packaged environment.** When frozen or running from an AppImage, Blender's environment drops `LD_LIBRARY_PATH`, `LD_PRELOAD`, `LD_AUDIT`, macOS `DYLD_*` variables, AppImage variables (`APPDIR`, `APPIMAGE`, `OWD`, `ARGV0`), Python/Qt bundle variables and `_MEI*`/`_PYI_*` values, including `_MEI*` entries in `PATH`. Unpackaged runs inherit the environment unchanged.
