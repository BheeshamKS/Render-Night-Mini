"""Queue UIList, file rows, Blender-style controls and section panels."""

from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QMimeData, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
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
)

from ..models import FRAME_MODES, FrameRange, RenderItem, parse_frame, range_error
from . import theme
from .theme import Sizes as S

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
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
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
        available = max(10, self.contentsRect().width() - 2)
        super().setText(self.fontMetrics().elidedText(self._full_text, self._mode, available))
        self.setToolTip(self._full_text)


class ComboBox(QComboBox):
    """Combo box that leaves the mouse wheel to the queue while unfocused."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMaxVisibleItems(12)

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class FrameField(QLineEdit):
    """Blender-style number field: drag horizontally to change, click to type."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("frameEdit")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._press_global_x: float | None = None
        self._start_value = 0
        self._dragging = False
        self._consumed_press = False
        self._watched_children: set[int] = set()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.hasFocus():
            self._press_global_x = event.globalPosition().x()
            value = parse_frame(self.text())
            self._start_value = value if value is not None else 0
            self._dragging = False
            self._consumed_press = True
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.selectAll()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._consumed_press and self._press_global_x is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().x() - self._press_global_x
            if not self._dragging and abs(delta) >= S.FIELD_DRAG_THRESHOLD:
                self._dragging = True
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            if self._dragging:
                steps = int(round(delta / S.FIELD_PIXELS_PER_STEP))
                new_text = str(self._start_value + steps)
                if new_text != self.text():
                    self.setText(new_text)
                event.accept()
                return
        if self._consumed_press:
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._consumed_press and event.button() == Qt.MouseButton.LeftButton:
            was_drag = self._dragging
            self._consumed_press = False
            self._dragging = False
            self._press_global_x = None
            self.unsetCursor()
            if not was_drag:
                self.selectAll()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class JoinedGroup(QFrame):
    """Related controls in one rounded field with 1 px separators."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("joinedGroup")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._entries: list[tuple[QWidget, QFrame | None]] = []

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        separator = None
        if self._entries:
            separator = QFrame()
            separator.setObjectName("groupSeparator")
            separator.setFixedWidth(1)
            separator.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
            self._layout.addWidget(separator)
        self._layout.addWidget(widget, stretch)
        self._entries.append((widget, separator))
        self.refresh_edges()

    def refresh_edges(self) -> None:
        visible = [widget for widget, _separator in self._entries if not widget.isHidden()]
        for widget, separator in self._entries:
            if widget not in visible:
                _set_prop(widget, "edge", "hidden")
                if separator is not None:
                    separator.hide()
                continue
            index = visible.index(widget)
            if separator is not None:
                separator.setVisible(index > 0)
            if len(visible) == 1:
                edge = "only"
            elif index == 0:
                edge = "first"
            elif index == len(visible) - 1:
                edge = "last"
            else:
                edge = "middle"
            _set_prop(widget, "edge", edge)


def property_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("propertyLabel")
    label.setFixedWidth(S.LABEL_COL_WIDTH)
    label.setFixedHeight(S.CONTROL_HEIGHT)
    label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return label


class SectionPanel(QFrame):
    """Blender Properties-style panel with a disclosure triangle header."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        *,
        header_object_name: str = "sectionHeader",
        expandable: bool = False,
        body_margins: tuple[int, int, int, int] = S.SECTION_MARGINS,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("panel")
        self._expandable = expandable
        self._expanded = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header_button = QPushButton(title)
        self.header_button.setObjectName(header_object_name)
        self.header_button.setCheckable(True)
        self.header_button.setChecked(True)
        self.header_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.header_button.setFixedHeight(S.SECTION_HEADER_HEIGHT)
        self.header_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header_button.setIconSize(QSize(S.DISCLOSURE_ICON_SIZE, S.DISCLOSURE_ICON_SIZE))
        self.header_button.setCursor(Qt.CursorShape.ArrowCursor)

        self.body = QWidget()
        self.body.setObjectName("sectionBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(*body_margins)
        self.body_layout.setSpacing(S.SECTION_GAP)

        layout.addWidget(self.header_button)
        layout.addWidget(self.body, 1)
        self.header_button.toggled.connect(self._on_toggled)
        self._apply_expanded(True)

    def _on_toggled(self, checked: bool) -> None:
        self._apply_expanded(bool(checked))
        self.toggled.emit(bool(checked))

    def set_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        self.header_button.blockSignals(True)
        self.header_button.setChecked(expanded)
        self.header_button.blockSignals(False)
        self._apply_expanded(expanded)

    def is_expanded(self) -> bool:
        return self._expanded

    def _apply_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        icon_name = "chevron-down" if expanded else "chevron-right"
        self.header_button.setIcon(theme.icon(icon_name, size=S.DISCLOSURE_ICON_SIZE))
        self.body.setVisible(expanded)
        if self._expandable:
            if expanded:
                self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                self.setMaximumHeight(16777215)
            else:
                self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                self.setMaximumHeight(S.SECTION_HEADER_HEIGHT)
            self.updateGeometry()


class DragHandle(QLabel):
    """Grip used to start a queue-row drag."""

    def __init__(self, row: "FileRow", parent=None):
        super().__init__(parent)
        self._row = row
        self._press_pos: QPoint | None = None
        self.setObjectName("dragHandle")
        self.setToolTip("Drag to reorder")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setFixedSize(S.GRIP_WIDTH, S.CONTROL_HEIGHT)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._apply_icon(theme.TEXT_MUTED)

    def _apply_icon(self, color: str) -> None:
        self.setPixmap(theme.icon_pixmap("grip", color, S.ICON_SIZE))

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._apply_icon(theme.TEXT_BRIGHT)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._apply_icon(theme.TEXT_MUTED)
        super().leaveEvent(event)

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


class RangeEditor(JoinedGroup):
    """One joined start/end number-field group for a frame range."""

    changed = Signal()
    remove_requested = Signal()

    def __init__(self, frame_range: FrameRange, removable: bool = False, parent=None):
        super().__init__(parent)
        self.frame_range = frame_range
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self.start_edit = FrameField(str(frame_range.start))
        self.start_edit.setFixedWidth(S.FRAME_FIELD_WIDTH)
        self.start_edit.setAccessibleName("Range start frame")
        self.start_edit.setToolTip("Start frame. Drag to change, click to type.")
        self.start_edit.setFixedHeight(S.CONTROL_HEIGHT)
        self.add_widget(self.start_edit)

        self.end_edit = FrameField(str(frame_range.end))
        self.end_edit.setFixedWidth(S.FRAME_FIELD_WIDTH)
        self.end_edit.setAccessibleName("Range end frame")
        self.end_edit.setToolTip("End frame. Drag to change, click to type.")
        self.end_edit.setFixedHeight(S.CONTROL_HEIGHT)
        self.add_widget(self.end_edit)

        self.remove_button: QToolButton | None = None
        if removable:
            self.remove_button = QToolButton()
            self.remove_button.setObjectName("rangeRemoveButton")
            self.remove_button.setIcon(theme.icon("x", size=S.ICON_SIZE))
            self.remove_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
            self.remove_button.setText("")
            self.remove_button.setToolTip("Remove this range")
            self.remove_button.setAccessibleName("Remove range")
            self.remove_button.setFixedSize(S.CONTROL_HEIGHT, S.CONTROL_HEIGHT)
            self.remove_button.clicked.connect(self.remove_requested.emit)
            self.add_widget(self.remove_button)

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
    """One tight UIList row: checkbox, name and its compact property rows."""

    changed = Signal(str)
    remove_requested = Signal(str)
    reorder_requested = Signal(str, str, bool)  # source id, target id, insert after
    files_dropped = Signal(list)
    selected_requested = Signal(str)

    def __init__(self, item: RenderItem, parent=None):
        super().__init__(parent)
        self.item = item
        self.mode_area_layout: QVBoxLayout | None = None
        self.range_editors: list[RangeEditor] = []
        self.single_edit: FrameField | None = None
        self.add_range_button: QToolButton | None = None
        self._drop_active = False
        self._watched: set[int] = set()

        self.setObjectName("fileRow")
        self.setProperty("state", "")
        self.setProperty("dragOver", False)
        self.setProperty("selected", False)
        self.setAcceptDrops(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, S.ROW_BOTTOM_MARGIN)
        outer.setSpacing(S.ROW_SPACING)

        # Line 1: drag grip, checkbox, name, state icon, remove.
        top = QWidget()
        top.setObjectName("fileRowTop")
        top.setFixedHeight(S.ROW_TOP_HEIGHT)
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(S.ROW_MARGINS, 0, S.ROW_MARGINS, 0)
        top_layout.setSpacing(S.PROPERTY_GAP)
        top_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.drag_handle = DragHandle(self)
        self.checkbox = QCheckBox()
        self.checkbox.setChecked(bool(item.checked))
        self.checkbox.setToolTip("Render this file")
        self.checkbox.setAccessibleName(f"Render {item.display_name}")
        self.checkbox.setFixedSize(S.CHECKBOX_HIT_WIDTH, S.CONTROL_HEIGHT)
        self.name_label = ElidedLabel(item.display_name, Qt.TextElideMode.ElideMiddle)
        self.name_label.setObjectName("filenameLabel")
        self.name_label.setFixedHeight(S.CONTROL_HEIGHT)
        self.name_label.setToolTip(item.path)
        self.state_icon = QLabel()
        self.state_icon.setObjectName("stateIcon")
        self.state_icon.setFixedSize(S.ICON_SIZE, S.CONTROL_HEIGHT)
        self.state_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.remove_button = QToolButton()
        self.remove_button.setObjectName("removeButton")
        self.remove_button.setIcon(theme.icon("x", size=S.ICON_SIZE))
        self.remove_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.remove_button.setToolTip("Remove from queue")
        self.remove_button.setAccessibleName("Remove from queue")
        self.remove_button.setFixedSize(S.CONTROL_HEIGHT, S.CONTROL_HEIGHT)

        top_layout.addWidget(self.drag_handle)
        top_layout.addWidget(self.checkbox)
        top_layout.addWidget(self.state_icon)
        top_layout.addWidget(self.name_label, 1)
        top_layout.addWidget(self.remove_button)
        outer.addWidget(top)

        # Property rows: right-aligned label column + control column.
        props = QWidget()
        props.setObjectName("fileRowProps")
        props_layout = QVBoxLayout(props)
        props_layout.setContentsMargins(S.ROW_MARGINS, 0, S.ROW_MARGINS, 0)
        props_layout.setSpacing(S.PROPERTY_GAP)
        outer.addWidget(props)

        frame_row = QHBoxLayout()
        frame_row.setContentsMargins(0, 0, 0, 0)
        frame_row.setSpacing(S.PROPERTY_GAP)
        frame_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.mode_group = JoinedGroup()
        self.mode_group.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.mode_combo = ComboBox()
        self.mode_combo.setObjectName("modeCombo")
        self.mode_combo.setFixedWidth(S.MODE_COMBO_WIDTH)
        self.mode_combo.setFixedHeight(S.CONTROL_HEIGHT)
        for mode_id, label in FRAME_MODES:
            self.mode_combo.addItem(label, mode_id)
        index = self.mode_combo.findData(item.mode)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self.mode_combo.setAccessibleName(f"Frame mode for {item.display_name}")
        self.mode_group.add_widget(self.mode_combo)
        self.mode_hint = QLabel("")
        self.mode_hint.setObjectName("mutedLabel")
        self.mode_hint.setFixedHeight(S.CONTROL_HEIGHT)
        self.mode_hint.setVisible(False)
        frame_row.addWidget(property_label("Frame"))
        frame_row.addWidget(self.mode_group)
        frame_row.addWidget(self.mode_hint)
        frame_row.addStretch(1)
        props_layout.addLayout(frame_row)

        self.mode_area = QWidget()
        self.mode_area.setObjectName("modeArea")
        self.mode_area_layout = QVBoxLayout(self.mode_area)
        self.mode_area_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_area_layout.setSpacing(S.PROPERTY_GAP)
        props_layout.addWidget(self.mode_area)

        self.error_row = QWidget()
        self.error_row.setObjectName("errorRow")
        error_layout = QHBoxLayout(self.error_row)
        error_layout.setContentsMargins(0, 0, 0, 0)
        error_layout.setSpacing(0)
        error_layout.addSpacing(S.LABEL_COL_WIDTH + S.PROPERTY_GAP)
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorHint")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        error_layout.addWidget(self.error_label, 1)
        self.error_row.setVisible(False)
        props_layout.addWidget(self.error_row)

        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(S.PROPERTY_GAP)
        folder_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.folder_group = JoinedGroup()
        self.folder_button = QToolButton()
        self.folder_button.setObjectName("folderButton")
        self.folder_button.setText("Folder")
        self.folder_button.setIcon(theme.icon("folder", size=S.ICON_SIZE))
        self.folder_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.folder_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.folder_button.setToolTip("Choose an output folder for this file only")
        self.folder_button.setAccessibleName("Choose output folder")
        self.folder_button.setFixedHeight(S.CONTROL_HEIGHT)
        self.folder_label = ElidedLabel("From .blend", Qt.TextElideMode.ElideMiddle)
        self.folder_label.setObjectName("folderLabel")
        self.folder_label.setContentsMargins(S.FOLDER_LABEL_PAD_LEFT, 0, S.FOLDER_LABEL_PAD_RIGHT, 0)
        self.folder_label.setFixedHeight(S.CONTROL_HEIGHT)
        self.folder_reset_button = QToolButton()
        self.folder_reset_button.setObjectName("folderResetButton")
        self.folder_reset_button.setIcon(theme.icon("undo", size=S.ICON_SIZE))
        self.folder_reset_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.folder_reset_button.setToolTip("Use the .blend file's output folder")
        self.folder_reset_button.setAccessibleName("Reset output folder")
        self.folder_reset_button.setFixedSize(S.CONTROL_HEIGHT, S.CONTROL_HEIGHT)
        self.folder_group.add_widget(self.folder_button)
        self.folder_group.add_widget(self.folder_label, 1)
        self.folder_group.add_widget(self.folder_reset_button)
        folder_row.addWidget(property_label("Folder"))
        folder_row.addWidget(self.folder_group, 1)
        props_layout.addLayout(folder_row)

        self.checkbox.toggled.connect(self._on_checked)
        self.remove_button.clicked.connect(lambda: self.remove_requested.emit(self.item.id))
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.folder_button.clicked.connect(self.choose_output_folder)
        self.folder_reset_button.clicked.connect(lambda: self.set_output_dir(None))

        self._refresh_folder_widgets()
        self._build_mode_area()
        self._update_validation()
        self._watch_descendants()
        self._apply_state_icon("")

    # ---- selection -----------------------------------------------------
    def _watch_descendants(self) -> None:
        for widget in [self, *self.findChildren(QWidget)]:
            key = id(widget)
            if key not in self._watched:
                widget.installEventFilter(self)
                self._watched.add(key)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.FocusIn) and isinstance(obj, QWidget):
            self.selected_requested.emit(self.item.id)
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.selected_requested.emit(self.item.id)
        super().mousePressEvent(event)

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        _set_prop(self, "selected", selected)
        _set_prop(self.name_label, "selected", selected)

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
        self.add_range_button = None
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

        if mode == "default":
            self.mode_hint.setText("File's own range and step")
            self.mode_hint.setVisible(True)
        elif mode == "single":
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(S.PROPERTY_GAP)
            row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            self.single_edit = FrameField(str(self.item.single_frame))
            self.single_edit.setFixedWidth(S.FRAME_FIELD_WIDTH)
            self.single_edit.setFixedHeight(S.CONTROL_HEIGHT)
            self.single_edit.setAccessibleName("Single frame")
            self.single_edit.setToolTip("Frame to render. Drag to change, click to type.")
            self.single_edit.textChanged.connect(self._on_single_changed)
            group = JoinedGroup()
            group.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            group.add_widget(self.single_edit)
            row.addWidget(property_label("At frame"))
            row.addWidget(group)
            row.addStretch(1)
            self.mode_area_layout.addLayout(row)
        elif mode == "range":
            self.item.ensure_ranges()
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(S.PROPERTY_GAP)
            row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            editor = RangeEditor(self.item.ranges[0], removable=False)
            editor.changed.connect(self._on_range_changed)
            self.range_editors.append(editor)
            row.addWidget(property_label("Range"))
            row.addWidget(editor)
            row.addStretch(1)
            self.mode_area_layout.addLayout(row)
        elif mode == "ranges":
            if not self.item.ranges:
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(S.PROPERTY_GAP)
                empty = QLabel("No ranges yet. Use Add Range.")
                empty.setObjectName("mutedLabel")
                empty.setFixedHeight(S.CONTROL_HEIGHT)
                row.addWidget(property_label(""))
                row.addWidget(empty, 1)
                self.mode_area_layout.addLayout(row)
            multiple = len(self.item.ranges) > 1
            for index, frame_range in enumerate(list(self.item.ranges)):
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(S.PROPERTY_GAP)
                row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
                editor = RangeEditor(frame_range, removable=True)
                editor.changed.connect(self._on_range_changed)
                editor.remove_requested.connect(lambda i=index: self._remove_range(i))
                self.range_editors.append(editor)
                row.addWidget(property_label(f"Range {index + 1}" if multiple else "Range"))
                row.addWidget(editor)
                row.addStretch(1)
                self.mode_area_layout.addLayout(row)
            add_row = QHBoxLayout()
            add_row.setContentsMargins(0, 0, 0, 0)
            add_row.setSpacing(S.PROPERTY_GAP)
            add_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            self.add_range_button = QToolButton()
            self.add_range_button.setObjectName("addRangeButton")
            self.add_range_button.setText("Add Range")
            self.add_range_button.setIcon(theme.icon("plus", size=S.ICON_SIZE))
            self.add_range_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
            self.add_range_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.add_range_button.setToolTip("Add another frame range")
            self.add_range_button.setAccessibleName("Add range")
            self.add_range_button.setFixedHeight(S.CONTROL_HEIGHT)
            self.add_range_button.clicked.connect(self._add_range)
            add_row.addWidget(property_label(""))
            add_row.addWidget(self.add_range_button)
            add_row.addStretch(1)
            self.mode_area_layout.addLayout(add_row)
        self.mode_area.setVisible(mode != "default")
        self._update_validation()
        self._watch_descendants()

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
        self.error_row.setVisible(bool(error))

        if self.single_edit is not None:
            _set_prop(self.single_edit, "invalid", bool(error))
        for editor in self.range_editors:
            ranges = self.item.ranges
            invalid = False
            if self.item.mode == "range":
                invalid = bool(error)
            elif self.item.mode == "ranges":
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
        self.folder_group.refresh_edges()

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
    def _apply_state_icon(self, state: str, message: str | None = None) -> None:
        badges = {
            "running": ("play", theme.ACTIVE, "Rendering"),
            "done": ("check", theme.SUCCESS, "Done"),
            "failed": ("alert", theme.DANGER, "Failed"),
        }
        badge = badges.get(state)
        if badge is None:
            self.state_icon.clear()
            self.state_icon.setToolTip("")
            self.state_icon.setAccessibleName("")
            return
        icon_name, color, label = badge
        self.state_icon.setPixmap(theme.icon_pixmap(icon_name, color, S.ICON_SIZE))
        tip = message or label
        self.state_icon.setToolTip(tip)
        self.state_icon.setAccessibleName(tip)

    def set_state(self, state: str, message: str | None = None) -> None:
        """Mark a row running, done or failed (empty string clears it)."""

        _set_prop(self, "state", state)
        self._apply_state_icon(state, message)
        if message:
            self.setToolTip(message)
        elif state == "":
            self.setToolTip("")

    def _set_drop_active(self, active: bool) -> None:
        if self._drop_active != active:
            self._drop_active = active
            _set_prop(self, "dragOver", active)

    def set_active_drag_source(self, active: bool) -> None:
        _set_prop(self, "dragSource", bool(active))

    # ---- drag and drop -------------------------------------------------
    def start_drag(self) -> None:
        mime = QMimeData()
        mime.setData(ROW_ID_MIME, self.item.id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        pixmap = self.grab()
        if pixmap.width() > S.DRAG_PREVIEW_MAX_WIDTH:
            pixmap = pixmap.scaledToWidth(S.DRAG_PREVIEW_MAX_WIDTH, Qt.TransformationMode.SmoothTransformation)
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

    def tab_widgets(self) -> list[QWidget]:
        """Focusable controls in visual reading order for this row."""

        widgets: list[QWidget] = [self.checkbox, self.remove_button, self.mode_combo]
        if self.single_edit is not None:
            widgets.append(self.single_edit)
        for editor in self.range_editors:
            widgets.extend([editor.start_edit, editor.end_edit])
            if editor.remove_button is not None:
                widgets.append(editor.remove_button)
        if self.add_range_button is not None:
            widgets.append(self.add_range_button)
        widgets.extend([self.folder_button, self.folder_reset_button])
        return widgets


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
    """Scrollable, reorderable Blender-style UIList of queue rows."""

    changed = Signal()
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[RenderItem] = []
        self.rows: list[FileRow] = []
        self._locked = False
        self._selected_id: str | None = None

        self.setObjectName("fileList")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setMinimumHeight(S.FILE_LIST_MIN_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAcceptDrops(True)

        self._container = _ListContainer()
        self._layout = QVBoxLayout(self._container)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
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

    # ---- selection -----------------------------------------------------
    def select_item(self, item_id: str) -> None:
        if self._selected_id == item_id:
            return
        self._selected_id = item_id
        for row in self.rows:
            row.set_selected(row.item.id == item_id)

    def selected_item_id(self) -> str | None:
        return self._selected_id

    # ---- mutations -----------------------------------------------------
    def set_items(self, items: list[RenderItem]) -> None:
        self._items = list(items)
        ids = {item.id for item in self._items}
        if self._selected_id not in ids:
            self._selected_id = self._items[0].id if self._items else None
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
            self._selected_id = added[0].id
            self._rebuild()
            self.changed.emit()
        return added

    def remove_item(self, item_id: str) -> bool:
        before = len(self._items)
        self._items = [item for item in self._items if item.id != item_id]
        if len(self._items) == before:
            return False
        if self._selected_id == item_id:
            self._selected_id = self._items[0].id if self._items else None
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

        ids = {item.id for item in self._items}
        if self._selected_id not in ids:
            self._selected_id = self._items[0].id if self._items else None

        if not self._items:
            empty = QLabel("No files in the queue\nAdd .blend files or drop them here")
            empty.setObjectName("emptyHint")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setMinimumHeight(S.EMPTY_MIN_HEIGHT)
            empty.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self._layout.addWidget(empty, 1)
        else:
            for item in self._items:
                row = FileRow(item)
                row.changed.connect(self._on_row_changed)
                row.remove_requested.connect(self.remove_item)
                row.reorder_requested.connect(self.reorder)
                row.files_dropped.connect(self.files_dropped.emit)
                row.selected_requested.connect(self.select_item)
                row.set_selected(item.id == self._selected_id)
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
