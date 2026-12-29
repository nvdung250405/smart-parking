"""In-transaction domain event handlers and exhaustive dispatcher for worker_bridge."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, assert_never

from ...core.errors import AppError
from ...core.logging import mask_sensitive_text
from ...core.snapshot_storage import SnapshotStorage, validate_and_decode_jpeg
from ...core.state_lifecycle import (
    close_open_violations_for_camera_in_tx,
    reset_camera_slots_unknown_in_tx,
    upsert_slot_states_in_tx,
)
from ..violations.repository import SELECT_VIOLATION_SQL, row_to_violation
from .schemas import (
    ConnectivityChangeEvent,
    EofLoopResetEvent,
    SlotStatesSyncEvent,
    StreamErrorEvent,
    ViolationEndedEvent,
    ViolationOpenedEvent,
    ViolationUpdatedEvent,
    WorkerDomainEvent,
)


def _add_days_utc(utc_ts: str, days: int) -> str:
    dt = datetime.strptime(utc_ts, "%Y-%m-%dT%H:%M:%SZ")
    return (dt + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class BatchEventContext:
    """Immutable per-batch context shared by all in-transaction event handlers."""

    camera_id: str
    camera_name: str
    effective_last_frame_at: str | None
    ttl_days: int
    decoded_snapshots: Mapping[str, bytes | AppError]
    snapshot_storage: SnapshotStorage


@dataclass
class BatchTxEffects:
    """Mutable side-effects accumulated inside a single write transaction."""

    saved_files: list[str] = field(default_factory=list)
    pending_sse: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    need_quota_check: bool = False
    clear_frame_buffer: bool = False


def handle_slot_states_sync(
    conn: sqlite3.Connection,
    event: SlotStatesSyncEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
    valid_slot_rows = conn.execute(
        """
        SELECT zone_id FROM zones
        WHERE camera_id = ?
          AND zone_type = 'PARKING_SLOT'
          AND deleted_at IS NULL
        """,
        (ctx.camera_id,),
    ).fetchall()
    valid_slot_ids = {str(r["zone_id"]) for r in valid_slot_rows}
    upsert_params: list[tuple[str, str, float | None, str]] = []
    slots_payload = []
    for slot in event.slots:
        if slot.zone_id not in valid_slot_ids:
            continue
        upsert_params.append((slot.zone_id, slot.status, slot.confidence, slot.updated_at))
        slots_payload.append(slot.model_dump())
    upsert_slot_states_in_tx(conn, slots=upsert_params)
    if slots_payload:
        effects.pending_sse.append(
            (
                "slot_states_updated",
                {
                    "camera_id": ctx.camera_id,
                    "updated_at": event.occurred_at,
                    "slots": slots_payload,
                },
            )
        )


def handle_violation_opened(
    conn: sqlite3.Connection,
    event: ViolationOpenedEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
    zone_row = conn.execute(
        """
        SELECT label FROM zones
        WHERE zone_id = ?
          AND camera_id = ?
          AND zone_type = 'NO_PARKING'
          AND deleted_at IS NULL
        """,
        (event.zone_id, ctx.camera_id),
    ).fetchone()
    if zone_row is None:
        return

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
        return

    zone_label = str(zone_row["label"])
    decoded_entry = ctx.decoded_snapshots.get(event.event_id)
    if isinstance(decoded_entry, AppError):
        raise decoded_entry
    jpeg_bytes = (
        decoded_entry
        if decoded_entry is not None
        else validate_and_decode_jpeg(event.snapshot.image_base64)
    )
    file_path, file_size = ctx.snapshot_storage.save_anonymized_snapshot(
        event.snapshot.snapshot_id,
        jpeg_bytes,
    )
    effects.saved_files.append(file_path)
    expires_at = _add_days_utc(event.snapshot.captured_at, ctx.ttl_days)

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
            ctx.camera_id,
            event.zone_id,
            ctx.camera_name,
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
    effects.need_quota_check = True
    vio_row = conn.execute(
        f"{SELECT_VIOLATION_SQL} WHERE v.violation_id = ?",
        (event.violation_id,),
    ).fetchone()
    if vio_row is not None:
        effects.pending_sse.append(("violation_opened", {"violation": row_to_violation(vio_row)}))


def handle_violation_updated(
    conn: sqlite3.Connection,
    event: ViolationUpdatedEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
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
            ctx.camera_id,
        ),
    ).fetchone()
    if updated_row is not None:
        effects.pending_sse.append(
            (
                "violation_updated",
                {
                    "violation_id": event.violation_id,
                    "camera_id": ctx.camera_id,
                    "zone_id": event.zone_id,
                    "duration_sec": int(updated_row["duration_sec"]),
                    "updated_at": event.occurred_at,
                },
            )
        )


def handle_violation_ended(
    conn: sqlite3.Connection,
    event: ViolationEndedEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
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
            ctx.camera_id,
        ),
    ).fetchone()
    if ended_row is not None:
        effects.pending_sse.append(
            (
                "violation_ended",
                {
                    "violation_id": event.violation_id,
                    "camera_id": ctx.camera_id,
                    "zone_id": event.zone_id,
                    "ended_at": str(ended_row["ended_at"]),
                    "termination_reason": event.termination_reason,
                    "duration_sec": int(ended_row["duration_sec"]),
                },
            )
        )


def handle_connectivity_change(
    conn: sqlite3.Connection,
    event: ConnectivityChangeEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
    safe_message = mask_sensitive_text(event.message)
    conn.execute(
        """
        UPDATE cameras
        SET connectivity = ?,
            updated_at = ?
        WHERE camera_id = ?
        """,
        (event.new_connectivity, event.occurred_at, ctx.camera_id),
    )
    conn.execute(
        """
        INSERT INTO camera_status_logs (
            camera_id, event_type, previous_connectivity,
            new_connectivity, message, occurred_at
        ) VALUES (?, 'CONNECTIVITY_CHANGE', ?, ?, ?, ?)
        """,
        (
            ctx.camera_id,
            event.previous_connectivity,
            event.new_connectivity,
            safe_message,
            event.occurred_at,
        ),
    )
    if event.new_connectivity == "OFFLINE":
        effects.clear_frame_buffer = True
        reset_slots = reset_camera_slots_unknown_in_tx(
            conn,
            camera_id=ctx.camera_id,
            now=event.occurred_at,
        )
        if reset_slots is not None:
            effects.pending_sse.append(("slot_states_updated", reset_slots))
        closed_violations = close_open_violations_for_camera_in_tx(
            conn,
            camera_id=ctx.camera_id,
            base_ended_at=(
                str(ctx.effective_last_frame_at)
                if ctx.effective_last_frame_at is not None
                else event.occurred_at
            ),
            now=event.occurred_at,
            termination_reason="CAMERA_OFFLINE",
        )
        for violation_event in closed_violations:
            effects.pending_sse.append(("violation_ended", violation_event))
    effects.pending_sse.append(
        (
            "camera_connectivity_changed",
            {
                "camera_id": ctx.camera_id,
                "previous_connectivity": event.previous_connectivity,
                "new_connectivity": event.new_connectivity,
                "occurred_at": event.occurred_at,
            },
        )
    )


def handle_stream_error(
    conn: sqlite3.Connection,
    event: StreamErrorEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
    del effects
    safe_message = mask_sensitive_text(event.message)
    conn.execute(
        """
        UPDATE cameras
        SET last_error_message = ?,
            updated_at = ?
        WHERE camera_id = ?
        """,
        (safe_message, event.occurred_at, ctx.camera_id),
    )
    conn.execute(
        """
        INSERT INTO camera_status_logs (
            camera_id, event_type, previous_connectivity,
            new_connectivity, message, occurred_at
        ) VALUES (?, 'STREAM_ERROR', NULL, NULL, ?, ?)
        """,
        (ctx.camera_id, safe_message, event.occurred_at),
    )


def handle_eof_loop_reset(
    conn: sqlite3.Connection,
    event: EofLoopResetEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
    del effects
    safe_message = mask_sensitive_text(event.message)
    conn.execute(
        """
        INSERT INTO camera_status_logs (
            camera_id, event_type, previous_connectivity,
            new_connectivity, message, occurred_at
        ) VALUES (?, 'EOF_LOOP_RESET', NULL, NULL, ?, ?)
        """,
        (ctx.camera_id, safe_message, event.occurred_at),
    )


def dispatch_worker_event(
    conn: sqlite3.Connection,
    event: WorkerDomainEvent,
    ctx: BatchEventContext,
    effects: BatchTxEffects,
) -> None:
    """Exhaustively dispatch a single worker event inside an active SQLite transaction."""
    match event:
        case SlotStatesSyncEvent():
            handle_slot_states_sync(conn, event, ctx, effects)
        case ViolationOpenedEvent():
            handle_violation_opened(conn, event, ctx, effects)
        case ViolationUpdatedEvent():
            handle_violation_updated(conn, event, ctx, effects)
        case ViolationEndedEvent():
            handle_violation_ended(conn, event, ctx, effects)
        case ConnectivityChangeEvent():
            handle_connectivity_change(conn, event, ctx, effects)
        case StreamErrorEvent():
            handle_stream_error(conn, event, ctx, effects)
        case EofLoopResetEvent():
            handle_eof_loop_reset(conn, event, ctx, effects)
        case _ as unreachable:
            assert_never(unreachable)
