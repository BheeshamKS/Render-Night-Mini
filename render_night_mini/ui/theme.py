"""Blender 5.3.1 dark theme: the one source for UI colours and sizes.

Colours were read from ``bpy.context.preferences.themes[0]`` in Blender 5.3.1
and from a Properties editor screenshot.  Blue marks active controls, orange
marks selection, and every other surface stays in Blender's neutral greys.

Icons are drawn by ``ui.icons`` and coloured here.  Stylesheet-only images
(combo arrow, checkbox tick) are cached as small SVG files under the system
temp folder so Qt's ``url(...)`` rules work without a write to the app bundle.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from . import icons

# ------------------------------------------------------------------ colours
# Blender user_interface.wcol_*/panel/outliner values from Blender 5.3.1.
EDITOR_BG = "#303030"          # Properties editor region background
PANEL_BG = "#3d3d3d"           # wcol_regular.outline / panel body
HEADER_BG = "#282828"          # editor header and outliner background
HEADER_HOVER = "#474747"       # derived: panel header hover
CONTROL = "#545454"            # wcol_regular.inner (number fields, buttons)
CONTROL_HOVER = "#5f5f5f"      # derived: lighter control
MENU_BG = "#282828"            # wcol_menu.inner / wcol_toolbar_item.inner
LIST_BG = "#282828"            # outliner.space.back / sidebars back
LIST_ROW_HOVER = "#323232"     # derived: list hover
LIST_SELECTED_BG = "#3d3d3d"   # panel grey used for the selected row
LIST_SEPARATOR = "#1d1d1d"     # wcol_regular.item; 1 px row/scroll separation
DRAG_TARGET_BG = "#2f3b4d"     # derived: blue-tinted drop target
TEXT = "#e6e6e6"               # wcol_regular.text
TEXT_BRIGHT = "#ffffff"        # text_sel
TEXT_MUTED = "#b7b7b7"         # secondary label grey (Properties screenshot)
TEXT_DISABLED = "#a8a8a8"      # derived: readable disabled text on #3d3d3d
ACTIVE = "#4772b3"             # wcol_regular.inner_sel / panel_active
ACTIVE_HOVER = "#5a84c3"       # derived
ACTIVE_PRESSED = "#39619a"     # derived
ACTIVE_DISABLED = "#3f5b82"    # derived: disabled checked box
FOCUS = "#71a8ff"              # user_interface.widget_text_cursor
FOCUS_ON_ACTIVE = "#dfe9ff"    # derived: focus border on blue buttons
SELECTION = "#ffaf29"          # outliner.active_object / channels.text_selected
DANGER = "#ff6b5e"             # error text (kept for the log HTML contract)
DANGER_HOVER_BG = "#8a3b34"    # derived: remove/destructive hover
DANGER_FIELD_BG = "#5a3330"    # derived: invalid number field
DANGER_FIELD_FOCUS_BG = "#7a3d38"
SUCCESS = "#7cc47c"            # lightened Blender state.success (#188625)
WARNING = "#e6c07b"            # lightened Blender state.warning (#ac8737)
LOG_BG = "#1d1d1d"             # wcol_regular.item (text/log background)
LOG_TIMESTAMP = "#8a8a8a"      # derived: readable on #1d1d1d
COMMAND = "#8fb3e8"            # derived from active blue, readable on #1d1d1d
SCROLL_HANDLE = "#545454"
SCROLL_HANDLE_HOVER = "#6a6a6a"
TOOLTIP_BG = "#1d1d1d"
TOOLTIP_BORDER = "#545454"
OVERLAY_BG = "#1d1d1d"
SEPARATOR = PANEL_BG            # 1 px separator inside joined control groups

LOG_COLORS = {
    "info": TEXT,
    "muted": TEXT_MUTED,
    "command": COMMAND,
    "success": SUCCESS,
    "warning": WARNING,
    "error": DANGER,
}

# -------------------------------------------------------------------- sizes
FONT_FAMILY = "Inter"
FONT_PIXEL_SIZE = 11
FONT_PIXEL_SIZE_SMALL = 10
FONT_PIXEL_SIZE_COUNTDOWN = 22
FONT_PIXEL_SIZE_LARGE_BUTTON = 14
FONT_WEIGHT_REGULAR = 400
FONT_WEIGHT_MEDIUM = 500
FONT_WEIGHT_SEMIBOLD = 600

RADIUS = 4
CHECKBOX_RADIUS = 3
WINDOW_WIDTH = 420
WINDOW_DEFAULT_HEIGHT = 840
WINDOW_MIN_HEIGHT = 520
HEADER_HEIGHT = 28
BODY_MARGIN = 8
SECTION_GAP = 4
SECTION_HEADER_HEIGHT = 22
SECTION_MARGINS = (8, 4, 8, 8)
LOG_SECTION_MARGINS = (8, 0, 8, 8)
CONTROL_HEIGHT = 22
LABEL_COL_WIDTH = 60
PROPERTY_GAP = 4
ROW_MARGINS = 4
ROW_TOP_HEIGHT = 24
ROW_SPACING = 4
ROW_BOTTOM_MARGIN = 4
GRIP_WIDTH = 16
CHECKBOX_SIZE = 14
CHECKBOX_HIT_WIDTH = 22
CHECKBOX_TEXT_GAP = 4
ICON_SIZE = 14
DISCLOSURE_ICON_SIZE = 12
MODE_COMBO_WIDTH = 132
FRAME_FIELD_WIDTH = 64
FILE_LIST_MIN_HEIGHT = 96
BROWSE_BUTTON_WIDTH = 76
PAUSE_BUTTON_WIDTH = 68
STOP_BUTTON_WIDTH = 60
PROGRESS_HEIGHT = 6
PROGRESS_MAX = 1000
LOG_HEIGHT = 112
SHUTDOWN_BUTTON_HEIGHT = 52
OVERLAY_MARGIN = 24
OVERLAY_SPACING = 12
SHUTDOWN_ICON_SIZE = 28
SCROLLBAR_WIDTH = 8
DRAG_PREVIEW_MAX_WIDTH = 360
EMPTY_MIN_HEIGHT = 96
FOLDER_LABEL_PAD_LEFT = 6
FOLDER_LABEL_PAD_RIGHT = 4
FIELD_DRAG_THRESHOLD = 4
FIELD_PIXELS_PER_STEP = 2

# Size namespace used by layout code; every value above stays the single source.
Sizes = SimpleNamespace(**{name: value for name, value in list(globals().items()) if name.isupper()})


def _asset_file(name: str, color: str, size: int) -> str:
    """Write a small themed SVG to the temp cache and return its path."""

    cache = Path(tempfile.gettempdir()) / f"render-night-mini-ui-{getattr(os, 'getuid', lambda: 'user')()}"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"{name}_{color.lstrip('#')}_{size}.svg"
    markup = icons.svg_markup(name, color, size)
    try:
        if not path.exists() or path.read_text(encoding="utf-8") != markup:
            path.write_text(markup, encoding="utf-8")
    except OSError:
        pass
    return path.as_posix()


def icon_pixmap(name: str, color: str, size: int | None = None) -> QPixmap:
    """Render one line icon as a crisp pixmap for the current scale."""

    icon_size = int(size or ICON_SIZE)
    screen = QGuiApplication.primaryScreen()
    dpr = max(2.0, float(screen.devicePixelRatio()) if screen is not None else 1.0)
    renderer = QSvgRenderer(QByteArray(icons.svg_markup(name, color, 16).encode("utf-8")))
    pixmap = QPixmap(int(round(icon_size * dpr)), int(round(icon_size * dpr)))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, icon_size * dpr, icon_size * dpr))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def icon(
    name: str,
    color: str = TEXT,
    disabled_color: str = TEXT_DISABLED,
    active_color: str = TEXT_BRIGHT,
    size: int | None = None,
) -> QIcon:
    """Return a QIcon with normal, active and disabled line renderings."""

    icon_size = int(size or ICON_SIZE)
    result = QIcon()
    result.addPixmap(icon_pixmap(name, color, icon_size), QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(icon_pixmap(name, active_color, icon_size), QIcon.Mode.Active, QIcon.State.Off)
    result.addPixmap(icon_pixmap(name, active_color, icon_size), QIcon.Mode.Normal, QIcon.State.On)
    result.addPixmap(icon_pixmap(name, disabled_color, icon_size), QIcon.Mode.Disabled, QIcon.State.Off)
    result.addPixmap(icon_pixmap(name, disabled_color, icon_size), QIcon.Mode.Disabled, QIcon.State.On)
    return result


def stylesheet() -> str:
    """Build the one stylesheet for the whole application."""

    combo_arrow = _asset_file("chevron-down", TEXT, 12)
    combo_arrow_disabled = _asset_file("chevron-down", TEXT_DISABLED, 12)
    check_on = _asset_file("check", TEXT_BRIGHT, 12)
    check_off = _asset_file("check", TEXT_DISABLED, 12)

    return f"""
* {{
    font-family: "{FONT_FAMILY}";
    font-size: {FONT_PIXEL_SIZE}px;
    color: {TEXT};
}}
QMainWindow, QWidget#root, QWidget#body, QDialog {{
    background: {EDITOR_BG};
}}
QFrame#headerBar {{
    background: {HEADER_BG};
    border: none;
    border-bottom: 1px solid {LIST_SEPARATOR};
}}
QLabel#headerTitle {{
    color: {TEXT};
    font-size: {FONT_PIXEL_SIZE}px;
    font-weight: {FONT_WEIGHT_MEDIUM};
}}
QLabel#headerMeta {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE_SMALL}px;
}}
QLabel#propertyLabel {{
    color: {TEXT};
    font-size: {FONT_PIXEL_SIZE}px;
}}
QLabel#mutedLabel {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE_SMALL}px;
}}
QLabel#filenameLabel {{
    color: {TEXT};
    font-size: {FONT_PIXEL_SIZE}px;
}}
QLabel#filenameLabel[selected="true"] {{
    color: {SELECTION};
}}
QLabel#folderLabel {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE}px;
}}
QLabel#folderLabel[overridden="true"] {{
    color: {TEXT};
}}
QLabel#errorHint {{
    color: {DANGER};
    font-size: {FONT_PIXEL_SIZE_SMALL}px;
}}
QLabel#emptyHint {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE}px;
}}
QLabel#currentFrameLabel {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE_SMALL}px;
}}
QLabel#stateIcon {{
    background: transparent;
}}
QFrame#panel {{
    background: {PANEL_BG};
    border: none;
    border-radius: {RADIUS}px;
}}
QWidget#sectionBody {{
    background: transparent;
}}
QPushButton#sectionHeader, QPushButton#logToggle {{
    background: transparent;
    color: {TEXT};
    border: 1px solid transparent;
    border-radius: {RADIUS}px;
    text-align: left;
    padding: 0 4px;
    min-height: {SECTION_HEADER_HEIGHT - 2}px;
    max-height: {SECTION_HEADER_HEIGHT - 2}px;
    font-weight: {FONT_WEIGHT_MEDIUM};
}}
QPushButton#sectionHeader:hover, QPushButton#logToggle:hover {{
    background: {HEADER_HOVER};
}}
QPushButton#sectionHeader:pressed, QPushButton#logToggle:pressed {{
    background: {HEADER_HOVER};
}}
QPushButton#sectionHeader:focus, QPushButton#logToggle:focus {{
    border-color: {FOCUS};
}}
QComboBox, QLineEdit {{
    background: {CONTROL};
    color: {TEXT};
    border: 1px solid transparent;
    border-radius: {RADIUS}px;
    padding: 0 4px;
    min-height: {CONTROL_HEIGHT - 2}px;
    max-height: {CONTROL_HEIGHT - 2}px;
    selection-background-color: {ACTIVE};
    selection-color: {TEXT_BRIGHT};
}}
QComboBox {{
    padding-right: 20px;
}}
QComboBox:hover, QLineEdit:hover {{
    background: {CONTROL_HOVER};
}}
QComboBox:focus, QLineEdit:focus {{
    background: {ACTIVE};
    color: {TEXT_BRIGHT};
    border-color: {FOCUS};
}}
QComboBox:disabled, QLineEdit:disabled {{
    background: {PANEL_BG};
    color: {TEXT_DISABLED};
}}
QComboBox::drop-down {{
    border: none;
    background: transparent;
    width: 20px;
    subcontrol-origin: padding;
    subcontrol-position: top right;
}}
QComboBox::down-arrow {{
    image: url({combo_arrow});
    width: 12px;
    height: 12px;
}}
QComboBox::down-arrow:disabled {{
    image: url({combo_arrow_disabled});
}}
QComboBox QAbstractItemView {{
    background: {MENU_BG};
    color: {TEXT};
    border: 1px solid {LIST_SEPARATOR};
    border-radius: {RADIUS}px;
    padding: 4px 0;
    outline: 0;
    selection-background-color: {ACTIVE};
    selection-color: {TEXT_BRIGHT};
}}
QComboBox QAbstractItemView::item {{
    min-height: {CONTROL_HEIGHT - 2}px;
    padding: 0 4px;
}}
QLineEdit#frameEdit {{
    padding: 0 4px;
}}
QLineEdit#frameEdit:focus {{
    background: {ACTIVE};
    color: {TEXT_BRIGHT};
    border-color: {FOCUS};
    selection-background-color: {FOCUS_ON_ACTIVE};
    selection-color: {LOG_BG};
}}
QLineEdit#frameEdit[invalid="true"] {{
    background: {DANGER_FIELD_BG};
    color: {TEXT_BRIGHT};
    border-color: {DANGER};
}}
QLineEdit#frameEdit[invalid="true"]:focus {{
    background: {DANGER_FIELD_FOCUS_BG};
    color: {TEXT_BRIGHT};
    border-color: {DANGER};
    selection-background-color: {FOCUS_ON_ACTIVE};
    selection-color: {LOG_BG};
}}
QPushButton, QToolButton {{
    background: {CONTROL};
    color: {TEXT};
    border: 1px solid transparent;
    border-radius: {RADIUS}px;
    padding: 0 8px;
    min-height: {CONTROL_HEIGHT - 2}px;
    max-height: {CONTROL_HEIGHT - 2}px;
}}
QPushButton:hover, QToolButton:hover {{
    background: {CONTROL_HOVER};
}}
QPushButton:pressed, QToolButton:pressed {{
    background: {ACTIVE_PRESSED};
    color: {TEXT_BRIGHT};
}}
QPushButton:focus, QToolButton:focus {{
    border-color: {FOCUS};
}}
QPushButton:disabled, QToolButton:disabled {{
    background: {PANEL_BG};
    color: {TEXT_DISABLED};
}}
QPushButton#addFilesButton {{
    padding: 0 8px;
    font-weight: {FONT_WEIGHT_MEDIUM};
}}
QToolButton#addRangeButton {{
    background: {CONTROL};
    padding: 0 8px;
}}
QToolButton#addRangeButton:hover {{
    background: {CONTROL_HOVER};
}}
QToolButton#removeButton, QToolButton#rangeRemoveButton, QToolButton#folderResetButton {{
    background: transparent;
    padding: 0;
    min-width: {CONTROL_HEIGHT - 2}px;
    max-width: {CONTROL_HEIGHT - 2}px;
}}
QToolButton#removeButton:hover, QToolButton#rangeRemoveButton:hover {{
    background: {DANGER_HOVER_BG};
}}
QToolButton#folderResetButton:hover {{
    background: {CONTROL_HOVER};
}}
QCheckBox {{
    spacing: {CHECKBOX_TEXT_GAP}px;
    color: {TEXT};
    background: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS}px;
    padding: 0 2px;
    min-height: {CONTROL_HEIGHT - 2}px;
    max-height: {CONTROL_HEIGHT - 2}px;
}}
QCheckBox:focus {{
    border-color: {FOCUS};
}}
QCheckBox:disabled {{
    color: {TEXT_DISABLED};
}}
QCheckBox::indicator {{
    width: {CHECKBOX_SIZE}px;
    height: {CHECKBOX_SIZE}px;
    border-radius: {CHECKBOX_RADIUS}px;
    background: {CONTROL};
    border: 1px solid transparent;
}}
QCheckBox::indicator:hover {{
    background: {CONTROL_HOVER};
}}
QCheckBox::indicator:checked {{
    background: {ACTIVE};
    image: url({check_on});
}}
QCheckBox::indicator:checked:hover {{
    background: {ACTIVE_HOVER};
}}
QCheckBox::indicator:disabled {{
    background: {PANEL_BG};
}}
QCheckBox::indicator:checked:disabled {{
    background: {ACTIVE_DISABLED};
    image: url({check_off});
}}
QFrame#joinedGroup {{
    background: {CONTROL};
    border: none;
    border-radius: {RADIUS}px;
}}
QFrame#joinedGroup:disabled {{
    background: {PANEL_BG};
}}
QFrame#groupSeparator {{
    background: {SEPARATOR};
    border: none;
    min-width: 1px;
    max-width: 1px;
}}
QFrame#joinedGroup QComboBox,
QFrame#joinedGroup QLineEdit,
QFrame#joinedGroup QPushButton,
QFrame#joinedGroup QToolButton {{
    background: transparent;
    border-radius: 0;
    min-height: {CONTROL_HEIGHT - 2}px;
    max-height: {CONTROL_HEIGHT - 2}px;
}}
QFrame#joinedGroup QComboBox {{
    padding: 0 20px 0 4px;
}}
QFrame#joinedGroup QLineEdit {{
    padding: 0 4px;
}}
QFrame#joinedGroup QLabel {{
    background: transparent;
    border: none;
    border-radius: 0;
}}
QFrame#joinedGroup QComboBox:hover,
QFrame#joinedGroup QLineEdit:hover,
QFrame#joinedGroup QPushButton:hover,
QFrame#joinedGroup QToolButton:hover {{
    background: {CONTROL_HOVER};
}}
QFrame#joinedGroup QComboBox:focus,
QFrame#joinedGroup QLineEdit:focus {{
    background: {ACTIVE};
    color: {TEXT_BRIGHT};
    border-color: {FOCUS};
}}
QFrame#joinedGroup QLineEdit#frameEdit:focus {{
    selection-background-color: {FOCUS_ON_ACTIVE};
    selection-color: {LOG_BG};
}}
QFrame#joinedGroup QLineEdit#frameEdit[invalid="true"] {{
    background: {DANGER_FIELD_BG};
    color: {TEXT_BRIGHT};
    border-color: {DANGER};
}}
QFrame#joinedGroup QLineEdit#frameEdit[invalid="true"]:focus {{
    background: {DANGER_FIELD_FOCUS_BG};
    color: {TEXT_BRIGHT};
    border-color: {DANGER};
}}
QFrame#joinedGroup QPushButton:focus,
QFrame#joinedGroup QToolButton:focus {{
    border-color: {FOCUS};
}}
QFrame#joinedGroup QPushButton:pressed,
QFrame#joinedGroup QToolButton:pressed {{
    background: {ACTIVE_PRESSED};
    color: {TEXT_BRIGHT};
}}
QFrame#joinedGroup QComboBox:disabled,
QFrame#joinedGroup QLineEdit:disabled,
QFrame#joinedGroup QPushButton:disabled,
QFrame#joinedGroup QToolButton:disabled {{
    background: {PANEL_BG};
    color: {TEXT_DISABLED};
}}
QFrame#joinedGroup QToolButton#rangeRemoveButton:hover {{
    background: {DANGER_HOVER_BG};
}}
QFrame#joinedGroup QToolButton#folderResetButton:hover {{
    background: {CONTROL_HOVER};
}}
QFrame#joinedGroup QComboBox[edge="only"], QFrame#joinedGroup QLineEdit[edge="only"],
QFrame#joinedGroup QPushButton[edge="only"], QFrame#joinedGroup QToolButton[edge="only"] {{
    border-radius: {RADIUS}px;
}}
QFrame#joinedGroup QComboBox[edge="first"], QFrame#joinedGroup QLineEdit[edge="first"],
QFrame#joinedGroup QPushButton[edge="first"], QFrame#joinedGroup QToolButton[edge="first"] {{
    border-top-left-radius: {RADIUS}px;
    border-bottom-left-radius: {RADIUS}px;
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
}}
QFrame#joinedGroup QComboBox[edge="last"], QFrame#joinedGroup QLineEdit[edge="last"],
QFrame#joinedGroup QPushButton[edge="last"], QFrame#joinedGroup QToolButton[edge="last"] {{
    border-top-left-radius: 0;
    border-bottom-left-radius: 0;
    border-top-right-radius: {RADIUS}px;
    border-bottom-right-radius: {RADIUS}px;
}}
QFrame#joinedGroup QComboBox[edge="middle"], QFrame#joinedGroup QLineEdit[edge="middle"],
QFrame#joinedGroup QPushButton[edge="middle"], QFrame#joinedGroup QToolButton[edge="middle"] {{
    border-radius: 0;
}}
QFrame#joinedGroup QPushButton#renderButton {{
    background: {ACTIVE};
    color: {TEXT_BRIGHT};
    font-weight: {FONT_WEIGHT_MEDIUM};
}}
QFrame#joinedGroup QPushButton#renderButton:hover {{
    background: {ACTIVE_HOVER};
}}
QFrame#joinedGroup QPushButton#renderButton:pressed {{
    background: {ACTIVE_PRESSED};
}}
QFrame#joinedGroup QPushButton#renderButton:disabled {{
    background: {PANEL_BG};
    color: {TEXT_DISABLED};
}}
QFrame#joinedGroup QPushButton#renderButton:focus {{
    border-color: {FOCUS_ON_ACTIVE};
}}
QProgressBar {{
    background: {LOG_BG};
    border: none;
    border-radius: 3px;
    min-height: {PROGRESS_HEIGHT}px;
    max-height: {PROGRESS_HEIGHT}px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {ACTIVE};
    border-radius: 3px;
}}
QScrollArea#fileList {{
    background: {LIST_BG};
    border: 1px solid {LIST_SEPARATOR};
    border-radius: {RADIUS}px;
}}
QScrollArea#fileList QWidget#qt_scrollarea_viewport,
QWidget#fileListContainer {{
    background: {LIST_BG};
}}
QScrollBar:vertical {{
    background: transparent;
    width: {SCROLLBAR_WIDTH}px;
    margin: 2px 2px 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {SCROLL_HANDLE};
    min-height: 24px;
    border-radius: 2px;
}}
QScrollBar::handle:vertical:hover {{
    background: {SCROLL_HANDLE_HOVER};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    height: 0;
}}
QFrame#fileRow {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {LIST_SEPARATOR};
    border-left: 2px solid transparent;
}}
QFrame#fileRow:hover {{
    background: {LIST_ROW_HOVER};
}}
QFrame#fileRow[selected="true"] {{
    background: {LIST_SELECTED_BG};
    border-left: 2px solid {SELECTION};
}}
QFrame#fileRow[dragOver="true"] {{
    background: {DRAG_TARGET_BG};
}}
QTextEdit#logOutput {{
    background: {LOG_BG};
    color: {TEXT};
    border: 1px solid {LIST_SEPARATOR};
    border-radius: {RADIUS}px;
    padding: 4px;
    font-size: {FONT_PIXEL_SIZE_SMALL}px;
    selection-background-color: {ACTIVE};
    selection-color: {TEXT_BRIGHT};
}}
QTextEdit#logOutput:focus {{
    border-color: {FOCUS};
}}
QToolTip {{
    background: {TOOLTIP_BG};
    color: {TEXT};
    border: 1px solid {TOOLTIP_BORDER};
    padding: 2px 4px;
}}
QWidget#shutdownOverlay {{
    background: {OVERLAY_BG};
    border: 1px solid {PANEL_BG};
}}
QLabel#shutdownTitle {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE}px;
    font-weight: {FONT_WEIGHT_MEDIUM};
}}
QLabel#shutdownCountdown {{
    color: {TEXT_BRIGHT};
    font-size: {FONT_PIXEL_SIZE_COUNTDOWN}px;
    font-weight: {FONT_WEIGHT_SEMIBOLD};
}}
QLabel#shutdownHint {{
    color: {TEXT_MUTED};
    font-size: {FONT_PIXEL_SIZE}px;
}}
QPushButton#shutdownCancelButton {{
    background: {ACTIVE};
    color: {TEXT_BRIGHT};
    border: 1px solid transparent;
    border-radius: {RADIUS}px;
    padding: 0 16px;
    min-height: {SHUTDOWN_BUTTON_HEIGHT - 2}px;
    max-height: {SHUTDOWN_BUTTON_HEIGHT - 2}px;
    font-size: {FONT_PIXEL_SIZE_LARGE_BUTTON}px;
    font-weight: {FONT_WEIGHT_SEMIBOLD};
}}
QPushButton#shutdownCancelButton:hover {{
    background: {ACTIVE_HOVER};
}}
QPushButton#shutdownCancelButton:pressed {{
    background: {ACTIVE_PRESSED};
}}
QPushButton#shutdownCancelButton:focus {{
    border-color: {FOCUS_ON_ACTIVE};
}}
"""
