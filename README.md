# Render Night Mini

A small desktop app that renders a queue of `.blend` files through Blender's command line. It does only that.

> Status: in development (alpha). More phases are being added.

## Current behavior

- Finds Blender on `PATH` and in the usual install locations, reads each version with `--version`, lists them newest first, and remembers the chosen executable.
- Renders checked files one at a time with `blender -b` through a helper script. It never uses `--factory-startup` and never saves the `.blend`.
- Per-file frame modes: **Default** (the file's range and step), **Single frame**, **Range** (with the file's step), and **Multiple ranges** (each with the file's step, in order).
- Output folder: uses the `.blend` file's output path, or one folder chosen for that file only (the file-name prefix from the `.blend` is kept).
- Existing output frames are overwritten; frames are never skipped. A failed file turns red with Blender's error in the Log, and the queue continues.
- **Pause** kills Blender and its child processes immediately and cancels the frame in progress. **Resume** renders from the cancelled frame; finished frames are skipped. The paused queue is saved to disk, so it can be resumed after closing and reopening the app. **Stop** kills Blender and ends the queue.
- **Video output** (MP4 and other FFmpeg containers): the helper renders 16-bit PNGs (or scene-linear 16-bit float OpenEXR for HDR/wide-gamut/32-bit files) into a hidden folder inside the output folder. A second Blender process builds the video in a new empty scene with the file's container, codec, quality, FPS, resolution and audio settings. Each range becomes its own video, named as Blender names it. On Pause or Stop the finished frames are encoded to `<name>_partial` with the same extension; Resume renders the remaining frames, encodes the complete video, then removes the partial video and temporary frames. Temporary frames are deleted only after the video is confirmed written; if encoding fails they are kept and the Log shows where.
- **History:** keeps the last 50 queues (files, frame settings, folders, date). Selecting one reloads it without starting it. The chosen Blender executable is remembered too.
- **Shut down when done:** after a queue finishes naturally — even if some files failed — a 10-second countdown covers the window with a large **Do not shut down** button. If it is not pressed, the computer shuts down. Stop, Pause and closing the app never shut down.
- **Stay awake:** system sleep is blocked while rendering or encoding (Linux `systemd-inhibit`, macOS `caffeinate`, Windows `SetThreadExecutionState`) and released on Pause, Stop or finish.
- **Sound:** when checked, a loud, short “todung” plays each time a file finishes (completed or failed). Off by default.
- While a queue runs or is paused, the file rows and Blender controls are locked; Resume and Stop stay available.
- Blender is started with argument lists (no shell). When packaged, PyInstaller/AppImage library variables such as `LD_LIBRARY_PATH` are removed from Blender's environment.

## Limitations

- No pre-flight checks, file validation or missing-asset warnings. Render Night Mini runs Blender and reports what Blender returns.
- **Compositor File Output nodes keep their own paths.** The per-file output folder only redirects Blender's normal render output. Paths written by compositor File Output nodes are not changed.
- Packaging and release builds are still being built.
- Video encoding needs Blender's FFmpeg support. Unsupported codec/container combinations fail like any Blender error, and the temporary frames are kept so the frames are not lost.

## Development

Requires Python 3.11+ and, for real rendering tests, Blender 4.x/5.x.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python PySide6-Essentials PyInstaller pytest pillow
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest
QT_QPA_PLATFORM=offscreen .venv/bin/python -m render_night_mini
```
