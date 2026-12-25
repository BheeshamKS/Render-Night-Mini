"""The single Render Night Mini window."""

from __future__ import annotations

import html
import os
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME
from ..blender_detect import detect_blenders
from ..config import SettingsStore
from ..engine import STATE_PAUSED, STATE_RUNNING, QueueEngine
from ..models import RenderItem
from ..power import perform_shutdown
from ..sound import play_todung
from ..stay_awake import StayAwake
from .theme import BLUE_SOFT, GREEN, MUTED, RED, stylesheet
from .widgets import FileListWidget, blend_paths_from_mime, has_blend_urls

LOG_COLORS = {
    "info": "#cfcfcf",
    "muted": MUTED,
    "command": BLUE_SOFT,
    "success": GREEN,
    "warning": "#ffc266",
    "error": RED,
}

class _BlenderScanBridge(QObject):
    finished = Signal(list)


class MainWindow(QMainWindow):
    """All controls of the app live on this one vertically resizable screen."""

    history_loaded = Signal(str)
    SHUTDOWN_DEFAULT_SECONDS = 10

    def __init__(self, store: SettingsStore | None = None, parent=None):
        super().__init__(parent)
        self.store = store or SettingsStore()
        self._running = False
        self._paused = False
        self._log_unseen = 0
        self._history_by_id: dict[str, Any] = {}
        self._last_add_dir = os.path.expanduser("~")
        self.engine: QueueEngine | None = None
        self._scan_bridge = _BlenderScanBridge(self)
        self._scan_bridge.finished.connect(self._on_blender_scan_finished)
        self._scan_started = False
        self._scan_running = False
        self._is_closing = False

        # Phase 5: shutdown countdown, stay-awake and sound hooks. Tests can
        # replace these attributes with fakes without touching real systems.
        self.shutdown_countdown_seconds = self.SHUTDOWN_DEFAULT_SECONDS
        self._shutdown_remaining = 0
        self.shutdown_handler: Callable[[], Any] = perform_shutdown
        self.sound_player: Callable[[], Any] = play_todung
        self.stay_awake = StayAwake()
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setInterval(1000)
        self._shutdown_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._shutdown_timer.timeout.connect(self._on_shutdown_tick)

        # Callbacks are connected by the queue engine in later phases.
        self.render_handler: Callable[[], None] | None = None
        self.pause_handler: Callable[[], None] | None = None
        self.stop_handler: Callable[[], None] | None = None
        self.close_handler: Callable[[], None] | None = None

        self.setWindowTitle(APP_NAME)
        self.setObjectName("mainWindow")
        self.setFixedWidth(420)
        self.setMinimumHeight(520)
        self.resize(420, 840)
        self.setAcceptDrops(True)
        self.setStyleSheet(stylesheet())

        self._build_ui()
        self._apply_saved_settings()
        self._refresh_history_combo()
        self._refresh_controls()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Small brand strip.
        header = QFrame()
        header.setObjectName("headerBar")
        header.setFixedHeight(32)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 0, 12, 0)
        header_layout.setSpacing(8)
        brand_bar = QFrame()
        brand_bar.setObjectName("brandBar")
        brand_bar.setFixedSize(4, 14)
        brand = QLabel("RENDER NIGHT MINI")
        brand.setObjectName("brandTitle")
        self.header_meta = QLabel("0 files")
        self.header_meta.setObjectName("headerMeta")
        header_layout.addWidget(brand_bar)
        header_layout.addWidget(brand)
        header_layout.addStretch(1)
        header_layout.addWidget(self.header_meta)
        outer.addWidget(header)

        body = QWidget()
        outer.addWidget(body, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setSpacing(7)

        # 1. Blender path.
        blender_panel = QFrame()
        blender_panel.setObjectName("panel")
        blender_layout = QVBoxLayout(blender_panel)
        blender_layout.setContentsMargins(9, 6, 9, 7)
        blender_layout.setSpacing(3)
        blender_title = QLabel("BLENDER")
        blender_title.setObjectName("sectionLabel")
        blender_row = QHBoxLayout()
        blender_row.setContentsMargins(0, 0, 0, 0)
        blender_row.setSpacing(6)
        self.blender_combo = QComboBox()
        self.blender_combo.setObjectName("blenderCombo")
        self.blender_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.blender_combo.setMinimumWidth(60)
        self.blender_combo.setToolTip("Blender executable used for the queue")
        self.browse_blender_button = QPushButton("Browse")
        self.browse_blender_button.setObjectName("browseBlenderButton")
        self.browse_blender_button.setToolTip("Choose a Blender executable")
        self.browse_blender_button.setFixedWidth(68)
        blender_row.addWidget(self.blender_combo, 1)
        blender_row.addWidget(self.browse_blender_button)
        blender_layout.addWidget(blender_title)
        blender_layout.addLayout(blender_row)
        layout.addWidget(blender_panel)

        # 2. Add files.
        self.add_files_button = QPushButton("Add .blend files")
        self.add_files_button.setObjectName("addFilesButton")
        self.add_files_button.setToolTip("Add one or more .blend files (Ctrl+O)")
        self.add_files_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_files_button.setShortcut("Ctrl+O")
        layout.addWidget(self.add_files_button)

        # 3. File list.
        self.file_list = FileListWidget()
        layout.addWidget(self.file_list, 1)

        # 4. Shutdown and sound.
        options_panel = QFrame()
        options_panel.setObjectName("panel")
        options_layout = QHBoxLayout(options_panel)
        options_layout.setContentsMargins(10, 6, 10, 6)
        options_layout.setSpacing(14)
        self.shutdown_check = QCheckBox("Shut down when done")
        self.shutdown_check.setObjectName("shutdownCheck")
        self.shutdown_check.setToolTip("Shut down the computer after the queue finishes")
        self.sound_check = QCheckBox("Sound")
        self.sound_check.setObjectName("soundCheck")
        self.sound_check.setToolTip("Play a short sound when a file finishes")
        options_layout.addWidget(self.shutdown_check)
        options_layout.addWidget(self.sound_check)
        options_layout.addStretch(1)
        layout.addWidget(options_panel)

        # 5. Render / Pause / Stop, progress and current frame.
        transport_panel = QFrame()
        transport_panel.setObjectName("panel")
        transport_layout = QVBoxLayout(transport_panel)
        transport_layout.setContentsMargins(9, 8, 9, 8)
        transport_layout.setSpacing(7)
        buttons_row = QHBoxLayout()
        buttons_row.setContentsMargins(0, 0, 0, 0)
        buttons_row.setSpacing(6)
        self.render_button = QPushButton("Render")
        self.render_button.setObjectName("renderButton")
        self.render_button.setToolTip("Render checked files (F5)")
        self.render_button.setShortcut("F5")
        self.render_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.render_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setObjectName("pauseButton")
        self.pause_button.setToolTip("Kill the current render and keep finished frames")
        self.pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_button.setFixedWidth(84)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setToolTip("Stop the queue")
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setFixedWidth(70)
        buttons_row.addWidget(self.render_button, 1)
        buttons_row.addWidget(self.pause_button)
        buttons_row.addWidget(self.stop_button)
        transport_layout.addLayout(buttons_row)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(8)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("progressBar")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setToolTip("Queue progress")
        self.current_frame_label = QLabel("Frame: —")
        self.current_frame_label.setObjectName("currentFrameLabel")
        self.current_frame_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.current_frame_label.setMinimumWidth(86)
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.current_frame_label)
        transport_layout.addLayout(progress_row)
        layout.addWidget(transport_panel)

        # 6. Log, collapsed by default.
        log_panel = QFrame()
        log_panel.setObjectName("panel")
        log_layout = QVBoxLayout(log_panel)
        log_layout.setContentsMargins(8, 5, 8, 7)
        log_layout.setSpacing(4)
        self.log_toggle = QPushButton("▸  LOG")
        self.log_toggle.setObjectName("logToggle")
        self.log_toggle.setCheckable(True)
        self.log_toggle.setChecked(False)
        self.log_toggle.setFixedHeight(20)
        self.log_toggle.setToolTip("Show or hide the log")
        self.log_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.log_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.log_output = QTextEdit()
        self.log_output.setObjectName("logOutput")
        self.log_output.setReadOnly(True)
        self.log_output.setAcceptRichText(True)
        self.log_output.setMinimumHeight(112)
        self.log_output.setMaximumHeight(170)
        self.log_output.setVisible(False)
        self.log_output.setToolTip("Messages from Render Night Mini and Blender")
        log_layout.addWidget(self.log_toggle)
        log_layout.addWidget(self.log_output)
        layout.addWidget(log_panel)

        # 7. History dropdown.
        self.history_combo = QComboBox()
        self.history_combo.setObjectName("historyCombo")
        self.history_combo.setToolTip("Load a saved queue without starting it")
        layout.addWidget(self.history_combo)

        # Shutdown countdown overlay: covers this one window, never a new window.
        self.shutdown_overlay = QWidget(root)
        self.shutdown_overlay.setObjectName("shutdownOverlay")
        self.shutdown_overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        overlay_layout = QVBoxLayout(self.shutdown_overlay)
        overlay_layout.setContentsMargins(28, 30, 28, 30)
        overlay_layout.setSpacing(14)
        overlay_layout.addStretch(1)
        self.shutdown_title = QLabel("QUEUE FINISHED")
        self.shutdown_title.setObjectName("shutdownTitle")
        self.shutdown_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_countdown_label = QLabel("Shutting down in 10 seconds")
        self.shutdown_countdown_label.setObjectName("shutdownCountdown")
        self.shutdown_countdown_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_countdown_label.setWordWrap(True)
        self.shutdown_hint = QLabel("Press the button to stay on this computer.")
        self.shutdown_hint.setObjectName("shutdownHint")
        self.shutdown_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_hint.setWordWrap(True)
        self.shutdown_cancel_button = QPushButton("Do not shut down")
        self.shutdown_cancel_button.setObjectName("shutdownCancelButton")
        self.shutdown_cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shutdown_cancel_button.setMinimumHeight(58)
        self.shutdown_cancel_button.setToolTip("Cancel the shutdown and keep the computer on")
        self.shutdown_cancel_button.clicked.connect(lambda _checked=False: self.cancel_shutdown_countdown())
        overlay_layout.addWidget(self.shutdown_title)
        overlay_layout.addWidget(self.shutdown_countdown_label)
        overlay_layout.addWidget(self.shutdown_hint)
        overlay_layout.addSpacing(10)
        overlay_layout.addWidget(self.shutdown_cancel_button)
        overlay_layout.addStretch(1)
        self.shutdown_overlay.hide()
        self.shutdown_overlay.setGeometry(root.rect())

        # Signals.
        self.browse_blender_button.clicked.connect(self.choose_blender)
        self.blender_combo.currentIndexChanged.connect(self._on_blender_changed)
        self.add_files_button.clicked.connect(self.choose_blend_files)
        self.file_list.changed.connect(self._on_queue_changed)
        self.file_list.files_dropped.connect(self.add_blend_paths)
        self.shutdown_check.toggled.connect(self._on_shutdown_toggled)
        self.sound_check.toggled.connect(self._on_sound_toggled)
        self.render_button.clicked.connect(self._on_render_clicked)
        self.pause_button.clicked.connect(self._on_pause_clicked)
        self.stop_button.clicked.connect(self._on_stop_clicked)
        self.log_toggle.toggled.connect(self._set_log_expanded)
        self.history_combo.activated.connect(self._on_history_activated)

        self._set_log_expanded(False)

    # ------------------------------------------------------------- settings
    def _apply_saved_settings(self) -> None:
        self.shutdown_check.setChecked(self.store.shutdown_when_done)
        self.sound_check.setChecked(self.store.sound)
        if self.store.blender_path:
            self.add_custom_blender(self.store.blender_path, select=True, persist=False)
            self._refresh_controls()
        else:
            self.blender_combo.blockSignals(True)
            self.blender_combo.addItem("Looking for Blender…", None)
            self.blender_combo.setCurrentIndex(0)
            self.blender_combo.blockSignals(False)

    # ------------------------------------------------------- Blender scan
    def start_blender_scan(self) -> None:
        """Search for Blender installs in a worker thread so the UI stays live."""

        if self._scan_started:
            return
        self._scan_started = True
        self._scan_running = True
        if not self.store.blender_path:
            self.blender_combo.blockSignals(True)
            self.blender_combo.clear()
            self.blender_combo.addItem("Looking for Blender…", None)
            self.blender_combo.blockSignals(False)
            self._refresh_controls()
        thread = threading.Thread(target=self._scan_worker, name="rnm-blender-scan", daemon=True)
        thread.start()

    def _scan_worker(self) -> None:
        try:
            installs = detect_blenders()
        except Exception:
            installs = []
        self._scan_bridge.finished.emit(installs)

    def _on_blender_scan_finished(self, installs: list[Any]) -> None:
        self._scan_running = False
        self.set_blender_installations(installs)
        if installs:
            self.append_log(f"Found {len(installs)} Blender install{'s' if len(installs) != 1 else ''}.", "muted")
        else:
            self.append_log("No Blender found automatically. Use Browse to choose the executable.", "warning")

    # -------------------------------------------------------------- engine
    def attach_engine(self, engine: QueueEngine) -> None:
        """Connect the queue engine and restore a paused queue, if one exists."""

        self.engine = engine
        engine.log.connect(self.append_log)
        engine.row_state_changed.connect(self._on_engine_row_state)
        engine.progress_changed.connect(self._on_engine_progress)
        engine.state_changed.connect(self._on_engine_state)
        engine.history_changed.connect(self._refresh_history_combo)
        engine.file_finished.connect(self._on_engine_file_finished)
        engine.queue_finished.connect(self._on_engine_queue_finished)

        self.render_handler = self._engine_render_clicked
        self.pause_handler = engine.pause
        self.stop_handler = engine.stop
        self.close_handler = engine.shutdown_on_close

        if engine.state == STATE_PAUSED:
            self.stay_awake.release()
            self.cancel_shutdown_countdown(log=False)
            items = engine.paused_items()
            self.file_list.set_items(items)
            for item_id, state, message in engine.paused_row_states():
                row = self.file_list.row_for(item_id)
                if row is not None:
                    row.set_state(state, message or None)
            fraction, frame = engine.paused_progress()
            self.set_progress(fraction, frame)
            self._running = True
            self._paused = True
            if engine.paused_blender_path:
                self.add_custom_blender(engine.paused_blender_path, select=True, persist=True)
            self._refresh_controls()
            self.append_log("Paused queue restored. Press Resume to continue, or Stop.", "warning")
        else:
            self._running = False
            self._paused = False
            self._refresh_controls()

    def _engine_render_clicked(self) -> None:
        engine = self.engine
        if engine is None:
            return
        if self._paused:
            engine.resume(self.selected_blender_path())
            return
        items = [item.copy() for item in self.file_list.checked_items()]
        if not items or any(item.validation_error() for item in items):
            return
        for row in self.file_list.rows:
            row.set_state("")
        self.set_progress(0, None)
        engine.start(items, self.selected_blender_path())

    def _on_engine_row_state(self, item_id: str, state: str, message: str) -> None:
        row = self.file_list.row_for(item_id)
        if row is not None:
            row.set_state(state, message or None)

    def _on_engine_progress(self, fraction: float, frame: object) -> None:
        self.set_progress(float(fraction), frame if isinstance(frame, int) else None)

    def _on_engine_state(self, state: str) -> None:
        if state == STATE_RUNNING:
            # A new queue (or Resume) cancels any leftover shutdown countdown.
            if self._shutdown_timer.isActive() or self.shutdown_overlay.isVisible():
                self.cancel_shutdown_countdown(log=False)
            if not self.stay_awake.acquire():
                self.append_log("Could not block system sleep on this system.", "warning")
            self.set_busy(True, False)
        elif state == STATE_PAUSED:
            self.stay_awake.release()
            self.set_busy(True, True)
        else:
            self.stay_awake.release()
            self.set_busy(False, False)

    def _on_engine_file_finished(self, _item_id: str) -> None:
        if not self.sound_check.isChecked():
            return
        player = self.sound_player
        if callable(player):
            try:
                player()
            except Exception:
                pass

    def _on_engine_queue_finished(self, _all_ok: bool) -> None:
        # Natural finish only (Stop never emits queue_finished). Failed files
        # do not stop the countdown: the queue still finished.
        if self._is_closing:
            return
        if self.shutdown_check.isChecked():
            self.start_shutdown_countdown()

    def _on_shutdown_toggled(self, checked: bool) -> None:
        self.store.shutdown_when_done = bool(checked)
        self.store.save()

    def _on_sound_toggled(self, checked: bool) -> None:
        self.store.sound = bool(checked)
        self.store.save()

    # ------------------------------------------------------------ Blender
    @staticmethod
    def _install_fields(entry: Any) -> tuple[str, str]:
        if isinstance(entry, dict):
            return str(entry.get("path", "")), str(entry.get("version", ""))
        if hasattr(entry, "path"):
            return str(entry.path), str(getattr(entry, "version", ""))
        return str(entry), ""

    def set_blender_installations(self, installs: list[Any]) -> None:
        """Fill the Blender dropdown. Entries are expected newest first."""

        saved = self.store.blender_path
        self.blender_combo.blockSignals(True)
        self.blender_combo.clear()
        seen: set[str] = set()
        for entry in installs:
            path, version = self._install_fields(entry)
            if not path or path in seen:
                continue
            seen.add(path)
            label = f"{version}  ·  {path}" if version else path
            self.blender_combo.addItem(label, path)
            self.blender_combo.setItemData(self.blender_combo.count() - 1, path, Qt.ItemDataRole.ToolTipRole)

        # Keep a remembered custom/non-detected path as a selectable entry.
        if saved and saved not in seen:
            self.blender_combo.insertItem(0, f"Custom  ·  {saved}", saved)
            self.blender_combo.setItemData(0, saved, Qt.ItemDataRole.ToolTipRole)
        if not self.blender_combo.count():
            self.blender_combo.addItem("No Blender found", None)

        selected_index = self.blender_combo.findData(saved) if saved else 0
        if selected_index < 0:
            selected_index = 0
        self.blender_combo.setCurrentIndex(selected_index)
        chosen = self.blender_combo.currentData()
        if chosen and chosen != saved:
            self.store.blender_path = chosen
            self.store.save()
        self.blender_combo.blockSignals(False)
        self._refresh_controls()

    def add_custom_blender(self, path: str, select: bool = True, persist: bool = True) -> None:
        path = os.path.expanduser(str(path))
        existing = self.blender_combo.findData(path)
        if existing < 0:
            if self.blender_combo.count() == 1 and self.blender_combo.itemData(0) is None:
                self.blender_combo.clear()
            self.blender_combo.insertItem(0, f"Custom  ·  {path}", path)
            self.blender_combo.setItemData(0, path, Qt.ItemDataRole.ToolTipRole)
            existing = 0
        if select:
            self.blender_combo.setCurrentIndex(existing)
            self.store.blender_path = path
            if persist:
                self.store.save()
        self._refresh_controls()

    def choose_blender(self) -> None:
        start = self.selected_blender_path() or os.path.expanduser("~")
        path, _filter = QFileDialog.getOpenFileName(self, "Choose the Blender executable", start)
        if path:
            self.add_custom_blender(path)
            self.append_log(f"Blender executable set to {path}", "muted")

    def selected_blender_path(self) -> str | None:
        data = self.blender_combo.currentData()
        return str(data) if data else None

    def _on_blender_changed(self, _index: int) -> None:
        path = self.selected_blender_path()
        if path:
            self.store.blender_path = path
            self.store.save()

    # --------------------------------------------------------------- files
    def choose_blend_files(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Add .blend files", self._last_add_dir, "Blender files (*.blend);;All files (*)"
        )
        if paths:
            self._last_add_dir = os.path.dirname(paths[0]) or self._last_add_dir
            self.add_blend_paths(paths)

    def add_blend_paths(self, paths: list[str]) -> list[RenderItem]:
        added = self.file_list.add_paths(paths)
        if added:
            self.append_log(f"Added {len(added)} file{'s' if len(added) != 1 else ''} to the queue", "muted")
        return added

    def _on_queue_changed(self) -> None:
        self._refresh_controls()

    def _update_header_meta(self) -> None:
        items = self.file_list.items()
        if not items:
            self.header_meta.setText("0 files")
            return
        checked = sum(1 for item in items if item.checked)
        noun = "file" if len(items) == 1 else "files"
        self.header_meta.setText(f"{len(items)} {noun}  ·  {checked} on")

    # ----------------------------------------------------------- transport
    def set_busy(self, running: bool, paused: bool = False) -> None:
        self._running = bool(running)
        self._paused = bool(paused) and self._running
        self._refresh_controls()

    def _refresh_controls(self) -> None:
        self._update_header_meta()
        busy = self._running or self._paused
        errors = self.file_list.validation_errors()
        can_render = self.file_list.can_render()

        if self._paused:
            self.render_button.setText("Resume")
            self.render_button.setEnabled(True)
        else:
            self.render_button.setText("Render")
            self.render_button.setEnabled(can_render and not self._running)

        if errors and not busy:
            _item_id, name, problem = errors[0]
            self.render_button.setToolTip(f"Cannot render: {name}: {problem}")
        elif self._running:
            self.render_button.setToolTip("Rendering is in progress")
        elif self._paused:
            self.render_button.setToolTip("Resume from the cancelled frame")
        else:
            self.render_button.setToolTip("Render checked files (F5)")

        self.pause_button.setEnabled(self._running and not self._paused)
        self.stop_button.setEnabled(busy)

        self.add_files_button.setEnabled(not busy)
        self.browse_blender_button.setEnabled(not busy)
        self.blender_combo.setEnabled(not busy and self.blender_combo.count() > 0)
        self.history_combo.setEnabled(not busy and bool(self._history_by_id))
        self.file_list.set_locked(busy)

    def _on_render_clicked(self) -> None:
        if callable(self.render_handler):
            self.render_handler()
            return
        checked = self.file_list.checked_items()
        self.append_log(
            f"Render pressed for {len(checked)} file{'s' if len(checked) != 1 else ''}; render engine is not connected yet.",
            "muted",
        )

    def _on_pause_clicked(self) -> None:
        if callable(self.pause_handler):
            self.pause_handler()

    def _on_stop_clicked(self) -> None:
        if callable(self.stop_handler):
            self.stop_handler()

    def set_progress(self, fraction: float | None, current_frame: int | None = None) -> None:
        """Set queue progress (0..1) and the current frame label."""

        if fraction is None:
            self.progress_bar.setValue(0)
        else:
            self.progress_bar.setValue(max(0, min(1000, int(round(fraction * 1000)))))
        if current_frame is None:
            self.current_frame_label.setText("Frame: —")
        else:
            self.current_frame_label.setText(f"Frame: {current_frame}")

    def reset_progress(self) -> None:
        self.set_progress(0, None)

    # ----------------------------------------------------------------- log
    def _set_log_expanded(self, expanded: bool) -> None:
        self.log_toggle.blockSignals(True)
        self.log_toggle.setChecked(bool(expanded))
        self.log_toggle.blockSignals(False)
        self.log_output.setVisible(bool(expanded))
        if expanded:
            self._log_unseen = 0
            self.log_toggle.setText("▾  LOG")
            self.log_output.verticalScrollBar().setValue(self.log_output.verticalScrollBar().maximum())
        else:
            self.log_toggle.setText("▸  LOG" + (f"  ({self._log_unseen})" if self._log_unseen else ""))

    def append_log(self, message: str, level: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        color = LOG_COLORS.get(level, LOG_COLORS["info"])
        escaped = html.escape(str(message)).replace("\n", "<br>")
        self.log_output.append(
            f'<span style="color:#7a7a7a">[{stamp}]</span> <span style="color:{color}">{escaped}</span>'
        )
        if not self.log_toggle.isChecked():
            self._log_unseen += 1
            self.log_toggle.setText(f"▸  LOG  ({self._log_unseen})")

    def clear_log(self) -> None:
        self.log_output.clear()

    # ------------------------------------------------------------- history
    def _refresh_history_combo(self) -> None:
        entries = self.store.history_entries()
        self._history_by_id = {entry.id: entry for entry in entries}
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        self.history_combo.addItem("History  ·  select a saved queue", None)
        for entry in entries:
            self.history_combo.addItem(entry.label(), entry.id)
            tip = "\n".join(item.display_name for item in entry.items) or "Empty queue"
            self.history_combo.setItemData(self.history_combo.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
        if not entries:
            self.history_combo.setItemText(0, "History  ·  no saved queues yet")
        self.history_combo.setCurrentIndex(0)
        self.history_combo.blockSignals(False)
        self._refresh_controls()

    def refresh_history(self) -> None:
        self._refresh_history_combo()

    def _on_history_activated(self, index: int) -> None:
        entry_id = self.history_combo.itemData(index)
        if entry_id:
            self.load_history_entry(str(entry_id))
        self.history_combo.blockSignals(True)
        self.history_combo.setCurrentIndex(0)
        self.history_combo.blockSignals(False)

    def load_history_entry(self, entry_id: str) -> bool:
        entry = self._history_by_id.get(entry_id)
        if entry is None:
            entry = next((item for item in self.store.history_entries() if item.id == entry_id), None)
        if entry is None:
            return False
        self.file_list.set_items([item.copy() for item in entry.items])
        self.append_log(f"Loaded saved queue from {entry.created_at} — not started.", "muted")
        self.history_loaded.emit(entry_id)
        self._refresh_controls()
        return True

    # ----------------------------------------------------------- drag/drop
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if has_blend_urls(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = blend_paths_from_mime(event.mimeData())
        if paths and not (self._running or self._paused):
            event.acceptProposedAction()
            self.add_blend_paths(paths)
        else:
            event.ignore()

    # ------------------------------------------------- shutdown countdown
    def is_shutdown_countdown_active(self) -> bool:
        return self._shutdown_timer.isActive() and self.shutdown_overlay.isVisible()

    def _sync_shutdown_overlay_geometry(self) -> None:
        root = self.centralWidget()
        overlay = getattr(self, "shutdown_overlay", None)
        if root is not None and overlay is not None:
            overlay.setGeometry(root.rect())

    def _update_shutdown_label(self) -> None:
        remaining = max(0, int(self._shutdown_remaining))
        self.shutdown_countdown_label.setText(
            f"Shutting down in {remaining} second{'s' if remaining != 1 else ''}"
        )

    def start_shutdown_countdown(self, seconds: int | None = None) -> None:
        total = self.shutdown_countdown_seconds if seconds is None else seconds
        total = max(1, int(total))
        self._shutdown_timer.stop()
        self._shutdown_remaining = total
        self._update_shutdown_label()
        self._sync_shutdown_overlay_geometry()
        self.shutdown_overlay.show()
        self.shutdown_overlay.raise_()
        self.shutdown_cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._shutdown_timer.start()
        self.append_log(
            f"Queue finished. Shutting down in {total} second{'s' if total != 1 else ''}.",
            "warning",
        )

    def _on_shutdown_tick(self) -> None:
        if self._shutdown_remaining > 0:
            self._shutdown_remaining -= 1
        if self._shutdown_remaining > 0:
            self._update_shutdown_label()
            return
        self._shutdown_timer.stop()
        self.shutdown_overlay.hide()
        self._run_shutdown()

    def _run_shutdown(self) -> None:
        handler = self.shutdown_handler
        if not callable(handler):
            return
        try:
            result = handler()
        except Exception as exc:
            self.append_log(f"Could not shut down: {exc}", "error")
            return
        if isinstance(result, dict):
            if result.get("dry_run"):
                command = " ".join(str(part) for part in (result.get("command") or []))
                self.append_log(f"Shutdown dry run: would run {command}", "warning")
            elif result.get("ok"):
                self.append_log("Shutting down now.", "warning")
            else:
                self.append_log(f"Could not shut down: {result.get('error') or 'command failed'}", "error")
        elif result is False:
            self.append_log("Could not shut down.", "error")
        else:
            self.append_log("Shutting down now.", "warning")

    def cancel_shutdown_countdown(self, log: bool = True) -> None:
        was_active = self._shutdown_timer.isActive() or self.shutdown_overlay.isVisible()
        self._shutdown_timer.stop()
        self.shutdown_overlay.hide()
        self._shutdown_remaining = 0
        if log and was_active:
            self.append_log("Shutdown cancelled.", "info")

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._sync_shutdown_overlay_geometry()

    # --------------------------------------------------------------- close
    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._is_closing = True
        self.cancel_shutdown_countdown(log=False)
        self.stay_awake.release()
        if callable(self.close_handler):
            self.close_handler()
        event.accept()
