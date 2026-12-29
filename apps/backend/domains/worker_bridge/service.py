"""Transactional ingestion of worker event batches and config synchronization."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from typing import Any

from ...core.db import DatabaseManager
from ...core.errors import AppError
from ...core.event_bus import EventBus
from ...core.frame_buffer import FrameBuffer
from ...core.snapshot_storage import SnapshotStorage, validate_and_decode_jpeg
from ...core.supervisor import WorkerSupervisor
from ...core.time_utils import utc_now_iso
from .event_handlers import BatchEventContext, BatchTxEffects, dispatch_worker_event
from .schemas import ViolationOpenedEvent, WorkerEventBatchRequest

_MAX_SEEN_BATCH_IDS = 2048


class WorkerBridgeService:
    def __init__(
        self,
        *,
        db: DatabaseManager,
        frame_buffer: FrameBuffer,
        event_bus: EventBus,
        snapshot_storage: SnapshotStorage,
        supervisor: WorkerSupervisor,
        logger: logging.Logger,
    ) -> None:
        self._db = db
        self._frame_buffer = frame_buffer
        self._event_bus = event_bus
        self._snapshot_storage = snapshot_storage
        self._supervisor = supervisor
        self._logger = logger
        self._seen_lock = threading.Lock()
        self._seen_batches: set[str] = set()
        self._seen_order: deque[str] = deque()
        self._in_flight: dict[str, threading.Event] = {}

    def _mark_batch_seen(self, batch_id: str) -> None:
        with self._seen_lock:
            if batch_id in self._seen_batches:
                return
            if len(self._seen_order) >= _MAX_SEEN_BATCH_IDS:
                oldest = self._seen_order.popleft()
                self._seen_batches.discard(oldest)
            self._seen_batches.add(batch_id)
            self._seen_order.append(batch_id)

    def _get_config_version(self) -> int:
        with self._db.connection() as conn:
            row = conn.execute("SELECT config_version FROM system_settings WHERE id = 1").fetchone()
        return int(row["config_version"]) if row is not None else 1

    def ingest_batch(self, batch: WorkerEventBatchRequest) -> dict[str, Any]:
        done_event: threading.Event | None = None
        while True:
            already_seen = False
            wait_event: threading.Event | None = None
            with self._seen_lock:
                if batch.batch_id in self._seen_batches:
                    already_seen = True
                else:
                    wait_event = self._in_flight.get(batch.batch_id)
                    if wait_event is None:
                        done_event = threading.Event()
                        self._in_flight[batch.batch_id] = done_event
                        break
            if already_seen:
                return {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_RESPONSE",
                    "batch_id": batch.batch_id,
                    "accepted": True,
                    "config_version": self._get_config_version(),
                    "stream_needed": self._frame_buffer.is_stream_needed(batch.camera_id),
                    "server_time": utc_now_iso(),
                }
            if wait_event is not None:
                wait_event.wait(timeout=10.0)

        try:
            return self._process_new_batch(batch)
        finally:
            with self._seen_lock:
                self._in_flight.pop(batch.batch_id, None)
                if done_event is not None:
                    done_event.set()

    def _process_new_batch(self, batch: WorkerEventBatchRequest) -> dict[str, Any]:
        decoded_snapshots: dict[str, bytes | AppError] = {}
        for event in batch.events:
            if isinstance(event, ViolationOpenedEvent):
                try:
                    decoded_snapshots[event.event_id] = validate_and_decode_jpeg(
                        event.snapshot.image_base64
                    )
                except AppError as exc:
                    decoded_snapshots[event.event_id] = exc

        effects = BatchTxEffects()
        quota_mb = 500
        camera_disabled = False
        lot_id = "default-lot"
        config_version = 1

        try:
            with self._db.write_transaction() as conn:
                cam = conn.execute(
                    """
                    SELECT camera_id, lot_id, name, connectivity, enabled, last_frame_at
                    FROM cameras
                    WHERE camera_id = ? AND deleted_at IS NULL
                    """,
                    (batch.camera_id,),
                ).fetchone()
                if cam is None:
                    raise AppError(
                        status_code=404,
                        error_code="NOT_FOUND",
                        message="Camera not found.",
                    )
                lot_id = str(cam["lot_id"])
                camera_name = str(cam["name"])

                settings_row = conn.execute(
                    """
                    SELECT config_version, ttl_days, snapshot_quota_mb
                    FROM system_settings
                    WHERE id = 1
                    """
                ).fetchone()
                if settings_row is None:
                    raise RuntimeError("Required system_settings row (id=1) is missing.")
                config_version = int(settings_row["config_version"])
                ttl_days = int(settings_row["ttl_days"])
                quota_mb = int(settings_row["snapshot_quota_mb"])

                if int(cam["enabled"]) == 0:
                    camera_disabled = True
                else:
                    effective_last_frame_at = (
                        batch.metrics.last_frame_at
                        if batch.metrics.last_frame_at is not None
                        else cam["last_frame_at"]
                    )
                    if batch.metrics.last_frame_at is not None:
                        conn.execute(
                            """
                            UPDATE cameras
                            SET last_heartbeat_at = ?,
                                last_frame_at = ?,
                                updated_at = ?
                            WHERE camera_id = ?
                            """,
                            (
                                batch.sent_at,
                                batch.metrics.last_frame_at,
                                batch.sent_at,
                                batch.camera_id,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE cameras
                            SET last_heartbeat_at = ?,
                                updated_at = ?
                            WHERE camera_id = ?
                            """,
                            (batch.sent_at, batch.sent_at, batch.camera_id),
                        )

                    ctx = BatchEventContext(
                        camera_id=batch.camera_id,
                        camera_name=camera_name,
                        effective_last_frame_at=(
                            str(effective_last_frame_at)
                            if effective_last_frame_at is not None
                            else None
                        ),
                        ttl_days=ttl_days,
                        decoded_snapshots=decoded_snapshots,
                        snapshot_storage=self._snapshot_storage,
                    )
                    for event in batch.events:
                        dispatch_worker_event(conn, event, ctx, effects)
        except Exception:
            for path in effects.saved_files:
                self._snapshot_storage.delete_file(path)
            raise

        if camera_disabled:
            return {
                "schema_version": 1,
                "message_type": "WORKER_EVENT_BATCH_RESPONSE",
                "batch_id": batch.batch_id,
                "accepted": True,
                "config_version": config_version,
                "stream_needed": False,
                "server_time": utc_now_iso(),
            }

        if effects.clear_frame_buffer:
            self._frame_buffer.clear_camera(batch.camera_id)

        self._supervisor.record_camera_heartbeat(
            batch.camera_id,
            fps=batch.metrics.fps,
            inference_ms=batch.metrics.inference_ms,
            provider=batch.metrics.provider,
            worker_rss_mb=batch.metrics.worker_rss_mb,
        )
        self._mark_batch_seen(batch.batch_id)

        if effects.need_quota_check:
            self._snapshot_storage.enforce_quota(self._db, quota_mb, utc_now_iso(), self._logger)

        for event_name, payload in effects.pending_sse:
            self._event_bus.publish(event_name, payload, lot_id=lot_id, camera_id=batch.camera_id)

        return {
            "schema_version": 1,
            "message_type": "WORKER_EVENT_BATCH_RESPONSE",
            "batch_id": batch.batch_id,
            "accepted": True,
            "config_version": config_version,
            "stream_needed": self._frame_buffer.is_stream_needed(batch.camera_id),
            "server_time": utc_now_iso(),
        }

    def get_worker_config(self) -> dict[str, Any]:
        with self._db.connection() as conn:
            s_row = conn.execute(
                """
                SELECT debounce_occupied_sec, debounce_empty_sec, grace_period_sec,
                       default_violation_threshold_sec, camera_offline_timeout_sec,
                       bottom_band_ratio, ttl_days, worker_max_fps, config_version
                FROM system_settings
                WHERE id = 1
                """
            ).fetchone()
            if s_row is None:
                raise RuntimeError("Required system_settings row (id=1) is missing.")

            cam_rows = conn.execute(
                """
                SELECT camera_id, lot_id, name, source_type, source_uri,
                       loop_enabled, enabled
                FROM cameras
                WHERE deleted_at IS NULL
                ORDER BY created_at ASC, camera_id ASC
                """
            ).fetchall()

            zone_rows = conn.execute(
                """
                SELECT zone_id, camera_id, label, zone_type, polygon_json,
                       violation_threshold_sec
                FROM zones
                WHERE deleted_at IS NULL
                ORDER BY created_at ASC, zone_id ASC
                """
            ).fetchall()

        zones_by_cam: dict[str, list[dict[str, Any]]] = {}
        for z_row in zone_rows:
            cam_id = str(z_row["camera_id"])
            zones_by_cam.setdefault(cam_id, []).append(
                {
                    "zone_id": str(z_row["zone_id"]),
                    "label": str(z_row["label"]),
                    "zone_type": str(z_row["zone_type"]),
                    "polygon": json.loads(str(z_row["polygon_json"])),
                    "violation_threshold_sec": z_row["violation_threshold_sec"],
                }
            )

        cameras: list[dict[str, Any]] = []
        for c_row in cam_rows:
            cam_id = str(c_row["camera_id"])
            cameras.append(
                {
                    "camera_id": cam_id,
                    "lot_id": str(c_row["lot_id"]),
                    "name": str(c_row["name"]),
                    "source_type": str(c_row["source_type"]),
                    "source_uri": str(c_row["source_uri"]),
                    "loop_enabled": bool(c_row["loop_enabled"]),
                    "enabled": bool(c_row["enabled"]),
                    "zones": zones_by_cam.get(cam_id, []),
                }
            )

        return {
            "schema_version": 1,
            "message_type": "WORKER_CONFIG_RESPONSE",
            "config_version": int(s_row["config_version"]),
            "generated_at": utc_now_iso(),
            "settings": {
                "debounce_occupied_sec": int(s_row["debounce_occupied_sec"]),
                "debounce_empty_sec": int(s_row["debounce_empty_sec"]),
                "grace_period_sec": int(s_row["grace_period_sec"]),
                "default_violation_threshold_sec": int(s_row["default_violation_threshold_sec"]),
                "camera_offline_timeout_sec": int(s_row["camera_offline_timeout_sec"]),
                "bottom_band_ratio": float(s_row["bottom_band_ratio"]),
                "ttl_days": int(s_row["ttl_days"]),
                "worker_max_fps": (
                    float(s_row["worker_max_fps"])
                    if s_row["worker_max_fps"] is not None
                    else None
                ),
            },
            "cameras": cameras,
        }

    def upload_camera_frame(self, camera_id: str, jpeg_bytes: bytes) -> None:
        enabled = self._db.is_camera_enabled(camera_id)
        if enabled is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Camera not found.",
            )
        if not enabled:
            return
        self._frame_buffer.put_frame(camera_id, jpeg_bytes)
