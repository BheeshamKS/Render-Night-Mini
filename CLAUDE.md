# Render Night Mini — project rules

You are building **Render Night Mini**, a small desktop app that renders a queue of `.blend` files through Blender's command line. It does only that.

## Stack

- Python 3.11+, PySide6, packaged with PyInstaller
- Windows, Linux, macOS
- Storage: plain JSON in the OS app-data folder. No database.

## Hard rules

- No pre-flight checks, file validation or missing-asset warnings. Never block a render. Run it and report what Blender returns.
- Never save or modify the user's `.blend` file.
- Output path, format, engine, samples, resolution, scene and camera come from the file. The only overrides are: frame range, a per-file output folder if chosen, and forced overwrite.
- Everything is on one screen. No settings pages. Add no features that are not listed here.
- Launch Blender with argument lists (never `shell=True`). Do not use `--factory-startup`, so the user's GPU preferences still apply.
- When packaged, remove PyInstaller/AppImage library variables (such as `LD_LIBRARY_PATH`) from Blender's environment.
- Keep the UI responsive: use `QProcess` or worker threads.
- Check `bpy` API names against the installed Blender version. Do not guess them.

## Working rules

- Keep the machine usable while working. Do not open windows on the real desktop, play sound, steal focus or run heavy CPU/GPU renders. Use `QT_QPA_PLATFORM=offscreen` and tiny low-sample test scenes.
- Never run a real shutdown in testing. Use a dry-run flag.
- Do not interrupt with questions. Make the simplest choice and note it in `DECISIONS.md`.
- Commit and push each finished feature to GitHub as BheeshamKS (bheeshamkumarsajnani3@gmail.com). Releases are alpha, starting at v0.1.
