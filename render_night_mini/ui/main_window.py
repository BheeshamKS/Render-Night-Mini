"""The single Render Night Mini window."""

from __future__ import annotations

import html
import os
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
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
from ..notifications import NotificationService
from ..power import perform_shutdown
from ..sound import play_shutdown_chime, play_todung
from ..stay_awake import StayAwake
from . import theme
from .theme import LOG_COLORS, LOG_TIMESTAMP, Sizes as S, icon, icon_pixmap, stylesheet
from .widgets import (
    ComboBox,
    FileListWidget,
    JoinedGroup,
    SectionPanel,
    blend_paths_from_mime,
    has_blend_urls,
    property_label,
)


class _BlenderScanBridge(QObject):
    finished = Signal(list)


class MainWindow(QMainWindow):
    """All controls of the app live on this one vertically resizable screen."""

    history_loaded = Signal(str)
    SHUTDOWN_DEFAULT_SECONDS = 30
    SHUTDOWN_CHIME_INTERVAL_MS = 5000

    def __init__(
        self,
        store: SettingsStore | None = None,
        parent=None,
        *,
        notification_service: Any | None = None,
    ):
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
        self.shutdown_chime_player: Callable[[], Any] = play_shutdown_chime
        self.notification_service = (
            notification_service if notification_service is not None else NotificationService(self)
        )
        self.notification_service.cancel_requested.connect(self._on_notification_cancel_requested)
        self.notification_service.send_failed.connect(self._on_notification_send_failed)
        self.notification_service.permission_failed.connect(self._on_notification_permission_failed)
        self._notification_permission_requested = False
        self.stay_awake = StayAwake()
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setInterval(1000)
        self._shutdown_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._shutdown_timer.timeout.connect(self._on_shutdown_tick)
        self._shutdown_chime_timer = QTimer(self)
        self._shutdown_chime_timer.setInterval(self.SHUTDOWN_CHIME_INTERVAL_MS)
        self._shutdown_chime_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._shutdown_chime_timer.timeout.connect(self._play_shutdown_chime)
        self._min_height_timer = QTimer(self)
        self._min_height_timer.setSingleShot(True)
        self._min_height_timer.setInterval(0)
        self._min_height_timer.timeout.connect(self._apply_window_minimum)

        # Callbacks are connected by the queue engine in later phases.
        self.render_handler: Callable[[], None] | None = None
        self.pause_handler: Callable[[], None] | None = None
        self.stop_handler: Callable[[], None] | None = None
        self.close_handler: Callable[[], None] | None = None

        self.setWindowTitle(APP_NAME)
        self.setObjectName("mainWindow")
        self.setFixedWidth(S.WINDOW_WIDTH)
        self.setMinimumHeight(S.WINDOW_MIN_HEIGHT)
        self.resize(S.WINDOW_WIDTH, S.WINDOW_DEFAULT_HEIGHT)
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

        # Blender-style editor header strip.
        header = QFrame()
        header.setObjectName("headerBar")
        header.setFixedHeight(S.HEADER_HEIGHT)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(S.BODY_MARGIN, 0, S.BODY_MARGIN, 0)
        header_layout.setSpacing(S.SECTION_GAP)
        self.header_title = QLabel(APP_NAME)
        self.header_title.setObjectName("headerTitle")
        self.header_meta = QLabel("0 files")
        self.header_meta.setObjectName("headerMeta")
        self.header_meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header_layout.addWidget(self.header_title)
        header_layout.addStretch(1)
        header_layout.addWidget(self.header_meta)
        outer.addWidget(header)

        body = QWidget()
        body.setObjectName("body")
        outer.addWidget(body, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(S.BODY_MARGIN, S.BODY_MARGIN, S.BODY_MARGIN, S.BODY_MARGIN)
        layout.setSpacing(S.SECTION_GAP)
        self._sections: list[SectionPanel] = []

        # 1. Blender executable: right-aligned label + joined combo/Browse group.
        self.blender_section = SectionPanel("Blender")
        blender_row = QHBoxLayout()
        blender_row.setContentsMargins(0, 0, 0, 0)
        blender_row.setSpacing(S.PROPERTY_GAP)
        blender_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.blender_group = JoinedGroup()
        self.blender_combo = ComboBox()
        self.blender_combo.setObjectName("blenderCombo")
        self.blender_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.blender_combo.setMinimumWidth(60)
        self.blender_combo.setFixedHeight(S.CONTROL_HEIGHT)
        self.blender_combo.setToolTip("Blender executable used for the queue")
        self.browse_blender_button = QPushButton("Browse")
        self.browse_blender_button.setObjectName("browseBlenderButton")
        self.browse_blender_button.setIcon(icon("folder", size=S.ICON_SIZE))
        self.browse_blender_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.browse_blender_button.setToolTip("Choose a Blender executable")
        self.browse_blender_button.setFixedWidth(S.BROWSE_BUTTON_WIDTH)
        self.browse_blender_button.setFixedHeight(S.CONTROL_HEIGHT)
        self.blender_group.add_widget(self.blender_combo, 1)
        self.blender_group.add_widget(self.browse_blender_button)
        blender_row.addWidget(property_label("Blender"))
        blender_row.addWidget(self.blender_group, 1)
        self.blender_section.body_layout.addLayout(blender_row)
        layout.addWidget(self.blender_section)
        self._sections.append(self.blender_section)

        # 2. Queue: compact add operator + Blender-style UIList.
        self.queue_section = SectionPanel("Queue", expandable=True)
        self.add_files_button = QPushButton("Add .blend files")
        self.add_files_button.setObjectName("addFilesButton")
        self.add_files_button.setIcon(icon("plus", size=S.ICON_SIZE))
        self.add_files_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.add_files_button.setToolTip("Add one or more .blend files (Ctrl+O)")
        self.add_files_button.setShortcut("Ctrl+O")
        self.add_files_button.setFixedHeight(S.CONTROL_HEIGHT)
        self.add_files_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.queue_section.body_layout.addWidget(self.add_files_button)
        self.file_list = FileListWidget()
        self.queue_section.body_layout.addWidget(self.file_list, 1)
        layout.addWidget(self.queue_section, 1)
        self._sections.append(self.queue_section)

        # 3. When Done: shutdown and sound checkboxes.
        self.done_section = SectionPanel("When Done")
        options_row = QHBoxLayout()
        options_row.setContentsMargins(0, 0, 0, 0)
        options_row.setSpacing(S.BODY_MARGIN)
        options_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.shutdown_check = QCheckBox("Shut down when done")
        self.shutdown_check.setObjectName("shutdownCheck")
        self.shutdown_check.setToolTip("Shut down the computer after the queue finishes")
        self.sound_check = QCheckBox("Sound")
        self.sound_check.setObjectName("soundCheck")
        self.sound_check.setToolTip("Play a short sound when a file finishes")
        options_row.addWidget(self.shutdown_check)
        options_row.addWidget(self.sound_check)
        options_row.addStretch(1)
        self.done_section.body_layout.addLayout(options_row)
        layout.addWidget(self.done_section)
        self._sections.append(self.done_section)

        # 4. Render: joined Render/Pause/Stop group + progress row.
        self.render_section = SectionPanel("Render")
        self.transport_group = JoinedGroup()
        self.render_button = QPushButton("Render")
        self.render_button.setObjectName("renderButton")
        self.render_button.setIcon(
            icon(
                "play",
                color=theme.TEXT_BRIGHT,
                disabled_color=theme.TEXT_DISABLED,
                active_color=theme.TEXT_BRIGHT,
                size=S.ICON_SIZE,
            )
        )
        self.render_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.render_button.setToolTip("Render checked files (F5)")
        self.render_button.setShortcut("F5")
        self.render_button.setFixedHeight(S.CONTROL_HEIGHT)
        self.render_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setObjectName("pauseButton")
        self.pause_button.setIcon(icon("pause", size=S.ICON_SIZE))
        self.pause_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.pause_button.setToolTip("Kill the current render and keep finished frames")
        self.pause_button.setFixedWidth(S.PAUSE_BUTTON_WIDTH)
        self.pause_button.setFixedHeight(S.CONTROL_HEIGHT)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setIcon(icon("stop", size=S.ICON_SIZE))
        self.stop_button.setIconSize(QSize(S.ICON_SIZE, S.ICON_SIZE))
        self.stop_button.setToolTip("Stop the queue")
        self.stop_button.setFixedWidth(S.STOP_BUTTON_WIDTH)
        self.stop_button.setFixedHeight(S.CONTROL_HEIGHT)
        self.transport_group.add_widget(self.render_button, 1)
        self.transport_group.add_widget(self.pause_button)
        self.transport_group.add_widget(self.stop_button)
        self.render_section.body_layout.addWidget(self.transport_group)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(S.BODY_MARGIN)
        progress_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("progressBar")
        self.progress_bar.setRange(0, S.PROGRESS_MAX)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(S.PROGRESS_HEIGHT)
        self.progress_bar.setToolTip("Queue progress")
        self.current_frame_label = QLabel("Frame: —")
        self.current_frame_label.setObjectName("currentFrameLabel")
        self.current_frame_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.current_frame_label.setMinimumWidth(72)
        self.current_frame_label.setFixedHeight(S.CONTROL_HEIGHT)
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.current_frame_label)
        self.render_section.body_layout.addLayout(progress_row)
        layout.addWidget(self.render_section)
        self._sections.append(self.render_section)

        # 5. Log: collapsible Blender panel, collapsed by default.
        self.log_section = SectionPanel(
            "Log",
            header_object_name="logToggle",
            body_margins=S.LOG_SECTION_MARGINS,
        )
        self.log_toggle = self.log_section.header_button
        self.log_toggle.setToolTip("Show or hide the log")
        self.log_output = QTextEdit()
        self.log_output.setObjectName("logOutput")
        self.log_output.setReadOnly(True)
        self.log_output.setAcceptRichText(True)
        self.log_output.setFixedHeight(S.LOG_HEIGHT)
        self.log_output.setVisible(False)
        self.log_output.setToolTip("Messages from Render Night Mini and Blender")
        self.log_section.body_layout.addWidget(self.log_output)
        layout.addWidget(self.log_section)
        self._sections.append(self.log_section)

        # 6. History: property row with right-aligned label.
        history_row = QHBoxLayout()
        history_row.setContentsMargins(0, 0, 0, 0)
        history_row.setSpacing(S.PROPERTY_GAP)
        history_row.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.history_combo = ComboBox()
        self.history_combo.setObjectName("historyCombo")
        self.history_combo.setFixedHeight(S.CONTROL_HEIGHT)
        self.history_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.history_combo.setToolTip("Load a saved queue without starting it")
        history_row.addWidget(property_label("History"))
        history_row.addWidget(self.history_combo, 1)
        layout.addLayout(history_row)

        # Shutdown countdown overlay: covers this one window, never a new window.
        self.shutdown_overlay = QWidget(root)
        self.shutdown_overlay.setObjectName("shutdownOverlay")
        self.shutdown_overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        overlay_layout = QVBoxLayout(self.shutdown_overlay)
        overlay_layout.setContentsMargins(S.OVERLAY_MARGIN, S.OVERLAY_MARGIN, S.OVERLAY_MARGIN, S.OVERLAY_MARGIN)
        overlay_layout.setSpacing(S.OVERLAY_SPACING)
        overlay_layout.addStretch(1)
        self.shutdown_icon = QLabel()
        self.shutdown_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_icon.setPixmap(icon_pixmap("alert", theme.WARNING, S.SHUTDOWN_ICON_SIZE))
        self.shutdown_title = QLabel("Queue finished")
        self.shutdown_title.setObjectName("shutdownTitle")
        self.shutdown_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_countdown_label = QLabel("Shutting down in 30 seconds")
        self.shutdown_countdown_label.setObjectName("shutdownCountdown")
        self.shutdown_countdown_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_countdown_label.setWordWrap(True)
        self.shutdown_hint = QLabel("Press the button to stay on this computer.")
        self.shutdown_hint.setObjectName("shutdownHint")
        self.shutdown_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shutdown_hint.setWordWrap(True)
        self.shutdown_cancel_button = QPushButton("Do not shut down")
        self.shutdown_cancel_button.setObjectName("shutdownCancelButton")
        self.shutdown_cancel_button.setMinimumHeight(S.SHUTDOWN_BUTTON_HEIGHT)
        self.shutdown_cancel_button.setToolTip("Cancel the shutdown and keep the computer on")
        self.shutdown_cancel_button.clicked.connect(lambda _checked=False: self.cancel_shutdown_countdown())
        overlay_layout.addWidget(self.shutdown_icon)
        overlay_layout.addWidget(self.shutdown_title)
        overlay_layout.addWidget(self.shutdown_countdown_label)
        overlay_layout.addWidget(self.shutdown_hint)
        overlay_layout.addSpacing(S.BODY_MARGIN)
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
        for section in self._sections:
            section.toggled.connect(self._on_section_toggled)

        self._set_log_expanded(False)
        self._apply_tab_order()
        self._update_window_minimum()
        self.blender_combo.setFocus(Qt.FocusReason.OtherFocusReason)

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
        if checked:
            self._request_notification_permission_once()

    def _request_notification_permission_once(self) -> None:
        if self._notification_permission_requested:
            return
        self._notification_permission_requested = True
        try:
            self.notification_service.request_permission()
        except Exception as exc:
            self.append_log(f"Notification permission request failed: {exc}", "error")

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
            label = f"{version}   {path}" if version else path
            self.blender_combo.addItem(label, path)
            self.blender_combo.setItemData(self.blender_combo.count() - 1, path, Qt.ItemDataRole.ToolTipRole)

        # Keep a remembered custom/non-detected path as a selectable entry.
        if saved and saved not in seen:
            self.blender_combo.insertItem(0, f"Custom   {saved}", saved)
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
            self.blender_combo.insertItem(0, f"Custom   {path}", path)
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
        self._apply_tab_order()
        self._update_window_minimum()

    def _on_section_toggled(self, _expanded: bool) -> None:
        self._update_window_minimum()

    def _apply_tab_order(self) -> None:
        """Keep keyboard order in visual reading order, including rows."""

        widgets: list[QWidget] = [
            self.blender_section.header_button,
            self.blender_combo,
            self.browse_blender_button,
            self.queue_section.header_button,
            self.add_files_button,
        ]
        for row in self.file_list.rows:
            widgets.extend(row.tab_widgets())
        widgets.extend(
            [
                self.done_section.header_button,
                self.shutdown_check,
                self.sound_check,
                self.render_section.header_button,
                self.render_button,
                self.pause_button,
                self.stop_button,
                self.log_toggle,
                self.log_output,
                self.history_combo,
            ]
        )
        for first, second in zip(widgets, widgets[1:]):
            QWidget.setTabOrder(first, second)

    def _update_window_minimum(self) -> None:
        """Grow the minimum height when an open panel needs the room."""

        self._apply_window_minimum()
        self._min_height_timer.start()

    def _apply_window_minimum(self) -> None:
        central = self.centralWidget()
        if central is not None and central.layout() is not None:
            central.layout().invalidate()
            central.layout().activate()
        hint = central.minimumSizeHint().height() if central is not None else self.minimumSizeHint().height()
        self.setMinimumHeight(max(S.WINDOW_MIN_HEIGHT, int(hint)))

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
    def _update_log_header(self) -> None:
        expanded = self.log_toggle.isChecked()
        if expanded:
            self.log_toggle.setText("Log")
        else:
            count = f"  ({self._log_unseen})" if self._log_unseen else ""
            self.log_toggle.setText(f"Log{count}")

    def _set_log_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        self.log_toggle.blockSignals(True)
        self.log_toggle.setChecked(expanded)
        self.log_toggle.blockSignals(False)
        self.log_section.set_expanded(expanded)
        self.log_output.setVisible(expanded)
        if expanded:
            self._log_unseen = 0
            self.log_output.verticalScrollBar().setValue(self.log_output.verticalScrollBar().maximum())
        self._update_log_header()
        self._update_window_minimum()

    def append_log(self, message: str, level: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        color = LOG_COLORS.get(level, LOG_COLORS["info"])
        escaped = html.escape(str(message)).replace("\n", "<br>")
        self.log_output.append(
            f'<span style="color:{LOG_TIMESTAMP}">[{stamp}]</span> <span style="color:{color}">{escaped}</span>'
        )
        if not self.log_toggle.isChecked():
            self._log_unseen += 1
            self._update_log_header()

    def clear_log(self) -> None:
        self.log_output.clear()

    # ------------------------------------------------------------- history
    @staticmethod
    def _history_entry_label(entry: Any) -> str:
        try:
            stamp = datetime.fromisoformat(entry.created_at).strftime("%d %b %H:%M")
        except ValueError:
            stamp = str(entry.created_at)
        count = len(entry.items)
        noun = "file" if count == 1 else "files"
        if entry.items:
            first = entry.items[0].display_name
            names = first if count == 1 else f"{first} +{count - 1}"
        else:
            names = "empty"
        return f"{stamp}   {count} {noun}   {names}"

    def _refresh_history_combo(self) -> None:
        entries = self.store.history_entries()
        self._history_by_id = {entry.id: entry for entry in entries}
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        self.history_combo.addItem("Load saved queue…" if entries else "No saved queues yet", None)
        for entry in entries:
            self.history_combo.addItem(self._history_entry_label(entry), entry.id)
            tip = "\n".join(item.display_name for item in entry.items) or "Empty queue"
            self.history_combo.setItemData(self.history_combo.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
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

    def _on_notification_cancel_requested(self) -> None:
        self.cancel_shutdown_countdown()

    def _on_notification_send_failed(self, message: str) -> None:
        self.append_log(f"Shutdown notification failed: {message}", "error")

    def _on_notification_permission_failed(self, message: str) -> None:
        self.append_log(f"Notification permission request failed: {message}", "error")

    def _play_shutdown_chime(self) -> None:
        player = self.shutdown_chime_player
        if callable(player):
            try:
                player()
            except Exception:
                pass

    def _clear_shutdown_notification(self) -> None:
        try:
            self.notification_service.clear_shutdown_notification()
        except Exception as exc:
            self.append_log(f"Could not close shutdown notification: {exc}", "error")

    def start_shutdown_countdown(self, seconds: int | None = None) -> None:
        total = self.shutdown_countdown_seconds if seconds is None else seconds
        total = max(1, int(total))
        self._shutdown_timer.stop()
        self._shutdown_chime_timer.stop()
        self._shutdown_remaining = total
        self._update_shutdown_label()
        self._sync_shutdown_overlay_geometry()
        self.shutdown_overlay.show()
        self.shutdown_overlay.raise_()
        self.shutdown_cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._shutdown_timer.start()
        self._shutdown_chime_timer.start()
        self._play_shutdown_chime()
        self.append_log(
            f"Queue finished. Shutting down in {total} second{'s' if total != 1 else ''}.",
            "warning",
        )
        try:
            self.notification_service.show_shutdown_countdown(total)
        except Exception as exc:
            self.append_log(f"Shutdown notification failed: {exc}", "error")

    def _on_shutdown_tick(self) -> None:
        if self._shutdown_remaining > 0:
            self._shutdown_remaining -= 1
        if self._shutdown_remaining > 0:
            self._update_shutdown_label()
            return
        self._shutdown_timer.stop()
        self._shutdown_chime_timer.stop()
        self.shutdown_overlay.hide()
        self._clear_shutdown_notification()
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
        was_active = (
            self._shutdown_timer.isActive()
            or self._shutdown_chime_timer.isActive()
            or self.shutdown_overlay.isVisible()
        )
        self._shutdown_timer.stop()
        self._shutdown_chime_timer.stop()
        self.shutdown_overlay.hide()
        self._shutdown_remaining = 0
        self._clear_shutdown_notification()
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
