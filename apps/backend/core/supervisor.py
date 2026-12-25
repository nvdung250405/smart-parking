"""Single cv_worker subprocess supervisor and Heartbeat Watchdog."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from .config import REPO_ROOT, AppSettings
from .db import DatabaseManager
from .event_bus import EventBus
from .frame_buffer import FrameBuffer
from .time_utils import compute_duration_sec, utc_now_iso

ExecutionProviderOrNone = Literal["CUDA", "OPENVINO", "CPU", "NONE"]
WorkerStatus = Literal["READY", "NO_CAMERAS", "DEGRADED"]


@dataclass
class _CameraRuntimeMetrics:
    fps: float = 0.0
    inference_ms: float = 0.0
    last_heartbeat_mono: float | None = None


class WorkerSupervisor:
    """Owns the single cv_worker subprocess lifecycle and offline watchdog."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        settings: AppSettings,
        frame_buffer: FrameBuffer,
        event_bus: EventBus,
        logger: logging.Logger,
        worker_command_factory: Callable[[dict[str, str]], list[str]] | None = None,
        max_restarts_per_minute: int = 3,
        backoff_schedule_sec: tuple[float, ...] = (1.0, 2.0, 4.0),
        watchdog_interval_sec: float = 1.0,
    ) -> None:
        self._db = db
        self._settings = settings
        self._frame_buffer = frame_buffer
        self._event_bus = event_bus
        self._logger = logger
        self._worker_command_factory = worker_command_factory
        self._max_restarts_per_minute = max(1, max_restarts_per_minute)
        self._backoff_schedule_sec = backoff_schedule_sec or (1.0,)
        self._watchdog_interval_sec = max(0.05, watchdog_interval_sec)

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._worker_id: str | None = None
        self._worker_rss_mb: float | None = None
        self._worker_started_mono: float | None = None
        self._worker_last_heartbeat_mono: float | None = None
        self._execution_provider: ExecutionProviderOrNone = "NONE"
        self._camera_metrics: dict[str, _CameraRuntimeMetrics] = {}
        self._restart_timestamps: deque[float] = deque()
        self._next_restart_allowed_mono: float = 0.0
        self._pending_restart = False
        self._degraded = False
        self._stopping = False
        self._stop_event = threading.Event()
        self._watchdog_thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the background watchdog thread and reconcile worker state."""
        with self._lock:
            self._stopping = False
            self._stop_event.clear()
            if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
                self._watchdog_thread = threading.Thread(
                    target=self._watchdog_loop,
                    name="worker-watchdog",
                    daemon=True,
                )
                self._watchdog_thread.start()
        self.ensure_worker_state()

    def _watchdog_loop(self) -> None:
        while not self._stop_event.wait(self._watchdog_interval_sec):
            try:
                self.run_watchdog_tick()
            except Exception as exc:
                self._logger.error("Watchdog tick failed type=%s", type(exc).__name__, exc_info=exc)

    def _count_active_cameras(self) -> int:
        if not self._db.db_path.is_file():
            return 0
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM cameras WHERE deleted_at IS NULL AND enabled = 1"
            ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    def _get_offline_timeout_sec(self) -> float:
        if not self._db.db_path.is_file():
            return 10.0
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT camera_offline_timeout_sec FROM system_settings WHERE id = 1"
            ).fetchone()
        return float(row["camera_offline_timeout_sec"]) if row is not None else 10.0

    def _build_worker_env(self, worker_id: str) -> dict[str, str]:
        env = dict(os.environ)
        raw_host = self._settings.host.strip()
        # Map wildcard bind host to loopback URL for worker callbacks (not a socket bind).
        if raw_host.lower() in ("0.0.0.0", "::", "[::]", "*", ""):  # nosec B104
            worker_backend_host = "127.0.0.1"
        elif ":" in raw_host and not (raw_host.startswith("[") and raw_host.endswith("]")):
            worker_backend_host = f"[{raw_host}]"
        else:
            worker_backend_host = raw_host
        env["APP_BACKEND_URL"] = f"http://{worker_backend_host}:{self._settings.port}"
        env["APP_WORKER_TOKEN"] = self._settings.worker_token
        env["APP_WORKER_ID"] = worker_id
        env["APP_PARENT_PID"] = str(os.getpid())
        return env

    def _spawn_worker_locked(self, now_mono: float, *, is_restart: bool) -> bool:
        if self._stopping or not self._settings.worker_spawn_enabled:
            return False

        cutoff = now_mono - 60.0
        while self._restart_timestamps and self._restart_timestamps[0] < cutoff:
            self._restart_timestamps.popleft()

        if is_restart:
            if len(self._restart_timestamps) >= self._max_restarts_per_minute:
                was_degraded = self._degraded
                self._degraded = True
                self._pending_restart = True
                if not was_degraded:
                    self._logger.warning(
                        "Worker restart limit reached (%d/min); "
                        "staying DEGRADED until window expires",
                        self._max_restarts_per_minute,
                    )
                return False
            if now_mono < self._next_restart_allowed_mono:
                return False

        worker_id = f"wrk-{uuid4().hex[:8]}"
        env = self._build_worker_env(worker_id)
        if self._worker_command_factory is not None:
            cmd = self._worker_command_factory(env)
        else:
            cmd = [sys.executable, "-m", "apps.cv_worker.worker"]

        try:
            proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), env=env)
        except OSError as exc:
            self._logger.error(
                "Failed to spawn cv_worker type=%s error=%s",
                type(exc).__name__,
                exc,
            )
            self._degraded = True
            return False

        self._proc = proc
        self._worker_id = worker_id
        self._worker_started_mono = now_mono
        self._worker_last_heartbeat_mono = None
        self._degraded = False
        self._pending_restart = False
        if is_restart:
            self._restart_timestamps.append(now_mono)
            idx = min(len(self._restart_timestamps) - 1, len(self._backoff_schedule_sec) - 1)
            self._next_restart_allowed_mono = now_mono + self._backoff_schedule_sec[idx]
        else:
            self._next_restart_allowed_mono = now_mono + self._backoff_schedule_sec[0]
        self._logger.info("Spawned cv_worker pid=%s worker_id=%s", self._proc.pid, worker_id)
        return True

    def _stop_worker_process(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._worker_id = None
            self._worker_rss_mb = None
            self._worker_started_mono = None
            self._worker_last_heartbeat_mono = None
            self._execution_provider = "NONE"

        if proc is None or proc.poll() is not None:
            return

        proc.terminate()
        try:
            proc.wait(timeout=2.0)
            return
        except subprocess.TimeoutExpired:
            pass
        proc.kill()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass

    def ensure_worker_state(self, now_mono: float | None = None) -> None:
        """Start the single worker when active cameras exist, or stop when none remain."""
        current_mono = time.monotonic() if now_mono is None else now_mono
        active_cameras = self._count_active_cameras()
        if active_cameras == 0:
            self._stop_worker_process()
            with self._lock:
                self._pending_restart = False
                self._degraded = False
            return

        with self._lock:
            alive = self._proc is not None and self._proc.poll() is None
            if not alive and self._settings.worker_spawn_enabled and not self._stopping:
                self._spawn_worker_locked(current_mono, is_restart=bool(self._restart_timestamps))

    def record_worker_heartbeat(self, now_mono: float | None = None) -> None:
        current_mono = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            self._worker_last_heartbeat_mono = current_mono

    def record_camera_heartbeat(
        self,
        camera_id: str,
        *,
        fps: float,
        inference_ms: float,
        provider: str,
        worker_rss_mb: float,
        now_mono: float | None = None,
    ) -> None:
        current_mono = time.monotonic() if now_mono is None else now_mono
        valid_provider: ExecutionProviderOrNone
        if provider == "CUDA":
            valid_provider = "CUDA"
        elif provider == "OPENVINO":
            valid_provider = "OPENVINO"
        elif provider == "CPU":
            valid_provider = "CPU"
        else:
            valid_provider = "NONE"
        with self._lock:
            self._worker_last_heartbeat_mono = current_mono
            self._execution_provider = valid_provider
            self._worker_rss_mb = float(worker_rss_mb)
            self._camera_metrics[camera_id] = _CameraRuntimeMetrics(
                fps=float(fps),
                inference_ms=float(inference_ms),
                last_heartbeat_mono=current_mono,
            )
            self._degraded = False

    def get_camera_metrics(self, camera_id: str) -> tuple[float, float]:
        with self._lock:
            metrics = self._camera_metrics.get(camera_id)
            if metrics is None:
                return (0.0, 0.0)
            return (metrics.fps, metrics.inference_ms)

    def get_runtime_snapshot(self, now_mono: float | None = None) -> dict[str, Any]:
        current_mono = time.monotonic() if now_mono is None else now_mono
        timeout_sec = self._get_offline_timeout_sec()
        with self._lock:
            pid = self._proc.pid if (self._proc is not None and self._proc.poll() is None) else None
            has_recent_heartbeat = any(
                metrics.last_heartbeat_mono is not None
                and current_mono - metrics.last_heartbeat_mono <= timeout_sec
                for metrics in self._camera_metrics.values()
            )
            rss_mb = self._worker_rss_mb if (pid is not None or has_recent_heartbeat) else None
            return {
                "worker_pid": pid,
                "worker_rss_mb": rss_mb,
                "execution_provider": self._execution_provider,
            }

    def get_worker_status(self, active_cameras: int, now_mono: float | None = None) -> WorkerStatus:
        """Compute READY / NO_CAMERAS / DEGRADED for health probes."""
        if active_cameras == 0:
            return "NO_CAMERAS"

        current_mono = time.monotonic() if now_mono is None else now_mono
        timeout_sec = self._get_offline_timeout_sec()
        with self._lock:
            if self._degraded:
                return "DEGRADED"
            if self._proc is not None and self._proc.poll() is None:
                return "READY"
            for metrics in self._camera_metrics.values():
                if (
                    metrics.last_heartbeat_mono is not None
                    and current_mono - metrics.last_heartbeat_mono <= timeout_sec
                ):
                    return "READY"
            return "DEGRADED"

    def run_watchdog_tick(
        self,
        now_mono: float | None = None,
        now_utc: str | None = None,
    ) -> dict[str, Any]:
        """Detect dead worker or stale heartbeats, transition OFFLINE/UNKNOWN, and restart."""
        current_mono = time.monotonic() if now_mono is None else now_mono
        current_utc = utc_now_iso() if now_utc is None else now_utc
        timeout_sec = self._get_offline_timeout_sec()

        worker_died = False
        worker_hung = False
        dead_pid: int | None = None
        with self._lock:
            if self._proc is not None and self._proc.poll() is not None:
                worker_died = True
                dead_pid = self._proc.pid
                self._proc = None
                self._worker_id = None
                self._worker_rss_mb = None
                self._worker_started_mono = None
                self._worker_last_heartbeat_mono = None
                self._execution_provider = "NONE"

        if not self._db.db_path.is_file():
            return {"worker_died": worker_died, "cameras_offlined": [], "restarted": False}

        with self._db.connection() as conn:
            active_rows = conn.execute(
                """
                SELECT
                    c.camera_id,
                    c.lot_id,
                    c.connectivity,
                    c.last_frame_at,
                    EXISTS (
                        SELECT 1
                        FROM zones AS z
                        INNER JOIN slot_states AS ss ON ss.zone_id = z.zone_id
                        WHERE z.camera_id = c.camera_id
                          AND z.deleted_at IS NULL
                          AND z.zone_type = 'PARKING_SLOT'
                          AND ss.status != 'UNKNOWN'
                    ) AS has_non_unknown_slots,
                    EXISTS (
                        SELECT 1
                        FROM violations AS v
                        WHERE v.camera_id = c.camera_id
                          AND v.ended_at IS NULL
                    ) AS has_open_violations
                FROM cameras AS c
                WHERE c.deleted_at IS NULL AND c.enabled = 1
                """
            ).fetchall()

        if not worker_died and len(active_rows) > 0:
            hung_pid: int | None = None
            with self._lock:
                if self._proc is not None and self._proc.poll() is None:
                    last_hb = (
                        self._worker_last_heartbeat_mono
                        if self._worker_last_heartbeat_mono is not None
                        else self._worker_started_mono
                    )
                    if last_hb is not None and (current_mono - last_hb) > max(timeout_sec, 10.0):
                        hung_pid = self._proc.pid
            if hung_pid is not None:
                self._logger.warning(
                    "cv_worker pid=%s hung (no heartbeat within %.1fs); terminating",
                    hung_pid,
                    max(timeout_sec, 10.0),
                )
                self._stop_worker_process()
                worker_died = True
                worker_hung = True
                dead_pid = hung_pid
                with self._lock:
                    self._pending_restart = True

        cameras_to_offline: list[tuple[str, str, str, str | None]] = []
        with self._lock:
            for row in active_rows:
                camera_id = str(row["camera_id"])
                lot_id = str(row["lot_id"])
                connectivity = str(row["connectivity"])
                last_frame_at = row["last_frame_at"]
                metrics = self._camera_metrics.get(camera_id)

                if worker_died:
                    if (
                        connectivity == "ONLINE"
                        or bool(row["has_non_unknown_slots"])
                        or bool(row["has_open_violations"])
                    ):
                        cameras_to_offline.append((camera_id, lot_id, connectivity, last_frame_at))
                    continue

                if metrics is not None and metrics.last_heartbeat_mono is not None:
                    if (
                        connectivity == "ONLINE"
                        and current_mono - metrics.last_heartbeat_mono > timeout_sec
                    ):
                        cameras_to_offline.append((camera_id, lot_id, connectivity, last_frame_at))
                elif connectivity == "ONLINE":
                    # Seed baseline monotonic timestamp for cameras marked ONLINE externally.
                    self._camera_metrics[camera_id] = _CameraRuntimeMetrics(
                        last_heartbeat_mono=current_mono
                    )

        offlined_ids: list[str] = []
        pending_sse: list[tuple[str, dict[str, Any], str, str]] = []

        if cameras_to_offline or worker_died:
            with self._db.write_transaction() as conn:
                if worker_died:
                    restart_msg = (
                        f"cv_worker hung (no heartbeat); restarted (pid={dead_pid})"
                        if worker_hung
                        else f"cv_worker exited unexpectedly (pid={dead_pid})"
                    )
                    conn.execute(
                        """
                        INSERT INTO camera_status_logs (
                            camera_id, event_type, previous_connectivity,
                            new_connectivity, message, occurred_at
                        ) VALUES (NULL, 'WORKER_RESTART', NULL, NULL, ?, ?)
                        """,
                        (restart_msg, current_utc),
                    )

                for camera_id, lot_id, prev_conn, last_frame_at in cameras_to_offline:
                    offlined_ids.append(camera_id)
                    conn.execute(
                        """
                        UPDATE cameras
                        SET connectivity = 'OFFLINE',
                            updated_at = ?
                        WHERE camera_id = ? AND deleted_at IS NULL
                        """,
                        (current_utc, camera_id),
                    )

                    slot_rows = conn.execute(
                        """
                        SELECT z.zone_id
                        FROM zones AS z
                        WHERE z.camera_id = ?
                          AND z.deleted_at IS NULL
                          AND z.zone_type = 'PARKING_SLOT'
                        """,
                        (camera_id,),
                    ).fetchall()
                    if slot_rows:
                        conn.execute(
                            """
                            UPDATE slot_states
                            SET status = 'UNKNOWN',
                                confidence = NULL,
                                updated_at = ?
                            WHERE zone_id IN (
                                SELECT zone_id FROM zones
                                WHERE camera_id = ?
                                  AND deleted_at IS NULL
                                  AND zone_type = 'PARKING_SLOT'
                            )
                            """,
                            (current_utc, camera_id),
                        )
                        pending_sse.append(
                            (
                                "slot_states_updated",
                                {
                                    "camera_id": camera_id,
                                    "updated_at": current_utc,
                                    "slots": [
                                        {
                                            "zone_id": str(s["zone_id"]),
                                            "status": "UNKNOWN",
                                            "confidence": None,
                                            "updated_at": current_utc,
                                        }
                                        for s in slot_rows
                                    ],
                                },
                                lot_id,
                                camera_id,
                            )
                        )

                    open_violations = conn.execute(
                        """
                        SELECT violation_id, zone_id, started_at, duration_sec
                        FROM violations
                        WHERE camera_id = ? AND ended_at IS NULL
                        """,
                        (camera_id,),
                    ).fetchall()
                    base_ended_at = last_frame_at if last_frame_at is not None else current_utc
                    for vio in open_violations:
                        ended_at = max(str(vio["started_at"]), str(base_ended_at))
                        new_duration = compute_duration_sec(
                            str(vio["started_at"]),
                            ended_at,
                            int(vio["duration_sec"]),
                        )
                        conn.execute(
                            """
                            UPDATE violations
                            SET ended_at = ?,
                                termination_reason = 'CAMERA_OFFLINE',
                                duration_sec = ?,
                                updated_at = ?
                            WHERE violation_id = ?
                            """,
                            (ended_at, new_duration, current_utc, vio["violation_id"]),
                        )
                        pending_sse.append(
                            (
                                "violation_ended",
                                {
                                    "violation_id": str(vio["violation_id"]),
                                    "camera_id": camera_id,
                                    "zone_id": vio["zone_id"],
                                    "ended_at": str(ended_at),
                                    "termination_reason": "CAMERA_OFFLINE",
                                    "duration_sec": new_duration,
                                },
                                lot_id,
                                camera_id,
                            )
                        )

                    if prev_conn == "ONLINE":
                        conn.execute(
                            """
                            INSERT INTO camera_status_logs (
                                camera_id, event_type, previous_connectivity,
                                new_connectivity, message, occurred_at
                            ) VALUES (?, 'CONNECTIVITY_CHANGE', ?, 'OFFLINE', ?, ?)
                            """,
                            (
                                camera_id,
                                prev_conn,
                                "Heartbeat lost or worker crashed; transitioned to OFFLINE",
                                current_utc,
                            ),
                        )
                        pending_sse.append(
                            (
                                "camera_connectivity_changed",
                                {
                                    "camera_id": camera_id,
                                    "previous_connectivity": prev_conn,
                                    "new_connectivity": "OFFLINE",
                                    "occurred_at": current_utc,
                                },
                                lot_id,
                                camera_id,
                            )
                        )

            for camera_id in offlined_ids:
                self._frame_buffer.clear_camera(camera_id)
                with self._lock:
                    metrics = self._camera_metrics.get(camera_id)
                    if metrics is not None:
                        metrics.last_heartbeat_mono = None
                        metrics.fps = 0.0
                        metrics.inference_ms = 0.0

            for event_name, data, lot_id, camera_id in pending_sse:
                self._event_bus.publish(event_name, data, lot_id=lot_id, camera_id=camera_id)

        restarted = False
        if len(active_rows) == 0:
            self._stop_worker_process()
            with self._lock:
                self._pending_restart = False
                self._degraded = False
        elif self._settings.worker_spawn_enabled and not self._stopping:
            with self._lock:
                if worker_died:
                    self._pending_restart = True
                if self._proc is None:
                    if self._pending_restart:
                        restarted = self._spawn_worker_locked(current_mono, is_restart=True)
                    elif not self._degraded:
                        restarted = self._spawn_worker_locked(current_mono, is_restart=False)

        return {
            "worker_died": worker_died,
            "cameras_offlined": offlined_ids,
            "restarted": restarted,
        }

    def shutdown(self) -> None:
        """Stop watchdog thread and terminate any managed cv_worker process."""
        with self._lock:
            self._stopping = True
            self._stop_event.set()
            thread = self._watchdog_thread
            self._watchdog_thread = None

        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        self._event_bus.close_all()
        self._frame_buffer.close_all()
        self._stop_worker_process()
