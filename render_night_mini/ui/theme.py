"""Blender-like dark theme (one window, compact controls)."""

from __future__ import annotations

from pathlib import Path

from .. import package_dir

RESOURCE_DIR = package_dir() / "resources"

BG = "#1e1e1e"
PANEL = "#282828"
PANEL_ALT = "#2c2c2c"
BORDER = "#3c3c3c"
TEXT = "#e4e4e4"
MUTED = "#9b9b9b"
ORANGE = "#ff8a1f"
ORANGE_HOVER = "#ffa347"
BLUE = "#3d8bfd"
BLUE_SOFT = "#8fc0ff"
RED = "#ff6b5e"
GREEN = "#7bd88f"


def _asset(name: str) -> str:
    return (RESOURCE_DIR / name).as_posix()


_STYLESHEET = """
* {{
    font-family: "Inter", "Segoe UI", "Cantarell", "Noto Sans", sans-serif;
    font-size: 12px;
    color: {text};
}}
QMainWindow, QWidget#root {{
    background: {bg};
}}
QDialog {{
    background: {bg};
}}
QFrame#headerBar {{
    background: #171717;
    border-bottom: 1px solid #303030;
}}
QFrame#brandBar {{
    background: {orange};
    border-radius: 1px;
}}
QLabel#brandTitle {{
    color: #f1f1f1;
    font-size: 11px;
    font-weight: 800;
}}
QLabel#headerMeta {{
    color: {muted};
    font-size: 11px;
}}
QLabel#sectionLabel {{
    color: {muted};
    font-size: 10px;
    font-weight: 700;
}}
QLabel#mutedLabel {{
    color: {muted};
    font-size: 11px;
}}
QLabel#filenameLabel {{
    color: #f0f0f0;
    font-weight: 600;
}}
QLabel#folderLabel {{
    color: {muted};
    font-size: 11px;
}}
QLabel#folderLabel[overridden="true"] {{
    color: {blueSoft};
}}
QLabel#errorHint {{
    color: {red};
    font-size: 10px;
    padding-left: 2px;
}}
QLabel#emptyHint {{
    color: #7f7f7f;
    font-size: 12px;
    line-height: 150%;
}}
QLabel#currentFrameLabel {{
    color: #cfcfcf;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace;
    font-size: 11px;
}}
QFrame#panel {{
    background: {panel};
    border: 1px solid {border};
    border-radius: 6px;
}}
QFrame#fileRow {{
    background: {panelAlt};
    border: 1px solid #3a3a3a;
    border-radius: 5px;
}}
QFrame#fileRow:hover {{
    border-color: #4b4b4b;
}}
QFrame#fileRow[state="running"] {{
    border-color: {blue};
    background: #283140;
}}
QFrame#fileRow[state="done"] {{
    border-color: #446b4a;
    background: #26302a;
}}
QFrame#fileRow[state="failed"] {{
    border-color: #c64b40;
    background: #352423;
}}
QFrame#fileRow[dragOver="true"] {{
    border-color: {orange};
    background: #373026;
}}
QLabel#dragHandle {{
    color: #777777;
    font-size: 13px;
    padding-bottom: 3px;
}}
QLabel#dragHandle:hover {{
    color: {orange};
}}
QScrollArea#fileList {{
    background: transparent;
    border: none;
}}
QWidget#fileListContainer {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: #202020;
    width: 9px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background: #4a4a4a;
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: #666666;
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
QComboBox, QLineEdit {{
    background: #181818;
    border: 1px solid #454545;
    border-radius: 4px;
    padding: 2px 6px;
    min-height: 22px;
    selection-background-color: {blue};
    selection-color: #ffffff;
}}
QComboBox:hover, QLineEdit:hover {{
    border-color: #5a5a5a;
}}
QComboBox:focus, QLineEdit:focus {{
    border-color: {blue};
}}
QComboBox:disabled, QLineEdit:disabled {{
    color: #777777;
    background: #222222;
    border-color: #363636;
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
    subcontrol-origin: padding;
    subcontrol-position: top right;
}}
QComboBox::down-arrow {{
    image: url({chevron});
    width: 9px;
    height: 6px;
}}
QComboBox QAbstractItemView {{
    background: #242424;
    border: 1px solid #4a4a4a;
    selection-background-color: {blue};
    selection-color: #ffffff;
    outline: 0;
    padding: 2px;
}}
QLineEdit#frameEdit {{
    min-height: 20px;
    max-height: 20px;
    padding: 1px 5px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace;
    font-size: 11px;
}}
QLineEdit#frameEdit[invalid="true"] {{
    border-color: #c64b40;
    background: #2a1e1e;
}}
QPushButton, QToolButton {{
    background: #333333;
    border: 1px solid #474747;
    border-radius: 4px;
    padding: 4px 9px;
    min-height: 20px;
}}
QPushButton:hover, QToolButton:hover {{
    background: #3e3e3e;
    border-color: #5c5c5c;
}}
QPushButton:pressed, QToolButton:pressed {{
    background: #272727;
}}
QPushButton:disabled, QToolButton:disabled {{
    color: #696969;
    background: #292929;
    border-color: #373737;
}}
QPushButton#addFilesButton {{
    background: #2b2b2b;
    border: 1px dashed {orange};
    color: #ffb25e;
    font-weight: 600;
    min-height: 30px;
    padding: 5px 10px;
}}
QPushButton#addFilesButton:hover {{
    background: #35312b;
    border-color: {orangeHover};
}}
QPushButton#addFilesButton:disabled {{
    color: #77695b;
    border-color: #5e4b37;
    background: #292623;
}}
QPushButton#renderButton {{
    background: {orange};
    border: 1px solid {orange};
    color: #161616;
    font-weight: 800;
    min-height: 26px;
    padding: 5px 12px;
}}
QPushButton#renderButton:hover {{
    background: {orangeHover};
    border-color: {orangeHover};
}}
QPushButton#renderButton:pressed {{
    background: #d9700d;
}}
QPushButton#renderButton:disabled {{
    background: #5a4632;
    border-color: #5a4632;
    color: #a89683;
}}
QPushButton#pauseButton {{
    background: #263242;
    border: 1px solid #3d6eb5;
    color: {blueSoft};
    font-weight: 600;
    min-height: 26px;
}}
QPushButton#pauseButton:hover {{
    background: #2d3d53;
    border-color: {blue};
}}
QPushButton#pauseButton:disabled {{
    background: #282c31;
    border-color: #36404c;
    color: #69747f;
}}
QPushButton#stopButton {{
    background: #302b2b;
    border: 1px solid #514040;
    color: #e3b7b2;
    font-weight: 600;
    min-height: 26px;
}}
QPushButton#stopButton:hover {{
    background: #422e2e;
    border-color: #a14a43;
    color: #ffd4cf;
}}
QPushButton#stopButton:disabled {{
    background: #292929;
    border-color: #373737;
    color: #696969;
}}
QToolButton#removeButton, QToolButton#rangeRemoveButton,
QToolButton#folderResetButton {{
    background: transparent;
    border: none;
    color: {muted};
    padding: 1px 4px;
    min-height: 16px;
    font-size: 13px;
}}
QToolButton#removeButton:hover, QToolButton#rangeRemoveButton:hover {{
    color: #ffffff;
    background: #8f3b34;
}}
QToolButton#folderResetButton {{
    font-size: 11px;
}}
QToolButton#folderResetButton:hover {{
    color: #ffffff;
    background: #444444;
}}
QToolButton#addRangeButton {{
    background: transparent;
    border: 1px solid #454545;
    color: {blueSoft};
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    min-height: 18px;
}}
QToolButton#addRangeButton:hover {{
    border-color: {blue};
    background: #283140;
}}
QToolButton#folderButton {{
    font-size: 11px;
    padding: 2px 7px;
    min-height: 18px;
}}
QCheckBox {{
    spacing: 6px;
    color: #d8d8d8;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid #666666;
    border-radius: 3px;
    background: #181818;
}}
QCheckBox::indicator:hover {{
    border-color: {orange};
}}
QCheckBox::indicator:checked {{
    background: {orange};
    border-color: {orange};
    image: url({check});
}}
QCheckBox::indicator:disabled {{
    border-color: #444444;
    background: #222222;
}}
QCheckBox::indicator:checked:disabled {{
    background: #725536;
    border-color: #725536;
}}
QProgressBar {{
    background: #161616;
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {orange};
    border-radius: 3px;
}}
QPushButton#logToggle, QToolButton#logToggle {{
    background: transparent;
    border: none;
    color: #c8c8c8;
    font-size: 10px;
    font-weight: 800;
    padding: 1px 2px;
    min-height: 0;
    text-align: left;
}}
QPushButton#logToggle:hover, QToolButton#logToggle:hover {{
    color: #ffffff;
    background: transparent;
}}
QTextEdit#logOutput {{
    background: #141414;
    border: 1px solid #333333;
    border-radius: 4px;
    padding: 4px;
    color: #cfcfcf;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace;
    font-size: 11px;
}}
QToolTip {{
    background: #141414;
    color: #f0f0f0;
    border: 1px solid #4a4a4a;
    padding: 3px 5px;
}}
QWidget#shutdownOverlay {{
    background: rgba(15, 15, 15, 244);
    border: 2px solid {orange};
    border-radius: 8px;
}}
QLabel#shutdownTitle {{
    color: {orange};
    font-size: 11px;
    font-weight: 800;
}}
QLabel#shutdownCountdown {{
    color: #ffffff;
    font-size: 27px;
    font-weight: 800;
}}
QLabel#shutdownHint {{
    color: #b8b8b8;
    font-size: 12px;
}}
QPushButton#shutdownCancelButton {{
    background: {orange};
    border: 2px solid {orangeHover};
    border-radius: 7px;
    color: #161616;
    font-size: 18px;
    font-weight: 800;
    min-height: 58px;
    padding: 10px 14px;
}}
QPushButton#shutdownCancelButton:hover {{
    background: {orangeHover};
    border-color: #ffc27a;
}}
QPushButton#shutdownCancelButton:pressed {{
    background: #d9700d;
}}
""".format(
    text=TEXT,
    bg=BG,
    panel=PANEL,
    panelAlt=PANEL_ALT,
    border=BORDER,
    muted=MUTED,
    orange=ORANGE,
    orangeHover=ORANGE_HOVER,
    blue=BLUE,
    blueSoft=BLUE_SOFT,
    red=RED,
    green=GREEN,
    chevron=_asset("chevron-down.svg"),
    check=_asset("check.svg"),
)


def stylesheet() -> str:
    return _STYLESHEET
