from __future__ import annotations

from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtWidgets import QApplication, QFileDialog, QToolButton

from render_night_mini.config import SettingsStore
from render_night_mini.models import FrameRange, RenderItem
from render_night_mini.ui.main_window import MainWindow
from render_night_mini.ui.widgets import FileRow, blend_paths_from_mime


def _set_mode(row: FileRow, mode: str) -> None:
    index = row.mode_combo.findData(mode)
    assert index >= 0
    row.mode_combo.setCurrentIndex(index)


def _add(window: MainWindow, count: int) -> list[RenderItem]:
    paths = [f"/tmp/project/clip_{index:02d}.blend" for index in range(count)]
    added = window.file_list.add_paths(paths)
    for _ in range(3):
        QApplication.processEvents()
    return added


def test_shell_defaults_and_vertical_order(window, qapp):
    assert window.width() == 420
    assert window.minimumHeight() < 2000
    assert window.shutdown_check.isChecked() is False
    assert window.sound_check.isChecked() is False
    assert window.log_toggle.isChecked() is False
    assert window.log_output.isVisible() is False
    assert window.render_button.isEnabled() is False
    assert window.pause_button.isEnabled() is False
    assert window.stop_button.isEnabled() is False
    assert window.current_frame_label.text() == "Frame: —"
    assert window.progress_bar.value() == 0
    assert window.history_combo.count() == 1

    window.show()
    qapp.processEvents()
    ys = [
        window.blender_combo.mapTo(window, window.blender_combo.rect().topLeft()).y(),
        window.add_files_button.mapTo(window, window.add_files_button.rect().topLeft()).y(),
        window.file_list.mapTo(window, window.file_list.rect().topLeft()).y(),
        window.shutdown_check.mapTo(window, window.shutdown_check.rect().topLeft()).y(),
        window.render_button.mapTo(window, window.render_button.rect().topLeft()).y(),
        window.log_toggle.mapTo(window, window.log_toggle.rect().topLeft()).y(),
        window.history_combo.mapTo(window, window.history_combo.rect().topLeft()).y(),
    ]
    assert ys == sorted(ys)


def test_width_is_fixed_and_height_is_resizable(window, qapp):
    window.resize(500, 700)
    qapp.processEvents()
    assert window.width() == 420
    assert window.height() == 700
    window.resize(420, 560)
    qapp.processEvents()
    assert window.height() == 560
    window.resize(420, 900)
    qapp.processEvents()
    assert window.height() == 900


def test_twenty_files_fit_and_scroll_without_horizontal_overflow(window, qapp):
    items = _add(window, 20)
    for _ in range(4):
        qapp.processEvents()
    assert len(items) == 20
    assert len(window.file_list.rows) == 20
    assert window.file_list.verticalScrollBar().maximum() > 0
    assert window.file_list.horizontalScrollBar().maximum() == 0
    assert window.width() == 420
    for row in window.file_list.rows:
        assert row.width() <= window.file_list.viewport().width()
        assert row.checkbox is not None
        assert row.remove_button is not None
        assert row.folder_button is not None
        assert row.mode_combo.count() == 4
    assert window.header_meta.text() == "20 files  ·  20 on"
    assert window.render_button.isEnabled() is True


def test_add_files_button_uses_dialog_and_ignores_non_blend(window, monkeypatch):
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileNames",
        staticmethod(lambda *args, **kwargs: (["/tmp/a.blend", "/tmp/notes.txt", "/tmp/B.BLEND"], "")),
    )
    window.add_files_button.click()
    names = [item.display_name for item in window.file_list.items()]
    assert names == ["a.blend", "B.BLEND"]


def test_blend_drop_filter():
    mime = QMimeData()
    mime.setUrls(
        [
            QUrl.fromLocalFile("/tmp/one.blend"),
            QUrl.fromLocalFile("/tmp/two.txt"),
            QUrl.fromLocalFile("/tmp/three.BLEND"),
        ]
    )
    assert blend_paths_from_mime(mime) == ["/tmp/one.blend", "/tmp/three.BLEND"]

    bad = QMimeData()
    bad.setText("one.blend")
    assert blend_paths_from_mime(bad) == []


def test_validate_single_range_and_multiple_ranges(window, qapp):
    _add(window, 1)
    row = window.file_list.rows[0]
    assert window.render_button.isEnabled()

    _set_mode(row, "single")
    assert row.single_edit is not None
    row.single_edit.setText("")
    assert window.render_button.isEnabled() is False
    assert row.error_label.text() == "Enter a frame"
    row.single_edit.setText("12")
    assert window.render_button.isEnabled() is True
    assert row.error_label.isVisible() is False
    assert row.item.single_frame == "12"

    _set_mode(row, "range")
    assert len(row.range_editors) == 1
    editor = row.range_editors[0]
    editor.start_edit.setText("20")
    editor.end_edit.setText("10")
    assert row.error_label.text() == "End is lower than start"
    assert window.render_button.isEnabled() is False
    editor.end_edit.setText("")
    assert row.error_label.text() == "Enter start and end frames"
    editor.start_edit.setText("10")
    editor.end_edit.setText("20")
    assert row.error_label.isVisible() is False
    assert window.render_button.isEnabled() is True

    _set_mode(row, "ranges")
    assert len(row.range_editors) == 1
    add_button = row.mode_area.findChild(QToolButton, "addRangeButton")
    assert add_button is not None
    add_button.click()
    qapp.processEvents()
    assert len(row.range_editors) == 2
    assert len(row.item.ranges) == 2
    second = row.range_editors[1]
    second.start_edit.setText("30")
    second.end_edit.setText("25")
    assert row.error_label.text() == "Range 2: End is lower than start"
    assert window.render_button.isEnabled() is False
    second.end_edit.setText("40")
    assert window.render_button.isEnabled() is True

    second.remove_button.click()
    qapp.processEvents()
    assert len(row.item.ranges) == 1
    row.range_editors[0].remove_button.click()
    qapp.processEvents()
    assert row.item.ranges == []
    assert row.error_label.text() == "Add a range"
    assert window.render_button.isEnabled() is False
    row.mode_area.findChild(QToolButton, "addRangeButton").click()
    qapp.processEvents()
    assert window.render_button.isEnabled() is True


def test_unchecked_invalid_file_does_not_block(window, qapp):
    _add(window, 2)
    first, second = window.file_list.rows
    _set_mode(second, "single")
    second.single_edit.setText("")
    assert window.render_button.isEnabled() is False
    second.checkbox.setChecked(False)
    assert window.render_button.isEnabled() is True
    assert second.item.checked is False
    first.checkbox.setChecked(False)
    assert window.render_button.isEnabled() is False


def test_output_folder_override_and_reset(window, qapp, monkeypatch):
    _add(window, 2)
    row = window.file_list.rows[0]
    assert row.item.output_dir is None
    assert row.folder_label.full_text() == "From .blend"
    assert row.folder_reset_button.isVisible() is False

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: "/tmp/out one"))
    row.folder_button.click()
    qapp.processEvents()
    assert row.item.output_dir == "/tmp/out one"
    assert row.folder_label.full_text() == "/tmp/out one"
    assert row.folder_reset_button.isVisible() is True
    assert window.file_list.rows[1].item.output_dir is None

    row.folder_reset_button.click()
    qapp.processEvents()
    assert row.item.output_dir is None
    assert row.folder_label.full_text() == "From .blend"
    assert row.folder_reset_button.isVisible() is False


def test_remove_and_reorder(window, qapp):
    _add(window, 3)
    items = window.file_list.items()
    a, b, c = (item.id for item in items)

    assert window.file_list.reorder(c, a, after=False) is True
    assert [item.path.rsplit("/", 1)[-1] for item in window.file_list.items()] == [
        "clip_02.blend",
        "clip_00.blend",
        "clip_01.blend",
    ]
    assert window.file_list.reorder(c, a, after=True) is True
    assert [item.path.rsplit("/", 1)[-1] for item in window.file_list.items()] == [
        "clip_00.blend",
        "clip_02.blend",
        "clip_01.blend",
    ]
    assert window.file_list.reorder(a, a) is False

    window.file_list.rows[1].remove_button.click()
    qapp.processEvents()
    assert [item.id for item in window.file_list.items()] == [a, b]


def test_collapsible_log_and_red_error_text(window, qapp):
    assert window.log_output.isVisible() is False
    window.append_log("Blender failed", "error")
    assert "(1)" in window.log_toggle.text()
    window.log_toggle.click()
    qapp.processEvents()
    assert window.log_output.isVisible() is True
    assert "Blender failed" in window.log_output.toPlainText()
    assert "#ff6b5e" in window.log_output.toHtml()
    assert "(1)" not in window.log_toggle.text()
    window.log_toggle.click()
    qapp.processEvents()
    assert window.log_output.isVisible() is False


def test_progress_and_current_frame_helpers(window):
    window.set_progress(0.5, 12)
    assert window.progress_bar.value() == 500
    assert window.current_frame_label.text() == "Frame: 12"
    window.set_progress(None, None)
    assert window.progress_bar.value() == 0
    assert window.current_frame_label.text() == "Frame: —"


def test_blender_choice_is_remembered(qapp, tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    win = MainWindow(store)
    win.set_blender_installations(
        [
            {"path": "/usr/bin/blender", "version": "5.3.1"},
            {"path": "/opt/blender-4.2/blender", "version": "4.2.0"},
        ]
    )
    assert win.selected_blender_path() == "/usr/bin/blender"
    assert store.blender_path == "/usr/bin/blender"
    win.blender_combo.setCurrentIndex(1)
    assert store.blender_path == "/opt/blender-4.2/blender"
    win.close()

    reopened = MainWindow(SettingsStore(path))
    reopened.set_blender_installations(
        [
            {"path": "/usr/bin/blender", "version": "5.3.1"},
            {"path": "/opt/blender-4.2/blender", "version": "4.2.0"},
        ]
    )
    assert reopened.selected_blender_path() == "/opt/blender-4.2/blender"
    reopened.browse_blender_button.click() if False else None
    reopened.close()


def test_browse_blender_adds_custom_entry(window, monkeypatch, qapp):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("/opt/custom/blender", "")))
    window.browse_blender_button.click()
    assert window.selected_blender_path() == "/opt/custom/blender"
    assert window.store.blender_path == "/opt/custom/blender"
    assert "Custom" in window.blender_combo.currentText()


def test_history_dropdown_reloads_without_rendering(window, store, qapp):
    store.add_history(
        [
            RenderItem("/tmp/history/clip.blend", mode="range", ranges=[FrameRange("2", "8")], output_dir="/tmp/x"),
            RenderItem("/tmp/history/other.blend", checked=False, mode="single", single_frame="4"),
        ],
        created_at="2026-12-25T21:00:00+00:00",
    )
    window.refresh_history()
    assert window.history_combo.count() == 2
    called = []
    window.render_handler = lambda: called.append(True)

    window.history_combo.activated.emit(1)
    qapp.processEvents()
    loaded = window.file_list.items()
    assert [item.path for item in loaded] == ["/tmp/history/clip.blend", "/tmp/history/other.blend"]
    assert loaded[0].ranges[0].to_dict() == {"start": "2", "end": "8"}
    assert loaded[0].output_dir == "/tmp/x"
    assert loaded[1].checked is False
    assert called == []
    assert window.history_combo.currentIndex() == 0
    assert "Loaded saved queue" in window.log_output.toPlainText()
