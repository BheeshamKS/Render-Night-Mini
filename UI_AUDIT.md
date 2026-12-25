# UI Audit — Render Night Mini

Audit of the Phase 6 UI before the Blender-panel overhaul. This audit changes no render, pause, video, history or shutdown logic.

## Method

- Captured offscreen with `widget.grab()` at 420×840 (100%): `empty`, `one_file`, `ten_files`, `multiple_ranges`, `rendering`, `paused`, `shutdown`. Files: `docs/ui/before/`.
- Repeated at 125% and 150% (`QT_SCALE_FACTOR=1.25`, `1.5`): 525×1050 and 630×1260 pixels. Qt scales the same logical layout, so no text was clipped at these factors.
- Measured geometry at window heights 520, 560, 600, 700 and 840 with three files and a three-range file.
- Sent wheel events to unfocused combo boxes and walked the focus chain with `focusNextChild()`.
- Compared against Blender 5.3.1: colours were read from `bpy.context.preferences.themes[0]` and a Properties editor screenshot (`docs/ui/blender-reference-properties.png`).

## Critical (must fix)

1. **Mouse wheel changes values while scrolling.**
   - An unfocused `mode_combo` in the file list changed `1 → 0 → 1` from wheel events while the list had focus. A focused combo also changed.
   - `blender_combo` changed on a wheel event without focus.
   - Scrolling the queue over a mode or Blender dropdown can therefore change render settings by accident.
2. **Panels overlap and clip at small window heights.**
   - With the log expanded and the window at 520 px, the minimum size hint is 623 px but the window stays 520 px.
   - Measured: `file_list` bottom is 317 px while `render_button` starts at 305 px (overlap). `log_toggle` is only 2 px high. `log_output` (y 393..505) overlaps `history_combo` (y 482..510).
   - Resizing from 840 to 520 with the log open reproduces this jump over other controls.
3. **Tab order does not follow the screen, and several controls have no visible focus.**
   - The focus chain starts: `blenderCombo`, `browseBlenderButton`, `addFilesButton`, **`FileListWidget`** (a scroll area stop with no visible focus), `shutdownCheck`, `soundCheck`, `renderButton`, `logToggle`, then finally the first row: checkbox, remove, mode, folder.
   - Row controls belong with their row, before the options and transport buttons. Dynamic rebuilds (mode change, add/remove range) lose any order.
   - Buttons, tool buttons, checkboxes, the log toggle and the shutdown button have no `:focus` style. Only combo boxes and line edits show a blue border. Checkboxes have no focus ring at all.
4. **Colour semantics are wrong.**
   - Orange is used as brand, primary action, progress, checkbox, outline and warning colour: header bar, dashed Add button, Render button, progress chunk, checked checkboxes, shutdown overlay border/title/button.
   - The brief: blue marks active controls, orange marks selection only. The file list has no selection state at all.
5. **Several disabled and hint texts fail contrast.**
   - Measured ratios: disabled Render `#a89683` on `#5a4632` = 3.12:1; disabled standard button `#696969` on `#292929` = 2.65:1; disabled field `#777777` on `#222222` = 3.55:1; empty hint `#7f7f7f` on `#1e1e1e` = 4.16:1.
   - Disabled controls become hard to read, especially in rendering and paused states.
6. **The font is not bundled and differs by machine.**
   - On the audit machine the UI fell back to Cantarell 12 px (Inter is not installed). The stylesheet also lists JetBrains Mono, Consolas and DejaVu Sans Mono fallbacks for frame fields and logs.
   - The brief requires bundled Inter with its licence and small, consistent text.

## Warning (should fix)

7. **Generic card-inside-card layout.**
   - Every block is a bordered, rounded card (`QFrame#panel`, radius 6); every file is another bordered card (radius 5, 6 px gaps) inside it. Controls are also rounded bordered boxes (radius 4). This is the SaaS card kit, not a Blender editor.
8. **Oversized controls and type.**
   - Blender's panel controls are about 22 px high. Here inputs/combos are 28 px, Add files is 42 px, Render/Pause/Stop are 38 px, and the shutdown button is 68 px.
   - Section labels are 10 px bold ALL CAPS, the brand is 11 px extra bold ALL CAPS, and the countdown is 27 px. Blender uses regular-weight title-case panel names around 11 px.
9. **Text glyphs stand in for icons.**
   - `⋮⋮` drag handle, `×` remove, `▸`/`▾` log triangle, `…` in Browse/Folder, `+` in Add range, `·` in meta/history/Blender items. There is no icon set, no shared stroke style and several characters change shape between fonts.
10. **Property rows do not follow the label/control rule.**
    - Blender puts a right-aligned label on the left and controls in a column on the right, with related controls joined by 1 px separators.
    - Here `Frame`, `Start`, `End` and `At frame` labels sit inline with fields. Every field and button has its own border and gap. `Browse`, `Folder`, `Reset` and `Add range` are separate boxes.
11. **Frame fields are plain text boxes.**
    - No drag-to-change, no click-to-select for typing, centred text is absent, and each field carries its own border and monospace fallback.
12. **File list is not a Blender UIList.**
    - Rows are tall cards with gaps and borders, not tight rows with hover and selection.
    - State is shown by tinted card borders and backgrounds only (running = blue border/tint, done = green border/tint, failed = red border/tint, drag-over = orange border). There is no icon or text cue, and selected state does not exist.
    - Row height is about 124 px, so fewer than half of ten files fit.
13. **Long names and folder rows.**
    - Middle elision and tooltips work for file names and folders.
    - The overridden folder path is blue (`BLUE_SOFT`), so a read-only label looks like an active link or control. The Reset button appears and shrinks the path label. The frame hint competes with the mode combo in the same line.
14. **Log panel.**
    - Hard-coded colours live in `main_window.py` (`LOG_COLORS`, inline `<span style="color:…">`). Warning `#ffc266` is not in the theme file.
    - It is an all-caps bold text toggle with a text triangle, nested in another bordered card; output uses a fallback monospace font. An expanded log cannot fit at small window heights (finding 2).
15. **Empty state and history row.**
    - Empty queue is a large blank card with a centred two-line hint in a low-contrast grey.
    - History is an unlabelled combo at the bottom with a dot-separated placeholder, styled unlike any other property row; disabled contrast is poor.
16. **Header chrome.**
    - Orange vertical bar + `RENDER NIGHT MINI` + right meta is generic app branding. A Blender-like editor header is a single dark strip with the title and a quiet count.
17. **Shutdown overlay.**
    - 2 px orange border, all-caps orange title, 27 px countdown, 68 px orange button with 7 px radius and bright hover; it does not use the Blender palette. The button must stay large for safety (`minimumHeight() >= 50` is tested), but the rest should be compact and Blender-like.
18. **No single source for colours and sizes.**
    - Radii 3/4/5/6/7/8 px, type 10/11/12/27 px, and greys `#141414` to `#2c2c2c` are hard-coded across `theme.py`, `widgets.py` and `main_window.py`. Layout sizes are magic numbers in layout code.

## Opportunity (considered, not required)

- Add keyboard reorder for queue rows. Drag reorder exists; keyboard reorder is not in the brief, so it is not added.
- Collapse sub-settings per file. All row controls are needed by the current workflow and tests, so they stay on the row.
- Motion and transitions. Not needed for a native Blender panel; Blender does not animate panel opens.

## Checks requested by the brief

| Check | Before result |
| --- | --- |
| Wheel changes values while scrolling | Fails: unfocused combos change; see finding 1 |
| Clipping/jumping layouts on resize | Fails with log expanded below 623 px; see finding 2 |
| Long file names | Middle elision + tooltip works; folder override colour is misleading; see finding 13 |
| Enabled/disabled button states | States exist and match engine; contrast and styling fail; see findings 5, 8 |
| Focus rings | Missing on buttons, checkboxes, log toggle and overlay button; see finding 3 |
| Tab order | Wrong: scroll area stop and row controls after Log; see finding 3 |
| Scaling at 100%, 125%, 150% | No clipping at 125/150% in the tested states (logical layout scales); fixed pixel sizes still need compact 4 px-grid values; see findings 8, 18 |

## After the overhaul

- All colours (Blender 5.3.1 theme: `#303030` editor, `#3d3d3d` panels, `#545454` controls, `#4772b3` active, `#ffaf29` selection, `#e6e6e6` text) and sizes live in `render_night_mini/ui/theme.py`. Log colours and timestamp colour are in the same file.
- Inter is bundled under `render_night_mini/resources/fonts/` with its OFL licence. Offscreen probe: `Inter 11` for the window, `Inter 10` for the log.
- Icons come from one geometry set in `render_night_mini/ui/icons.py` (16 px grid, 1.5 px stroke). The static `check.svg` and `chevron-down.svg` files are removed.
- The seven states are recaptured in `docs/ui/after/` and checked against `docs/ui/blender-reference-properties.png`.

| Check | After result |
| --- | --- |
| Wheel changes values while scrolling | Pass: wheel events on unfocused `mode_combo` and `blender_combo` are rejected and the index stays. A focused combo still changes, as a Blender value control does. |
| Clipping/jumping layouts on resize | Pass: with the log open the minimum height is 578 px and the window grows to 578 instead of overlapping (`file_list` bottom 244, `render_button` top 342; `log_output` bottom 536, `history_combo` top 548). After closing the log the minimum returns to 520 and a request for 520 shrinks the window back to 520. |
| Long file names | Pass: middle elision and tooltips remain; an overridden folder path uses normal text colour, not link blue; Reset sits inside the joined folder group. |
| Enabled/disabled button states | Pass: engine-driven states are unchanged. Controls are 22 px high (shutdown button 52 px, above the tested 50 px minimum). Enabled Render is blue; disabled controls use `#a8a8a8` on `#3d3d3d` (4.57:1) or `#282828` (6.20:1). Render is `#ffffff` on `#4772b3` (4.85:1). |
| Focus rings | Pass: every focusable control has a themed `:focus` border. Offscreen captures showed the light ring on the blue Render button, the blue ring around a focused checkbox and the focus state on a frame field. |
| Tab order | Pass (log closed): Blender header → Blender combo → Browse → Queue header → Add → each row (checkbox → remove → mode → frame fields → range remove → Add Range → Folder) → When Done header → shutdown/sound → Render header → Render → Log toggle → History, then wraps. The scroll area is no longer a tab stop, and focusing a row control selects its row. |
| Frame fields | Pass: a press selects the whole value; a +30 px drag changes start `1 → 16` (4 px threshold, 2 px per frame); a click without drag selects the value for typing. |
| Row hover, selection, state | Pass: hover row background is `#323232`; the selected row has a `#ffaf29` left bar and name; state icons moved before the name; row height is about 107–159 px depending on mode. |
| Scaling at 100%, 125%, 150% | Pass: empty, ten-files and multi-range states captured at 420×840, 525×1050 and 630×1260 pixels with no clipping. Text and controls scale with the display factor. |
