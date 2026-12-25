# Decisions

Short notes on choices made where the build prompt leaves room. Newest at the bottom.

## Phase 1 — UI shell

- **Single window, fixed width.** The window is locked to 420 px wide and can be resized vertically. The Log panel is the collapsible section and starts collapsed.
- **Only checked files block Render.** Frame fields are validated for checked files only: blank/non-integer fields and `end < start` disable Render. Unchecked files never block the queue. Nothing checks whether a `.blend` exists or is valid.
- **Defaults for new frame modes.** Single starts at frame `1`; Range starts at `1–1`; Multiple ranges starts with one `1–1` range. Ranges can all be removed while editing; the row then asks for at least one range.
- **Qt binding.** `PySide6-Essentials` is used instead of the full `PySide6` bundle. It provides QtCore, QtGui and QtWidgets and keeps the install and packaged builds smaller.
- **Look.** Fusion style with a generated dark stylesheet, orange primary actions and blue accents. Queue rows are cards with a drag grip on the left; order is changed by dragging the grip.
- **App data.** JSON lives in `RenderNightMini/` under `%APPDATA%` on Windows, `~/Library/Application Support/` on macOS, and `$XDG_CONFIG_HOME/render-night-mini` (or `~/.config/render-night-mini`) on Linux. `RNM_DATA_DIR` overrides the folder for tests.
