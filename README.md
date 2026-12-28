# Render Night Mini

A small desktop app that renders a queue of `.blend` files through Blender's command line. It does only that.

> Status: stable release (`v0.1.0`). Linux and Windows builds are unsigned; the macOS app is ad-hoc signed.

## Install

Download the release asset for your system from the GitHub Releases page (release **v0.1.0**). Blender is not bundled; install Blender first, or choose your Blender executable with **Browse**.

- **Linux (AppImage, primary):** download `RenderNightMini-v0.1.0-x86_64.AppImage`, make it executable (`chmod +x RenderNightMini-*.AppImage`), and run it. If your system has no AppImage FUSE support, run `./RenderNightMini-*.AppImage --appimage-extract-and-run`.
- **Windows (portable exe):** download `RenderNightMini-v0.1.0-windows-x64-portable.exe` and run it. No installer is needed. Because the build is unsigned, Windows SmartScreen may warn you: choose **More info → Run anyway**.
- **macOS (dmg):** download the `RenderNightMini-v0.1.0-macOS-*.dmg` build, open it, and drag **Render Night Mini.app** into **Applications**. Because the build is unsigned and not notarized, right-click the app and choose **Open** the first time (or allow it in **System Settings → Privacy & Security**).

## Current behavior

- Finds Blender on `PATH` and in the usual install locations, reads each version with `--version`, lists them newest first, and remembers the chosen executable.
- Renders checked files one at a time with `blender -b` through a helper script. It never uses `--factory-startup` and never saves the `.blend`.
- Per-file frame modes: **Default** (the file's range and step), **Single frame**, **Range** (with the file's step), and **Multiple ranges** (each with the file's step, in order).
- Output folder: uses the `.blend` file's output path, or one folder chosen for that file only (the file-name prefix from the `.blend` is kept).
- Existing output frames are overwritten; frames are never skipped. A failed file turns red with Blender's error in the Log, and the queue continues.
- **Pause** kills Blender and its child processes immediately and cancels the frame in progress. **Resume** renders from the cancelled frame; finished frames are skipped. The paused queue is saved to disk, so it can be resumed after closing and reopening the app. **Stop** kills Blender and ends the queue.
- **Video output** (MP4 and other FFmpeg containers): the helper renders 16-bit PNGs (or scene-linear 16-bit float OpenEXR for HDR/wide-gamut/32-bit files) into a hidden folder inside the output folder. A second Blender process builds the video in a new empty scene with the file's container, codec, quality, FPS, resolution and audio settings. Each range becomes its own video, named as Blender names it. On Pause or Stop the finished frames are encoded to `<name>_partial` with the same extension; Resume renders the remaining frames, encodes the complete video, then removes the partial video and temporary frames. Temporary frames are deleted only after the video is confirmed written; if encoding fails they are kept and the Log shows where.
- **History:** keeps the last 50 queues (files, frame settings, folders, date). Selecting one reloads it without starting it. The chosen Blender executable is remembered too.
- **Shut down when done:** after a queue finishes naturally — even if some files failed — a 30-second countdown covers the window with a large **Do not shut down** button and a critical desktop notification with a **Do not shut down** button. Either button cancels the shutdown and closes the other; dismissing the notification does not cancel. A bundled soft chime plays at the start and every 5 seconds until cancelled or the time is up. If the notification fails, the countdown still runs and the error is logged. Permission to notify is requested the first time **Shut down when done** is checked. Windows Focus Assist or Do Not Disturb can hide the notification, so the in-window countdown stays as the fallback. If the countdown is not cancelled, the computer shuts down. Stop, Pause and closing the app never shut down.
- **Stay awake:** system sleep is blocked while rendering or encoding (Linux `systemd-inhibit`, macOS `caffeinate`, Windows `SetThreadExecutionState`) and released on Pause, Stop or finish.
- **Sound:** when checked, a loud, short “todung” plays each time a file finishes (completed or failed). Off by default.
- While a queue runs or is paused, the file rows and Blender controls are locked; Resume and Stop stay available.
- Blender is started with argument lists (no shell). When packaged, PyInstaller/AppImage library variables such as `LD_LIBRARY_PATH` are removed from Blender's environment.

## Limitations

- No pre-flight checks, file validation or missing-asset warnings. Render Night Mini runs Blender and reports what Blender returns.
- **Compositor File Output nodes keep their own paths.** The per-file output folder only redirects Blender's normal render output. Paths written by compositor File Output nodes are not changed.
- **Unsigned builds.** Linux and Windows builds are not code-signed. The macOS app is ad-hoc signed in CI for notifications, but it is not notarized (SmartScreen on Windows, Gatekeeper on macOS). Linux AppImage builds use the system graphics libraries.
- Blender is not bundled. Render Night Mini calls the Blender you install.
- Video encoding needs Blender's FFmpeg support. Unsupported codec/container combinations fail like any Blender error, and the temporary frames are kept so the frames are not lost.

## Development

Requires Python 3.11+ and, for real rendering tests, Blender 4.x/5.x.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python PySide6-Essentials PyInstaller desktop-notifier pytest pillow
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest
QT_QPA_PLATFORM=offscreen .venv/bin/python -m render_night_mini
```

Packaging (PyInstaller plus platform tool):

```sh
.venv/bin/python -m PyInstaller --noconfirm --clean packaging/render-night-mini.spec
bash packaging/build_appimage.sh dist/RenderNightMini 0.1.0 dist/RenderNightMini-0.1.0-x86_64.AppImage
```

The GitHub Actions workflow (`.github/workflows/build.yml`) runs the same build on Linux, Windows and macOS and ad-hoc signs the macOS app bundle before making the dmg. A pushed tag without a hyphen (such as `v0.1.0`) attaches the `.AppImage`, portable `.exe` and `.dmg` to a full release after all three builds succeed. Tags with a hyphen (such as `v0.2.0-alpha`) publish a pre-release instead.
