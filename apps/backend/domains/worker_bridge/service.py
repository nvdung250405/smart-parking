"""Transactional ingestion of worker event batches and config synchronization."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from ...core.db import DatabaseManager
from ...core.errors import AppError
from ...core.event_bus import EventBus
from ...core.frame_buffer import FrameBuffer
from ...core.logging import mask_sensitive_text
from ...core.snapshot_storage import SnapshotStorage, validate_and_decode_jpeg
from ...core.supervisor import WorkerSupervisor
from ...core.time_utils import compute_duration_sec, utc_now_iso
from ..violations.repository import row_to_violation
from .schemas import (
    ConnectivityChangeEvent,
    EofLoopResetEvent,
    SlotStatesSyncEvent,
    StreamErrorEvent,
    ViolationEndedEvent,
    ViolationOpenedEvent,
    ViolationUpdatedEvent,
    WorkerEventBatchRequest,
)

_MAX_SEEN_BATCH_IDS = 2048


def _add_days_utc(utc_ts: str, days: int) -> str:
    dt = datetime.strptime(utc_ts, "%Y-%m-%dT%H:%M:%SZ")
    return (dt + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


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

        saved_files: list[str] = []
        pending_sse: list[tuple[str, dict[str, Any]]] = []
        quota_mb = 500
        need_quota_check = False
        clear_frame_buffer = False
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

                    for event in batch.events:
                        if isinstance(event, SlotStatesSyncEvent):
                            valid_slot_rows = conn.execute(
                                """
                                SELECT zone_id FROM zones
                                WHERE camera_id = ?
                                  AND zone_type = 'PARKING_SLOT'
                                  AND deleted_at IS NULL
                                """,
                                (batch.camera_id,),
                            ).fetchall()
                            valid_slot_ids = {str(r["zone_id"]) for r in valid_slot_rows}
                            upsert_params: list[tuple[Any, ...]] = []
                            slots_payload = []
                            for slot in event.slots:
                                if slot.zone_id not in valid_slot_ids:
                                    continue
                                upsert_params.append(
                                    (slot.zone_id, slot.status, slot.confidence, slot.updated_at)
                                )
                                slots_payload.append(slot.model_dump())
                            if upsert_params:
                                conn.executemany(
                                    """
                                    INSERT INTO slot_states (
                                        zone_id, status, confidence, updated_at
                                    )
                                    VALUES (?, ?, ?, ?)
                                    ON CONFLICT(zone_id) DO UPDATE SET
                                        status = excluded.status,
                                        confidence = excluded.confidence,
                                        updated_at = excluded.updated_at
                                    """,
                                    upsert_params,
                                )
                            if slots_payload:
                                pending_sse.append(
                                    (
                                        "slot_states_updated",
                                        {
                                            "camera_id": batch.camera_id,
                                            "updated_at": event.occurred_at,
                                            "slots": slots_payload,
                                        },
                                    )
                                )

                        elif isinstance(event, ViolationOpenedEvent):
                            zone_row = conn.execute(
                                """
                                SELECT label FROM zones
                                WHERE zone_id = ?
                                  AND camera_id = ?
                                  AND zone_type = 'NO_PARKING'
                                  AND deleted_at IS NULL
                                """,
                                (event.zone_id, batch.camera_id),
                            ).fetchone()
                            if zone_row is None:
                                continue

                            existing_dup = conn.execute(
                                """
                                SELECT 1 FROM violations WHERE violation_id = ?
                                UNION ALL
                                SELECT 1 FROM snapshots WHERE snapshot_id = ?
                                UNION ALL
                                SELECT 1 FROM violations WHERE zone_id = ? AND ended_at IS NULL
                                LIMIT 1
                                """,
                                (
                                    event.violation_id,
                                    event.snapshot.snapshot_id,
                                    event.zone_id,
                                ),
                            ).fetchone()
                            if existing_dup is not None:
                                continue

                            zone_label = str(zone_row["label"])
                            decoded_entry = decoded_snapshots.get(event.event_id)
                            if isinstance(decoded_entry, AppError):
                                raise decoded_entry
                            jpeg_bytes = (
                                decoded_entry
                                if decoded_entry is not None
                                else validate_and_decode_jpeg(event.snapshot.image_base64)
                            )
                            file_path, file_size = self._snapshot_storage.save_anonymized_snapshot(
                                event.snapshot.snapshot_id,
                                jpeg_bytes,
                            )
                            saved_files.append(file_path)
                            expires_at = _add_days_utc(event.snapshot.captured_at, ttl_days)

                            conn.execute(
                                """
                                INSERT INTO violations (
                                    violation_id, camera_id, zone_id, camera_name_snapshot,
                                    zone_label_snapshot, started_at, detected_at, duration_sec,
                                    status, created_at, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
                                """,
                                (
                                    event.violation_id,
                                    batch.camera_id,
                                    event.zone_id,
                                    camera_name,
                                    zone_label,
                                    event.started_at,
                                    event.detected_at,
                                    event.duration_sec,
                                    event.occurred_at,
                                    event.occurred_at,
                                ),
                            )
                            conn.execute(
                                """
                                INSERT INTO snapshots (
                                    snapshot_id, violation_id, captured_at, anonymized,
                                    expires_at, storage_status, file_path,
                                    file_size_bytes, deleted_at
                                ) VALUES (?, ?, ?, 1, ?, 'ACTIVE', ?, ?, NULL)
                                """,
                                (
                                    event.snapshot.snapshot_id,
                                    event.violation_id,
                                    event.snapshot.captured_at,
                                    expires_at,
                                    file_path,
                                    file_size,
                                ),
                            )
                            need_quota_check = True
                            vio_row = conn.execute(
                                """
                                SELECT
                                    v.violation_id, v.camera_id, v.zone_id,
                                    v.camera_name_snapshot, v.zone_label_snapshot,
                                    v.started_at, v.detected_at, v.ended_at,
                                    v.termination_reason, v.duration_sec, v.status,
                                    v.acknowledged_at, v.resolved_at,
                                    s.snapshot_id, s.captured_at, s.anonymized,
                                    s.expires_at, s.storage_status,
                                    s.deleted_at AS snapshot_deleted_at
                                FROM violations AS v
                                LEFT JOIN snapshots AS s ON s.violation_id = v.violation_id
                                WHERE v.violation_id = ?
                                """,
                                (event.violation_id,),
                            ).fetchone()
                            if vio_row is not None:
                                pending_sse.append(
                                    ("violation_opened", {"violation": row_to_violation(vio_row)})
                                )

                        elif isinstance(event, ViolationUpdatedEvent):
                            updated_row = conn.execute(
                                """
                                UPDATE violations
                                SET duration_sec = MAX(duration_sec, ?),
                                    updated_at = ?
                                WHERE violation_id = ? AND camera_id = ? AND ended_at IS NULL
                                RETURNING duration_sec
                                """,
                                (
                                    event.duration_sec,
                                    event.occurred_at,
                                    event.violation_id,
                                    batch.camera_id,
                                ),
                            ).fetchone()
                            if updated_row is not None:
                                pending_sse.append(
                                    (
                                        "violation_updated",
                                        {
                                            "violation_id": event.violation_id,
                                            "camera_id": batch.camera_id,
                                            "zone_id": event.zone_id,
                                            "duration_sec": int(updated_row["duration_sec"]),
                                            "updated_at": event.occurred_at,
                                        },
                                    )
                                )

                        elif isinstance(event, ViolationEndedEvent):
                            ended_row = conn.execute(
                                """
                                UPDATE violations
                                SET ended_at = MAX(started_at, ?),
                                    termination_reason = ?,
                                    duration_sec = MAX(duration_sec, ?),
                                    updated_at = ?
                                WHERE violation_id = ? AND camera_id = ? AND ended_at IS NULL
                                RETURNING ended_at, duration_sec
                                """,
                                (
                                    event.ended_at,
                                    event.termination_reason,
                                    event.duration_sec,
                                    event.occurred_at,
                                    event.violation_id,
                                    batch.camera_id,
                                ),
                            ).fetchone()
                            if ended_row is not None:
                                pending_sse.append(
                                    (
                                        "violation_ended",
                                        {
                                            "violation_id": event.violation_id,
                                            "camera_id": batch.camera_id,
                                            "zone_id": event.zone_id,
                                            "ended_at": str(ended_row["ended_at"]),
                                            "termination_reason": event.termination_reason,
                                            "duration_sec": int(ended_row["duration_sec"]),
                                        },
                                    )
                                )

                        elif isinstance(event, ConnectivityChangeEvent):
                            safe_message = mask_sensitive_text(event.message)
                            conn.execute(
                                """
                                UPDATE cameras
                                SET connectivity = ?,
                                    updated_at = ?
                                WHERE camera_id = ?
                                """,
                                (event.new_connectivity, event.occurred_at, batch.camera_id),
                            )
                            conn.execute(
                                """
                                INSERT INTO camera_status_logs (
                                    camera_id, event_type, previous_connectivity,
                                    new_connectivity, message, occurred_at
                                ) VALUES (?, 'CONNECTIVITY_CHANGE', ?, ?, ?, ?)
                                """,
                                (
                                    batch.camera_id,
                                    event.previous_connectivity,
                                    event.new_connectivity,
                                    safe_message,
                                    event.occurred_at,
                                ),
                            )
                            if event.new_connectivity == "OFFLINE":
                                clear_frame_buffer = True
                                slot_rows = conn.execute(
                                    """
                                    SELECT zone_id
                                    FROM zones
                                    WHERE camera_id = ?
                                      AND deleted_at IS NULL
                                      AND zone_type = 'PARKING_SLOT'
                                    """,
                                    (batch.camera_id,),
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
                                        (event.occurred_at, batch.camera_id),
                                    )
                                    pending_sse.append(
                                        (
                                            "slot_states_updated",
                                            {
                                                "camera_id": batch.camera_id,
                                                "updated_at": event.occurred_at,
                                                "slots": [
                                                    {
                                                        "zone_id": str(s["zone_id"]),
                                                        "status": "UNKNOWN",
                                                        "confidence": None,
                                                        "updated_at": event.occurred_at,
                                                    }
                                                    for s in slot_rows
                                                ],
                                            },
                                        )
                                    )
                                open_violations = conn.execute(
                                    """
                                    SELECT violation_id, zone_id, started_at, duration_sec
                                    FROM violations
                                    WHERE camera_id = ? AND ended_at IS NULL
                                    """,
                                    (batch.camera_id,),
                                ).fetchall()
                                base_ended_at = (
                                    effective_last_frame_at
                                    if effective_last_frame_at is not None
                                    else event.occurred_at
                                )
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
                                        WHERE violation_id = ? AND ended_at IS NULL
                                        """,
                                        (
                                            ended_at,
                                            new_duration,
                                            event.occurred_at,
                                            vio["violation_id"],
                                        ),
                                    )
                                    pending_sse.append(
                                        (
                                            "violation_ended",
                                            {
                                                "violation_id": str(vio["violation_id"]),
                                                "camera_id": batch.camera_id,
                                                "zone_id": vio["zone_id"],
                                                "ended_at": str(ended_at),
                                                "termination_reason": "CAMERA_OFFLINE",
                                                "duration_sec": new_duration,
                                            },
                                        )
                                    )
                            pending_sse.append(
                                (
                                    "camera_connectivity_changed",
                                    {
                                        "camera_id": batch.camera_id,
                                        "previous_connectivity": event.previous_connectivity,
                                        "new_connectivity": event.new_connectivity,
                                        "occurred_at": event.occurred_at,
                                    },
                                )
                            )

                        elif isinstance(event, StreamErrorEvent):
                            safe_message = mask_sensitive_text(event.message)
                            conn.execute(
                                """
                                UPDATE cameras
                                SET last_error_message = ?,
                                    updated_at = ?
                                WHERE camera_id = ?
                                """,
                                (safe_message, event.occurred_at, batch.camera_id),
                            )
                            conn.execute(
                                """
                                INSERT INTO camera_status_logs (
                                    camera_id, event_type, previous_connectivity,
                                    new_connectivity, message, occurred_at
                                ) VALUES (?, 'STREAM_ERROR', NULL, NULL, ?, ?)
                                """,
                                (batch.camera_id, safe_message, event.occurred_at),
                            )

                        elif isinstance(event, EofLoopResetEvent):
                            safe_message = mask_sensitive_text(event.message)
                            conn.execute(
                                """
                                INSERT INTO camera_status_logs (
                                    camera_id, event_type, previous_connectivity,
                                    new_connectivity, message, occurred_at
                                ) VALUES (?, 'EOF_LOOP_RESET', NULL, NULL, ?, ?)
                                """,
                                (batch.camera_id, safe_message, event.occurred_at),
                            )
        except Exception:
            for path in saved_files:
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

        if clear_frame_buffer:
            self._frame_buffer.clear_camera(batch.camera_id)

        self._supervisor.record_camera_heartbeat(
            batch.camera_id,
            fps=batch.metrics.fps,
            inference_ms=batch.metrics.inference_ms,
            provider=batch.metrics.provider,
            worker_rss_mb=batch.metrics.worker_rss_mb,
        )
        self._mark_batch_seen(batch.batch_id)

        if need_quota_check:
            self._snapshot_storage.enforce_quota(self._db, quota_mb, utc_now_iso(), self._logger)

        for event_name, payload in pending_sse:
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
