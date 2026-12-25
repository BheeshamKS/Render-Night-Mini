"""Queue engine: runs checked files one at a time through Blender.

A background worker thread owns the Blender child process and reads its
machine-readable helper lines. Pause and Stop are handled immediately from the
UI thread: they set a request and kill the active Blender process tree, which
also frees the worker's blocked pipe read. Paused state is saved as JSON so a
new app launch can resume exactly where it stopped.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from .blender_env import clean_env_for_blender
from .config import PAUSED_FILE, SettingsStore, paused_state_path, read_json, write_json_atomic
from .models import RenderItem
from .planner import (
    build_encode_invocation,
    build_encode_spec,
    build_helper_invocation,
    build_helper_spec,
    expected_keys,
    helper_script_path,
    intermediate_frame_path,
)
from .subprocess_utils import kill_process_tree, spawn_kwargs

STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"
PAUSED_VERSION = 1


@dataclass
class JobState:
    item: RenderItem
    job_id: str
    completed: set[tuple[int, int]] = field(default_factory=set)
    plan: dict | None = None
    status: str = "pending"  # pending, running, done, failed
    error: str | None = None
    partials_ok: bool = False

    def to_paused_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "item": self.item.to_dict(),
            "completed": sorted([int(seg), int(idx)] for seg, idx in self.completed),
            "plan": self.plan,
            "status": self.status if self.status in ("pending", "done", "failed") else "pending",
            "error": self.error,
            "partials_ok": bool(self.partials_ok),
        }

    @classmethod
    def from_paused_dict(cls, raw: Any) -> "JobState":
        if not isinstance(raw, dict):
            raise ValueError("A paused job must be an object")
        item = RenderItem.from_dict(raw.get("item"))
        completed: set[tuple[int, int]] = set()
        for pair in raw.get("completed", []) or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                completed.add((int(pair[0]), int(pair[1])))
        plan = raw.get("plan") if isinstance(raw.get("plan"), dict) else None
        status = str(raw.get("status", "pending"))
        if status not in ("pending", "done", "failed"):
            status = "pending"
        return cls(
            item=item,
            job_id=str(raw.get("job_id") or uuid.uuid4().hex[:12]),
            completed=completed,
            plan=plan,
            status=status,
            error=(str(raw["error"]) if raw.get("error") else None),
            partials_ok=bool(raw.get("partials_ok", False)),
        )


class QueueEngine(QObject):
    """State machine and worker for one render queue."""

    log = Signal(str, str)  # message, level
    row_state_changed = Signal(str, str, str)  # item id, state, message
    progress_changed = Signal(float, object)  # fraction 0..1, current frame (int or None)
    state_changed = Signal(str)  # idle | running | paused
    history_changed = Signal()
    file_finished = Signal(str)  # item id; emitted after done or failed
    queue_finished = Signal(bool)  # all files succeeded (natural finish only)

    # Video outputs render intermediate frames, then a second Blender pass encodes them.
    video_supported = True

    def __init__(self, store: SettingsStore, paused_path: str | os.PathLike[str] | None = None, parent=None):
        super().__init__(parent)
        self.store = store
        self._paused_path = Path(paused_path) if paused_path is not None else paused_state_path()
        self._state = STATE_IDLE
        self._jobs: list[JobState] = []
        self._active_blender_path: str | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._request_mode: str | None = None
        self._current_frame: int | None = None
        self._paused_frame: int | None = None
        self._last_fraction = 0.0
        self._closing = False
        self._killed_pid: int | None = None
        self._load_paused()

    # ----------------------------------------------------------- properties
    @property
    def state(self) -> str:
        return self._state

    @property
    def paused_blender_path(self) -> str | None:
        return self._active_blender_path

    def paused_items(self) -> list[RenderItem]:
        return [job.item.copy() for job in self._jobs]

    def paused_row_states(self) -> list[tuple[str, str, str]]:
        return [
            (job.item.id, job.status, job.error or "")
            for job in self._jobs
            if job.status in ("done", "failed")
        ]

    def paused_progress(self) -> tuple[float, int | None]:
        total = len(self._jobs)
        if not total:
            return 0.0, None
        finished = sum(1 for job in self._jobs if job.status in ("done", "failed"))
        pending = [job for job in self._jobs if job.status == "pending"]
        if pending and len(pending) == total - finished:
            index = self._jobs.index(pending[0])
            job = pending[0]
            keys = expected_keys(job.plan)
            within = (len(keys & job.completed) / len(keys)) if keys else 0.0
            fraction = (index + within) / total
        else:
            fraction = finished / total
        return min(1.0, fraction), self._paused_frame

    # ------------------------------------------------------ persisted state
    def _load_paused(self) -> None:
        raw = read_json(self._paused_path, None)
        if not isinstance(raw, dict) or raw.get("version") != PAUSED_VERSION:
            return
        try:
            jobs = [JobState.from_paused_dict(entry) for entry in raw.get("jobs", [])]
        except (ValueError, TypeError, KeyError):
            return
        if not jobs or not any(job.status == "pending" for job in jobs):
            return
        self._jobs = jobs
        self._active_blender_path = raw.get("blender_path") or None
        paused_frame = raw.get("paused_frame")
        self._paused_frame = int(paused_frame) if isinstance(paused_frame, int) and not isinstance(paused_frame, bool) else None
        self._state = STATE_PAUSED

    def _save_paused(self, jobs: list[JobState], frame: int | None) -> None:
        data = {
            "version": PAUSED_VERSION,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "blender_path": self._active_blender_path,
            "paused_frame": frame,
            "jobs": [job.to_paused_dict() for job in jobs],
        }
        write_json_atomic(self._paused_path, data)

    def _clear_paused(self) -> None:
        try:
            self._paused_path.unlink(missing_ok=True)
        except OSError:
            pass

    # --------------------------------------------------------- start/resume
    def _join_old_thread(self) -> bool:
        old = self._thread
        if old is not None and old.is_alive():
            if old is threading.current_thread():
                return True
            old.join(timeout=1.5)
        return not (old is not None and old.is_alive())

    def start(self, items: list[RenderItem], blender_path: str | None = None) -> bool:
        """Start a new queue with the checked items (already validated by UI)."""

        if self._state != STATE_IDLE:
            return False
        if not self._join_old_thread():
            return False
        if not items or any(item.validation_error() for item in items):
            return False
        if not blender_path:
            self.log.emit("No Blender executable is selected.", "error")
            return False
        jobs = [JobState(item=item.copy(), job_id=uuid.uuid4().hex[:12]) for item in items]
        try:
            self.store.add_history([item.copy() for item in items])
        except OSError as exc:
            self.log.emit(f"Could not save history: {exc}", "warning")
        self.history_changed.emit()
        self._clear_paused()
        self._begin(jobs, blender_path, resume=False)
        return True

    def resume(self, blender_path: str | None = None) -> bool:
        """Continue a paused queue from the first frame not confirmed written."""

        if self._state != STATE_PAUSED:
            return False
        if not self._join_old_thread():
            return False
        if not self._jobs:
            self._load_paused()
        if not self._jobs or not any(job.status == "pending" for job in self._jobs):
            self._clear_paused()
            self._state = STATE_IDLE
            self.state_changed.emit(STATE_IDLE)
            return False
        path = self._active_blender_path or blender_path
        if not path:
            self.log.emit("No Blender executable is selected.", "error")
            return False
        self._begin(self._jobs, path, resume=True)
        return True

    def _begin(self, jobs: list[JobState], blender_path: str, resume: bool) -> None:
        self._jobs = jobs
        self._active_blender_path = blender_path
        with self._lock:
            self._request_mode = None
        self._current_frame = None
        self._paused_frame = None
        self._closing = False
        self._last_fraction = 0.0
        self._killed_pid = None
        self._state = STATE_RUNNING
        self.state_changed.emit(STATE_RUNNING)
        if resume:
            remaining = sum(1 for job in jobs if job.status == "pending")
            self.log.emit(f"Resuming queue: {remaining} file{'s' if remaining != 1 else ''} left.", "info")
        else:
            self.log.emit(f"Queue started: {len(jobs)} file{'s' if len(jobs) != 1 else ''}.", "info")
        self._thread = threading.Thread(target=self._worker, args=(jobs,), name="rnm-render-worker", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------- pause/stop
    def pause(self) -> bool:
        if self._state != STATE_RUNNING:
            return False
        with self._lock:
            if self._request_mode == "pause":
                # Already pausing (for example while a partial video encodes).
                return True
            if self._request_mode == "stop":
                return False
            self._request_mode = "pause"
        self._kill_active()
        return True

    def stop(self) -> bool:
        if self._state == STATE_PAUSED:
            self._join_old_thread()
            # A Pause already encoded partial videos. Stop removes the temporary
            # frames only when those partial videos are confirmed on disk.
            for job in self._jobs:
                if job.status != "pending" or not self._is_video_plan(job.plan):
                    continue
                job_dir = self._job_dir(job)
                if not job_dir or not os.path.isdir(job_dir):
                    continue
                if job.partials_ok:
                    self._remove_job_dir(job)
                else:
                    self._log_temp_kept(job)
            self._clear_paused()
            self._jobs = []
            self._paused_frame = None
            self._state = STATE_IDLE
            self.log.emit("Stopped.", "muted")
            self.progress_changed.emit(self._last_fraction, None)
            self.state_changed.emit(STATE_IDLE)
            return True
        if self._state != STATE_RUNNING:
            return False
        with self._lock:
            if self._request_mode == "stop":
                # Stop is already ending the queue (possibly encoding partials).
                return True
            self._request_mode = "stop"
        self._kill_active()
        return True

    def shutdown_on_close(self) -> None:
        """Kill any active Blender process. Never starts a shutdown."""

        self._closing = True
        if self._state == STATE_RUNNING:
            with self._lock:
                self._request_mode = "stop"
            self._kill_active()
            thread = self._thread
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=2.0)

    def _kill_active(self) -> None:
        with self._lock:
            proc = self._proc
            if proc is not None:
                self._killed_pid = proc.pid
        if proc is not None:
            kill_process_tree(proc)

    def _get_request(self) -> str | None:
        with self._lock:
            return self._request_mode

    # ------------------------------------------------------------- worker
    def _worker(self, jobs: list[JobState]) -> None:
        count = max(1, len(jobs))
        try:
            for index, job in enumerate(jobs):
                if job.status in ("done", "failed"):
                    continue
                request = self._get_request()
                if request == "stop":
                    self._worker_stopped(jobs, None)
                    return
                if request == "pause":
                    self._worker_paused(jobs, None)
                    return

                job.status = "running"
                job.error = None
                self._current_frame = None
                self.row_state_changed.emit(job.item.id, "running", "")
                self._emit_progress(index, job, count, None)

                result = self._run_job(job, index, count)

                if result == "done" and self._is_video_plan(job.plan):
                    outcome = self._encode_full_video(job)
                    if outcome == "stopped":
                        job.status = "pending"
                        job.error = None
                        self.row_state_changed.emit(job.item.id, "", "")
                        if not self._closing:
                            self.log.emit("Stop requested. Encoding finished frames to a partial video…", "muted")
                            self._stop_video_cleanup(job)
                        self._worker_stopped(jobs, job)
                        return
                    if outcome == "paused":
                        result = "paused"
                    else:
                        result = "failed" if outcome == "failed" else "done"

                if result == "done":
                    job.status = "done"
                    job.partials_ok = False
                    self.row_state_changed.emit(job.item.id, "done", "")
                    self.log.emit(f"Finished: {job.item.display_name}", "success")
                    self._last_fraction = min(1.0, (index + 1) / count)
                    self.progress_changed.emit(self._last_fraction, None)
                    self.file_finished.emit(job.item.id)
                elif result == "failed":
                    job.status = "failed"
                    job.partials_ok = False
                    message = job.error or "Unknown error"
                    self.row_state_changed.emit(job.item.id, "failed", message)
                    self.log.emit(f"Failed: {job.item.display_name}: {message}", "error")
                    if self._is_video_plan(job.plan):
                        self._log_temp_kept(job)
                    self._last_fraction = min(1.0, (index + 1) / count)
                    self.progress_changed.emit(self._last_fraction, None)
                    self.file_finished.emit(job.item.id)
                elif result == "paused":
                    job.status = "pending"
                    job.error = None
                    job.partials_ok = False
                    self.row_state_changed.emit(job.item.id, "", "")
                    if self._is_video_plan(job.plan) and self._job_dir(job):
                        partials = self._encode_partials(job, for_stop=False)
                        job.partials_ok = partials[1]
                        if self._get_request() == "stop":
                            job.status = "pending"
                            self.row_state_changed.emit(job.item.id, "", "")
                            if not self._closing:
                                self._stop_video_cleanup(job, partials)
                            self._worker_stopped(jobs, job)
                            return
                        if not partials[1]:
                            self._log_temp_kept(job)
                    self._worker_paused(jobs, self._current_frame)
                    return
                elif result == "stopped":
                    job.status = "pending"
                    job.error = None
                    job.partials_ok = False
                    self.row_state_changed.emit(job.item.id, "", "")
                    if self._is_video_plan(job.plan) and self._job_dir(job) and not self._closing:
                        self.log.emit("Stop requested. Encoding finished frames to a partial video…", "muted")
                        self._stop_video_cleanup(job)
                    self._worker_stopped(jobs, job)
                    return

            if self._get_request() == "stop":
                self._worker_stopped(jobs, None)
                return
            self._worker_finished(jobs)
        except Exception as exc:  # never leave the UI stuck in "running"
            self.log.emit(f"Internal error in render worker: {exc}", "error")
            self._worker_stopped(jobs, None)

    # -------------------------------------------------------------- video
    @staticmethod
    def _is_video_plan(plan: dict | None) -> bool:
        return isinstance(plan, dict) and bool(plan.get("video"))

    @staticmethod
    def _job_dir(job: JobState) -> str | None:
        plan = job.plan if isinstance(job.plan, dict) else None
        if not plan or not plan.get("video"):
            return None
        job_dir = plan.get("job_dir")
        return str(job_dir) if isinstance(job_dir, str) and job_dir else None

    def _encode_full_video(self, job: JobState) -> str:
        """Encode every range's complete video. Returns done, failed or stopped."""

        plan = job.plan or {}
        segments = plan.get("segments") or []
        if not segments:
            job.error = "The render plan has no video segments."
            return "failed"
        for segment in segments:
            if self._get_request() == "stop":
                return "stopped"
            try:
                seg_index = int(segment.get("index", 0))
                count = int(segment.get("count", 0))
            except (TypeError, ValueError):
                job.error = "The render plan has an invalid video segment."
                return "failed"
            indices = [i for i in range(count) if (seg_index, i) in job.completed]
            if count <= 0 or len(indices) != count:
                job.error = "Not all frames are confirmed for video encoding."
                return "failed"
            target = segment.get("final_output") or segment.get("output_path")
            if not target:
                job.error = "The render plan has no video output path."
                return "failed"
            target = str(target)
            frames = [intermediate_frame_path(segment, i) for i in indices]
            basename = os.path.basename(target)
            self.log.emit(
                "Encoding video: {} ({} frame{})".format(basename, count, "" if count == 1 else "s"),
                "command",
            )
            status, message = self._run_encode(job, segment, frames, target, full=True)
            if status == "stopped":
                return "stopped"
            if status == "paused":
                return "paused"
            if status != "ok":
                job.error = f"Video encode failed for {basename}: {message or 'unknown error'}"
                return "failed"
            self.log.emit(f"Video written: {target}", "success")

        # All complete videos are confirmed. Only now remove partials and frames.
        for segment in segments:
            self._remove_partial_video(segment.get("partial_output"))
        self._remove_job_dir(job)
        return "done"

    def _encode_partials(self, job: JobState, for_stop: bool) -> tuple[bool, bool]:
        """Encode confirmed frames to each range's _partial video.

        Returns (any segment had confirmed frames, all partial encodes succeeded).
        """

        plan = job.plan or {}
        segments = plan.get("segments") or []
        any_frames = False
        all_ok = True
        for segment in segments:
            try:
                seg_index = int(segment.get("index", 0))
                count = int(segment.get("count", 0))
            except (TypeError, ValueError):
                all_ok = False
                continue
            indices = [i for i in range(count) if (seg_index, i) in job.completed]
            if not indices:
                continue
            any_frames = True
            target = segment.get("partial_output")
            basename = os.path.basename(str(target)) if target else "partial video"
            if not target:
                all_ok = False
                self.log.emit(f"Partial video encode failed for {basename}: no partial path in the render plan.", "error")
                continue
            target = str(target)
            frames = [intermediate_frame_path(segment, i) for i in indices]
            self.log.emit(
                "Encoding partial video: {} ({} of {} frame{})".format(
                    basename, len(indices), count, "" if count == 1 else "s"
                ),
                "command",
            )
            status, message = self._run_encode(job, segment, frames, target, full=False)
            if status == "ok":
                self.log.emit(f"Partial video written: {target}", "success")
                continue
            all_ok = False
            if status == "stopped":
                self.log.emit(f"Partial video encode was stopped: {basename}", "error")
                break
            self.log.emit(f"Partial video encode failed for {basename}: {message or 'unknown error'}", "error")
        return any_frames, all_ok

    def _stop_video_cleanup(self, job: JobState, partials: tuple[bool, bool] | None = None) -> None:
        if partials is None:
            partials = self._encode_partials(job, for_stop=True)
        _any_frames, all_ok = partials
        if all_ok:
            self._remove_job_dir(job)
        else:
            self._log_temp_kept(job)

    def _run_encode(
        self,
        job: JobState,
        segment: dict,
        frames: list[str],
        target: str,
        full: bool,
    ) -> tuple[str, str | None]:
        """Run one encoder process. Returns (ok|failed|stopped, error message)."""

        if self._closing:
            return "stopped", None
        for path in frames:
            if not os.path.isfile(path) or os.path.getsize(path) <= 0:
                return "failed", f"Intermediate frame is missing: {path}"
        plan = job.plan or {}
        spec = build_encode_spec(plan, segment, frames, target)
        audio_wav = spec.get("audio")
        if str(spec.get("audio_codec") or "NONE") != "NONE":
            if not audio_wav or not os.path.isfile(str(audio_wav)) or os.path.getsize(str(audio_wav)) <= 0:
                return "failed", f"Mixed-down audio file is missing: {audio_wav or '(none)'}"
        argv = build_encode_invocation(self._active_blender_path or "blender", spec)
        try:
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            if os.path.exists(target):
                os.remove(target)
        except OSError as exc:
            return "failed", f"Cannot overwrite video {target}: {exc}"
        try:
            proc = subprocess.Popen(argv, env=clean_env_for_blender(), **spawn_kwargs())
        except OSError as exc:
            return "failed", f"Could not start Blender encoder: {exc}"
        kill_now = False
        with self._lock:
            self._proc = proc
            if full and self._request_mode == "stop":
                self._killed_pid = proc.pid
                kill_now = True
        if kill_now:
            kill_process_tree(proc)

        tail: deque[str] = deque(maxlen=100)
        error_line: str | None = None
        encoded_path: object = None
        encoded_seen = False
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                clean = raw.rstrip("\r\n").rsplit("\r", 1)[-1].strip()
                if not clean:
                    continue
                if clean.startswith("RNM_"):
                    marker, _, rest = clean.partition(" ")
                    try:
                        payload = json.loads(rest) if rest else {}
                    except ValueError:
                        tail.append(clean)
                        continue
                    if marker == "RNM_ENCODED":
                        encoded_seen = True
                        encoded_path = payload.get("path")
                    elif marker == "RNM_ERROR":
                        error_line = str(payload.get("message") or error_line or "Video encoding failed")
                        tail.append(clean)
                    continue
                tail.append(clean)
            returncode = proc.wait()
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                killed = self._killed_pid == proc.pid
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass

        output_ok = (
            encoded_seen
            and returncode == 0
            and os.path.isfile(target)
            and os.path.getsize(target) > 0
        )
        if output_ok:
            if encoded_path and os.path.abspath(str(encoded_path)) != os.path.abspath(target):
                return "failed", f"Encoder reported an unexpected path: {encoded_path}"
            return "ok", None
        # A failed or interrupted Blender encode may leave a small broken file.
        # Remove it so it can never be mistaken for a finished video.
        try:
            if os.path.exists(target):
                os.remove(target)
        except OSError:
            pass
        if killed and self._get_request() == "stop":
            return "stopped", None
        if killed and self._get_request() == "pause":
            return "paused", None
        self._log_failure_tail(tail)
        if returncode == 0 and not encoded_seen:
            return "failed", error_line or "Blender encoder finished without reporting the video."
        if returncode == 0 and encoded_seen:
            return "failed", error_line or f"Blender encoder did not leave a usable video at: {target}"
        return "failed", error_line or self._message_from_tail(tail, returncode)

    def _remove_partial_video(self, path: object) -> None:
        if not isinstance(path, str) or not path:
            return
        try:
            if os.path.exists(path):
                os.remove(path)
                self.log.emit(f"Removed partial video: {path}", "muted")
        except OSError as exc:
            self.log.emit(f"Could not remove partial video {path}: {exc}", "warning")

    def _remove_job_dir(self, job: JobState) -> None:
        job_dir = self._job_dir(job)
        if not job_dir:
            return
        norm = os.path.normpath(job_dir)
        if not os.path.basename(norm).startswith(".rnm-"):
            self.log.emit(f"Temporary frames kept at: {norm}", "warning")
            return
        if not os.path.isdir(norm) or os.path.islink(norm):
            return
        try:
            shutil.rmtree(norm)
            self.log.emit(f"Removed temporary frames: {norm}", "muted")
        except OSError as exc:
            self.log.emit(f"Could not remove temporary frames at {norm}: {exc}", "warning")
            self.log.emit(f"Temporary frames kept at: {norm}", "warning")

    def _log_temp_kept(self, job: JobState) -> None:
        job_dir = self._job_dir(job)
        if job_dir and os.path.isdir(job_dir):
            self.log.emit(f"Temporary frames kept at: {job_dir}", "warning")

    def _worker_paused(self, jobs: list[JobState], frame: int | None) -> None:
        for job in jobs:
            if job.status == "running":
                job.status = "pending"
        self._paused_frame = frame
        try:
            self._save_paused(jobs, frame)
        except OSError as exc:
            self.log.emit(f"Could not save paused state: {exc}", "error")
        self.progress_changed.emit(self._last_fraction, frame)
        if frame is not None:
            self.log.emit(f"Paused at frame {frame}. Resume will render that frame again.", "warning")
        else:
            self.log.emit("Paused.", "warning")
        self._state = STATE_PAUSED
        self.state_changed.emit(STATE_PAUSED)

    def _worker_stopped(self, jobs: list[JobState], _active_job: JobState | None) -> None:
        for job in jobs:
            if job.status == "running":
                job.status = "pending"
        if not self._closing:
            self._clear_paused()
        self._jobs = []
        self._paused_frame = None
        with self._lock:
            self._request_mode = None
        self.progress_changed.emit(self._last_fraction, None)
        self.log.emit("Stopped.", "muted")
        self._state = STATE_IDLE
        self.state_changed.emit(STATE_IDLE)

    def _worker_finished(self, jobs: list[JobState]) -> None:
        done = sum(1 for job in jobs if job.status == "done")
        failed = sum(1 for job in jobs if job.status == "failed")
        all_ok = failed == 0 and done == len(jobs)
        self._clear_paused()
        self._jobs = []
        self._paused_frame = None
        with self._lock:
            self._request_mode = None
        self._last_fraction = 1.0
        self.progress_changed.emit(1.0, None)
        if failed:
            self.log.emit(f"Queue finished: {done} done, {failed} failed.", "warning")
        else:
            self.log.emit(f"Queue finished: {done} file{'s' if done != 1 else ''} done.", "success")
        self._state = STATE_IDLE
        self.state_changed.emit(STATE_IDLE)
        self.queue_finished.emit(all_ok)

    # ------------------------------------------------------------- one job
    def _emit_progress(self, index: int, job: JobState, count: int, frame: int | None) -> None:
        keys = expected_keys(job.plan)
        within = (len(keys & job.completed) / len(keys)) if keys else 0.0
        fraction = min(1.0, (index + min(1.0, within)) / max(1, count))
        self._last_fraction = fraction
        self.progress_changed.emit(fraction, frame)

    def _log_plan(self, job: JobState, plan: dict) -> None:
        segments = plan.get("segments") or []
        total = sum(int(segment.get("count", 0)) for segment in segments)
        kind = "video" if plan.get("video") else str(plan.get("format") or "image")
        self.log.emit(
            f"{job.item.display_name}: {total} frame{'s' if total != 1 else ''}, {kind} output.",
            "info",
        )
        intermediate = plan.get("intermediate")
        if plan.get("video") and isinstance(intermediate, dict):
            label = "16-bit float OpenEXR" if intermediate.get("format") == "OPEN_EXR" else "16-bit PNG"
            self.log.emit(f"  Intermediate frames: {label}", "muted")
        single = len(segments) == 1
        for position, segment in enumerate(segments, start=1):
            label = "Range" if single else f"Range {position}/{len(segments)}"
            self.log.emit(
                "  {}: start {}, end {}, step {} ({} frame{}) → {}".format(
                    label,
                    segment.get("start"),
                    segment.get("end"),
                    segment.get("step"),
                    segment.get("count"),
                    "" if int(segment.get("count", 0)) == 1 else "s",
                    segment.get("output_path"),
                ),
                "muted",
            )

    def _run_job(self, job: JobState, index: int, count: int) -> str:
        # Runs the helper in Blender for one file.
        try:
            spec = build_helper_spec(job.item, job.job_id, job.completed)
        except ValueError as exc:
            job.error = str(exc)
            return "failed"
        argv = build_helper_invocation(
            self._active_blender_path or "blender",
            job.item.path,
            helper_script_path(),
            spec,
        )
        env = clean_env_for_blender()
        self.log.emit(f"Run: {os.path.basename(job.item.path)} in Blender", "command")
        try:
            proc = subprocess.Popen(argv, env=env, **spawn_kwargs())
        except OSError as exc:
            job.error = f"Could not start Blender: {exc}"
            return "failed"

        kill_now = False
        with self._lock:
            self._proc = proc
            if self._request_mode == "stop":
                # Stop/close raced with process start: kill it immediately.
                self._killed_pid = proc.pid
                kill_now = True
        if kill_now:
            kill_process_tree(proc)
        tail: deque[str] = deque(maxlen=80)
        error_line: str | None = None
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                clean = raw.rstrip("\r\n").rsplit("\r", 1)[-1].strip()
                if not clean:
                    continue
                if clean.startswith("RNM_"):
                    marker, _, rest = clean.partition(" ")
                    try:
                        payload = json.loads(rest) if rest else {}
                    except ValueError:
                        tail.append(clean)
                        continue
                    if marker == "RNM_PLAN":
                        job.plan = payload
                        self._log_plan(job, payload)
                        self._emit_progress(index, job, count, None)
                    elif marker == "RNM_FRAME_START":
                        frame = payload.get("frame")
                        self._current_frame = int(frame) if isinstance(frame, int) else None
                        self._emit_progress(index, job, count, self._current_frame)
                    elif marker == "RNM_FRAME":
                        if payload.get("written", True):
                            try:
                                job.completed.add((int(payload["segment"]), int(payload["index"])))
                            except (KeyError, TypeError, ValueError):
                                pass
                        frame = payload.get("frame")
                        self._current_frame = int(frame) if isinstance(frame, int) else None
                        self._emit_progress(index, job, count, self._current_frame)
                    elif marker == "RNM_ERROR":
                        error_line = str(payload.get("message") or error_line or "")
                        tail.append(clean)
                    continue
                tail.append(clean)
            returncode = proc.wait()
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass

        request = self._get_request()
        keys = expected_keys(job.plan)
        complete = job.plan is not None and keys.issubset(job.completed)

        if request == "stop":
            return "stopped"
        if returncode == 0 and complete:
            return "done"
        if request == "pause":
            return "paused"

        if returncode == 0:
            if job.plan is None:
                job.error = "Blender finished without reporting a render plan."
            elif not complete:
                missing = len(keys - job.completed)
                job.error = f"Blender exited without writing {missing} frame{'s' if missing != 1 else ''}."
            else:
                job.error = "Blender did not finish the file."
        else:
            job.error = error_line or self._message_from_tail(tail, returncode)
        self._log_failure_tail(tail)
        return "failed"

    @staticmethod
    def _message_from_tail(tail: deque[str], returncode: int) -> str:
        for line in reversed(tail):
            low = line.lower()
            if any(token in low for token in ("error", "exception", "traceback")):
                return line.strip()[:400]
        for line in reversed(tail):
            if line.strip():
                return line.strip()[:400]
        return f"Blender exited with code {returncode}"

    def _log_failure_tail(self, tail: deque[str]) -> None:
        lines = [line.strip()[:300] for line in tail if line.strip() and not line.lstrip().startswith("RNM_FRAME")]
        for line in lines[-10:]:
            low = line.lower()
            level = "error" if any(token in low for token in ("error", "exception", "traceback", "rnm_fatal")) else "muted"
            self.log.emit("  " + line, level)
