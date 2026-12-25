"""Queue list, file rows and small reusable controls."""

from __future__ import annotations

import os

from PySide6.QtCore import QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QDrag, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QCheckBox,
)

from ..models import FRAME_MODES, FrameRange, RenderItem

ROW_ID_MIME = "application/x-rnm-row-id"


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def is_blend_file(path: str) -> bool:
    return path.lower().endswith(".blend")


def blend_paths_from_mime(mime: QMimeData | None) -> list[str]:
    if mime is None or not mime.hasUrls():
        return []
    paths: list[str] = []
    for url in mime.urls():
        if not url.isLocalFile():
            continue
        path = url.toLocalFile()
        if is_blend_file(path):
            paths.append(path)
    return paths


def has_blend_urls(mime: QMimeData | None) -> bool:
    return bool(blend_paths_from_mime(mime))


def _set_prop(widget: QWidget, name: str, value: object) -> None:
    widget.setProperty(name, value)
    repolish(widget)


class ElidedLabel(QLabel):
    """A label that elides long paths and keeps the full text in its tooltip."""

    def __init__(self, text: str = "", mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle, parent=None):
        super().__init__(parent)
        self._full_text = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(30)
        self._apply_text()

    def full_text(self) -> str:
        return self._full_text

    def setFullText(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._apply_text()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._apply_text()

    def _apply_text(self) -> None:
        available = max(10, self.width() - 2)
        super().setText(self.fontMetrics().elidedText(self._full_text, self._mode, available))
        self.setToolTip(self._full_text)


class DragHandle(QLabel):
    """Grip used to start a queue-row drag."""

    def __init__(self, row: "FileRow", parent=None):
        super().__init__("⋮⋮", parent)
        self._row = row
        self._press_pos: QPoint | None = None
        self.setObjectName("dragHandle")
        self.setToolTip("Drag to reorder")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setFixedWidth(16)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            self._row.set_active_drag_source(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press_pos is None:
            return
        distance = (event.position().toPoint() - self._press_pos).manhattanLength()
        if distance >= QApplication.startDragDistance():
            self._press_pos = None
            self._row.start_drag()
            self._row.set_active_drag_source(False)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._press_pos = None
        self._row.set_active_drag_source(False)
        super().mouseReleaseEvent(event)


class RangeEditor(QWidget):
    """Start/end fields for one frame range."""

    changed = Signal()
    remove_requested = Signal()

    def __init__(self, frame_range: FrameRange, removable: bool = False, parent=None):
        super().__init__(parent)
        self.frame_range = frame_range
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        start_label = QLabel("Start")
        start_label.setObjectName("mutedLabel")
        self.start_edit = QLineEdit(str(frame_range.start))
        self.start_edit.setObjectName("frameEdit")
        self.start_edit.setFixedWidth(56)
        self.start_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.start_edit.setAccessibleName("Range start frame")

        end_label = QLabel("End")
        end_label.setObjectName("mutedLabel")
        self.end_edit = QLineEdit(str(frame_range.end))
        self.end_edit.setObjectName("frameEdit")
        self.end_edit.setFixedWidth(56)
        self.end_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.end_edit.setAccessibleName("Range end frame")

        layout.addWidget(start_label)
        layout.addWidget(self.start_edit)
        layout.addSpacing(2)
        layout.addWidget(end_label)
        layout.addWidget(self.end_edit)

        self.remove_button: QToolButton | None = None
        if removable:
            self.remove_button = QToolButton()
            self.remove_button.setObjectName("rangeRemoveButton")
            self.remove_button.setText("×")
            self.remove_button.setToolTip("Remove this range")
            self.remove_button.setAccessibleName("Remove range")
            self.remove_button.setFixedSize(22, 22)
            self.remove_button.clicked.connect(self.remove_requested.emit)
            layout.addWidget(self.remove_button)

        layout.addStretch(1)

        self.start_edit.textChanged.connect(self._on_text_changed)
        self.end_edit.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self, _text: str) -> None:
        self.frame_range.start = self.start_edit.text()
        self.frame_range.end = self.end_edit.text()
        self.changed.emit()

    def mark_invalid(self, invalid: bool) -> None:
        _set_prop(self.start_edit, "invalid", invalid)
        _set_prop(self.end_edit, "invalid", invalid)


class FileRow(QFrame):
    """One compact card in the file list."""

    changed = Signal(str)
    remove_requested = Signal(str)
    reorder_requested = Signal(str, str, bool)  # source id, target id, insert after
    files_dropped = Signal(list)

    def __init__(self, item: RenderItem, parent=None):
        super().__init__(parent)
        self.item = item
        self.mode_area_layout: QVBoxLayout | None = None
        self.range_editors: list[RangeEditor] = []
        self.single_edit: QLineEdit | None = None
        self._drop_active = False

        self.setObjectName("fileRow")
        self.setProperty("state", "")
        self.setProperty("dragOver", False)
        self.setAcceptDrops(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(7, 6, 7, 6)
        outer.setSpacing(4)

        # Line 1: drag handle, checkbox, file name, remove.
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        self.drag_handle = DragHandle(self)
        self.checkbox = QCheckBox()
        self.checkbox.setChecked(bool(item.checked))
        self.checkbox.setToolTip("Render this file")
        self.checkbox.setAccessibleName(f"Render {item.display_name}")
        self.checkbox.setFixedWidth(18)
        self.name_label = ElidedLabel(item.display_name, Qt.TextElideMode.ElideMiddle)
        self.name_label.setObjectName("filenameLabel")
        self.name_label.setToolTip(item.path)
        self.remove_button = QToolButton()
        self.remove_button.setObjectName("removeButton")
        self.remove_button.setText("×")
        self.remove_button.setToolTip("Remove from queue")
        self.remove_button.setAccessibleName("Remove file")
        self.remove_button.setFixedSize(22, 22)

        top.addWidget(self.drag_handle)
        top.addWidget(self.checkbox)
        top.addWidget(self.name_label, 1)
        top.addWidget(self.remove_button)
        outer.addLayout(top)

        # Line 2: frame mode and its inputs.
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(6)
        mode_label = QLabel("Frame")
        mode_label.setObjectName("mutedLabel")
        mode_label.setFixedWidth(34)
        self.mode_combo = QComboBox()
        self.mode_combo.setObjectName("modeCombo")
        self.mode_combo.setFixedWidth(132)
        for mode_id, label in FRAME_MODES:
            self.mode_combo.addItem(label, mode_id)
        index = self.mode_combo.findData(item.mode)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self.mode_combo.setAccessibleName(f"Frame mode for {item.display_name}")
        self.mode_hint = QLabel("")
        self.mode_hint.setObjectName("mutedLabel")
        self.mode_hint.setVisible(False)
        mode_row.addWidget(mode_label)
        mode_row.addWidget(self.mode_combo)
        mode_row.addWidget(self.mode_hint)
        mode_row.addStretch(1)
        outer.addLayout(mode_row)

        self.mode_area = QWidget()
        self.mode_area_layout = QVBoxLayout(self.mode_area)
        self.mode_area_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_area_layout.setSpacing(3)
        outer.addWidget(self.mode_area)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorHint")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        outer.addWidget(self.error_label)

        # Line 3: output folder.
        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(5)
        self.folder_button = QToolButton()
        self.folder_button.setObjectName("folderButton")
        self.folder_button.setText("Folder…")
        self.folder_button.setToolTip("Choose an output folder for this file only")
        self.folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_label = ElidedLabel("From .blend", Qt.TextElideMode.ElideMiddle)
        self.folder_label.setObjectName("folderLabel")
        self.folder_reset_button = QToolButton()
        self.folder_reset_button.setObjectName("folderResetButton")
        self.folder_reset_button.setText("Reset")
        self.folder_reset_button.setToolTip("Use the .blend file's output folder")
        self.folder_reset_button.setCursor(Qt.CursorShape.PointingHandCursor)

        folder_row.addWidget(self.folder_button)
        folder_row.addWidget(self.folder_label, 1)
        folder_row.addWidget(self.folder_reset_button)
        outer.addLayout(folder_row)

        self.checkbox.toggled.connect(self._on_checked)
        self.remove_button.clicked.connect(lambda: self.remove_requested.emit(self.item.id))
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.folder_button.clicked.connect(self.choose_output_folder)
        self.folder_reset_button.clicked.connect(lambda: self.set_output_dir(None))

        self._refresh_folder_widgets()
        self._build_mode_area()
        self._update_validation()

    # ---- state updates -------------------------------------------------
    def _on_checked(self, checked: bool) -> None:
        self.item.checked = bool(checked)
        self.changed.emit(self.item.id)

    def _on_mode_changed(self, _index: int) -> None:
        mode = self.mode_combo.currentData() or "default"
        self.item.mode = mode
        if mode in ("range", "ranges"):
            self.item.ensure_ranges()
        self._build_mode_area()
        self._notify()

    def _notify(self) -> None:
        self._update_validation()
        self.changed.emit(self.item.id)

    def _clear_mode_area(self) -> None:
        self.range_editors = []
        self.single_edit = None
        if self.mode_area_layout is None:
            return
        while self.mode_area_layout.count():
            child = self.mode_area_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            else:
                sub = child.layout()
                if sub is not None:
                    _clear_layout(sub)

    def _build_mode_area(self) -> None:
        self._clear_mode_area()
        if self.mode_area_layout is None:
            return
        mode = self.item.mode
        self.mode_hint.setVisible(False)

        self.mode_area.setVisible(mode != "default")
        if mode == "default":
            self.mode_hint.setText("File's own range and step")
            self.mode_hint.setVisible(True)
        elif mode == "single":
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(5)
            caption = QLabel("At frame")
            caption.setObjectName("mutedLabel")
            self.single_edit = QLineEdit(str(self.item.single_frame))
            self.single_edit.setObjectName("frameEdit")
            self.single_edit.setFixedWidth(62)
            self.single_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
            self.single_edit.setAccessibleName("Single frame")
            self.single_edit.textChanged.connect(self._on_single_changed)
            row.addWidget(caption)
            row.addWidget(self.single_edit)
            row.addStretch(1)
            self.mode_area_layout.addWidget(holder)
        elif mode == "range":
            self.item.ensure_ranges()
            editor = RangeEditor(self.item.ranges[0], removable=False)
            editor.changed.connect(self._on_range_changed)
            self.range_editors.append(editor)
            self.mode_area_layout.addWidget(editor)
        elif mode == "ranges":
            if not self.item.ranges:
                empty = QLabel("No ranges — press + Add range")
                empty.setObjectName("mutedLabel")
                self.mode_area_layout.addWidget(empty)
            for index, frame_range in enumerate(list(self.item.ranges)):
                editor = RangeEditor(frame_range, removable=True)
                editor.changed.connect(self._on_range_changed)
                editor.remove_requested.connect(lambda i=index: self._remove_range(i))
                self.range_editors.append(editor)
                self.mode_area_layout.addWidget(editor)
            add_holder = QWidget()
            add_row = QHBoxLayout(add_holder)
            add_row.setContentsMargins(0, 1, 0, 0)
            add_row.setSpacing(0)
            add_button = QToolButton()
            add_button.setObjectName("addRangeButton")
            add_button.setText("+ Add range")
            add_button.setToolTip("Add another frame range")
            add_button.setCursor(Qt.CursorShape.PointingHandCursor)
            add_button.clicked.connect(self._add_range)
            add_row.addWidget(add_button)
            add_row.addStretch(1)
            self.mode_area_layout.addWidget(add_holder)
        self.mode_area.setVisible(mode != "default")
        self._update_validation()

    def _on_single_changed(self, text: str) -> None:
        self.item.single_frame = text
        self._notify()

    def _on_range_changed(self) -> None:
        self._notify()

    def _add_range(self) -> None:
        self.item.ranges.append(FrameRange("1", "1"))
        self._build_mode_area()
        self._notify()

    def _remove_range(self, index: int) -> None:
        if 0 <= index < len(self.item.ranges):
            del self.item.ranges[index]
        self._build_mode_area()
        self._notify()

    def _update_validation(self) -> None:
        error = self.item.validation_error()
        self.error_label.setText(error or "")
        self.error_label.setVisible(bool(error))

        if self.single_edit is not None:
            _set_prop(self.single_edit, "invalid", bool(error))
        for editor in self.range_editors:
            ranges = self.item.ranges
            invalid = False
            if self.item.mode == "range":
                invalid = bool(error)
            elif self.item.mode == "ranges":
                # Recompute per range so only the bad pair turns red.
                from ..models import range_error

                for frame_range in ranges:
                    if editor.frame_range is frame_range:
                        invalid = range_error(frame_range) is not None
                        break
            editor.mark_invalid(invalid)

    # ---- output folder -------------------------------------------------
    def _refresh_folder_widgets(self) -> None:
        overridden = bool(self.item.output_dir)
        self.folder_label.setFullText(self.item.folder_label)
        _set_prop(self.folder_label, "overridden", overridden)
        self.folder_reset_button.setVisible(overridden)

    def choose_output_folder(self) -> None:
        start_dir = self.item.output_dir or os.path.dirname(self.item.path) or os.path.expanduser("~")
        folder = QFileDialog.getExistingDirectory(self, "Output folder for this file", start_dir)
        if folder:
            self.set_output_dir(folder)

    def set_output_dir(self, folder: str | None) -> None:
        self.item.set_output_dir(folder)
        self._refresh_folder_widgets()
        self._update_validation()
        self.changed.emit(self.item.id)

    # ---- appearance ----------------------------------------------------
    def set_state(self, state: str, message: str | None = None) -> None:
        """Mark a row running, done or failed (empty string clears it)."""

        _set_prop(self, "state", state)
        if message:
            self.setToolTip(message)
        elif state == "":
            self.setToolTip("")

    def _set_drop_active(self, active: bool) -> None:
        if self._drop_active != active:
            self._drop_active = active
            _set_prop(self, "dragOver", active)

    def set_active_drag_source(self, active: bool) -> None:
        self.setWindowOpacity(0.6 if active else 1.0)

    # ---- drag and drop -------------------------------------------------
    def start_drag(self) -> None:
        mime = QMimeData()
        mime.setData(ROW_ID_MIME, self.item.id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        pixmap = self.grab()
        if pixmap.width() > 360:
            pixmap = pixmap.scaledToWidth(360, Qt.TransformationMode.SmoothTransformation)
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(min(24, pixmap.width() // 2), min(20, pixmap.height() // 2)))
        drag.exec(Qt.DropAction.MoveAction)
        self._set_drop_active(False)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime.hasFormat(ROW_ID_MIME) or has_blend_urls(mime):
            event.acceptProposedAction()
            self._set_drop_active(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drop_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        self._set_drop_active(False)
        if mime.hasFormat(ROW_ID_MIME):
            source_id = bytes(mime.data(ROW_ID_MIME)).decode("utf-8", errors="replace")
            after = event.position().y() > (self.height() / 2.0)
            event.acceptProposedAction()
            if source_id and source_id != self.item.id:
                self.reorder_requested.emit(source_id, self.item.id, after)
            return
        paths = blend_paths_from_mime(mime)
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
            return
        event.ignore()


def _clear_layout(layout) -> None:
    while layout.count():
        child = layout.takeAt(0)
        widget = child.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        else:
            sub = child.layout()
            if sub is not None:
                _clear_layout(sub)


class _ListContainer(QWidget):
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fileListContainer")
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if has_blend_urls(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = blend_paths_from_mime(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            event.ignore()


class FileListWidget(QScrollArea):
    """Scrollable, reorderable queue of file rows."""

    changed = Signal()
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[RenderItem] = []
        self.rows: list[FileRow] = []
        self._locked = False

        self.setObjectName("fileList")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setMinimumHeight(160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAcceptDrops(True)

        self._container = _ListContainer()
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(0, 0, 3, 0)
        self._layout.setSpacing(6)
        self.setWidget(self._container)
        self._container.files_dropped.connect(self.files_dropped.emit)
        self._rebuild()

    # ---- data access ---------------------------------------------------
    def items(self) -> list[RenderItem]:
        return list(self._items)

    def checked_items(self) -> list[RenderItem]:
        return [item for item in self._items if item.checked]

    def row_for(self, item_id: str) -> FileRow | None:
        for row in self.rows:
            if row.item.id == item_id:
                return row
        return None

    def validation_errors(self) -> list[tuple[str, str, str]]:
        errors: list[tuple[str, str, str]] = []
        for item in self.checked_items():
            problem = item.validation_error()
            if problem:
                errors.append((item.id, item.display_name, problem))
        return errors

    def can_render(self) -> bool:
        return bool(self.checked_items()) and not self.validation_errors()

    # ---- mutations -----------------------------------------------------
    def set_items(self, items: list[RenderItem]) -> None:
        self._items = list(items)
        self._rebuild()
        self.changed.emit()

    def add_paths(self, paths: list[str]) -> list[RenderItem]:
        added: list[RenderItem] = []
        for raw in paths:
            path = os.path.abspath(os.path.expanduser(str(raw)))
            if not is_blend_file(path):
                continue
            item = RenderItem(path=path)
            self._items.append(item)
            added.append(item)
        if added:
            self._rebuild()
            self.changed.emit()
        return added

    def remove_item(self, item_id: str) -> bool:
        before = len(self._items)
        self._items = [item for item in self._items if item.id != item_id]
        if len(self._items) == before:
            return False
        self._rebuild()
        self.changed.emit()
        return True

    def reorder(self, source_id: str, target_id: str, after: bool = True) -> bool:
        if source_id == target_id:
            return False
        source = next((item for item in self._items if item.id == source_id), None)
        target = next((item for item in self._items if item.id == target_id), None)
        if source is None or target is None:
            return False
        remaining = [item for item in self._items if item.id != source_id]
        target_index = next(i for i, item in enumerate(remaining) if item.id == target_id)
        insert_at = target_index + 1 if after else target_index
        remaining.insert(insert_at, source)
        self._items = remaining
        self._rebuild()
        self.changed.emit()
        return True

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self._container.setEnabled(not self._locked)

    # ---- rendering of the list ----------------------------------------
    def _rebuild(self) -> None:
        while self._layout.count():
            child = self._layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.rows = []

        if not self._items:
            empty = QLabel("No files yet\nAdd .blend files or drop them here")
            empty.setObjectName("emptyHint")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setMinimumHeight(140)
            self._layout.addWidget(empty)
        else:
            for item in self._items:
                row = FileRow(item)
                row.changed.connect(self._on_row_changed)
                row.remove_requested.connect(self.remove_item)
                row.reorder_requested.connect(self.reorder)
                row.files_dropped.connect(self.files_dropped.emit)
                self.rows.append(row)
                self._layout.addWidget(row)

        self._layout.addStretch(1)
        self._container.setEnabled(not self._locked)

    def _on_row_changed(self, _item_id: str) -> None:
        self.changed.emit()

    # ---- drops outside a row ------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if has_blend_urls(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = blend_paths_from_mime(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            event.ignore()
