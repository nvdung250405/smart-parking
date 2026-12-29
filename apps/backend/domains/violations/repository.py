"""SQLite repository for violations query, status transitions, and snapshot lookup."""

from __future__ import annotations

import base64
import json
import sqlite3
from pathlib import Path
from typing import Any

from ...core.db import DatabaseManager
from ...core.errors import AppError
from ...core.snapshot_storage import SnapshotStorage
from ...core.time_utils import utc_now_iso

_ALLOWED_TRANSITIONS = {
    ("OPEN", "ACKNOWLEDGED"),
    ("OPEN", "RESOLVED"),
    ("ACKNOWLEDGED", "RESOLVED"),
}

SELECT_VIOLATION_SQL = """
    SELECT
        v.violation_id,
        v.camera_id,
        v.zone_id,
        v.camera_name_snapshot,
        v.zone_label_snapshot,
        v.started_at,
        v.detected_at,
        v.ended_at,
        v.termination_reason,
        v.duration_sec,
        v.status,
        v.acknowledged_at,
        v.resolved_at,
        s.snapshot_id,
        s.captured_at,
        s.anonymized,
        s.expires_at,
        s.storage_status,
        s.deleted_at AS snapshot_deleted_at
    FROM violations AS v
    LEFT JOIN snapshots AS s ON s.violation_id = v.violation_id
"""
_SELECT_VIOLATION_SQL = SELECT_VIOLATION_SQL


def encode_violation_cursor(started_at: str, violation_id: str) -> str:
    raw = json.dumps([started_at, violation_id], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_violation_cursor(cursor: str) -> tuple[str, str]:
    padded = cursor + "=" * ((4 - len(cursor) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if (
            isinstance(payload, list)
            and len(payload) == 2
            and isinstance(payload[0], str)
            and isinstance(payload[1], str)
            and payload[0].strip()
            and payload[1].strip()
        ):
            return (payload[0], payload[1])
    except Exception:
        pass
    raise AppError(
        status_code=400,
        error_code="BAD_REQUEST",
        message="Invalid pagination cursor.",
        details=[{"field": "cursor", "reason": "Malformed cursor token."}],
    )


def row_to_violation(row: sqlite3.Row) -> dict[str, Any]:
    snapshot: dict[str, Any] | None = None
    if row["snapshot_id"] is not None:
        storage_status = str(row["storage_status"])
        snapshot_id = str(row["snapshot_id"])
        snapshot = {
            "snapshot_id": snapshot_id,
            "captured_at": str(row["captured_at"]),
            "anonymized": bool(row["anonymized"]),
            "expires_at": str(row["expires_at"]),
            "storage_status": storage_status,
            "image_url": (
                f"/api/v1/snapshots/{snapshot_id}/image" if storage_status == "ACTIVE" else None
            ),
            "deleted_at": row["snapshot_deleted_at"],
        }
    return {
        "violation_id": str(row["violation_id"]),
        "camera_id": row["camera_id"],
        "zone_id": row["zone_id"],
        "camera_name_snapshot": str(row["camera_name_snapshot"]),
        "zone_label_snapshot": str(row["zone_label_snapshot"]),
        "started_at": str(row["started_at"]),
        "detected_at": str(row["detected_at"]),
        "ended_at": row["ended_at"],
        "termination_reason": row["termination_reason"],
        "duration_sec": int(row["duration_sec"]),
        "status": str(row["status"]),
        "acknowledged_at": row["acknowledged_at"],
        "resolved_at": row["resolved_at"],
        "snapshot": snapshot,
    }


class ViolationRepository:
    def __init__(self, db: DatabaseManager, snapshot_storage: SnapshotStorage) -> None:
        self._db = db
        self._snapshot_storage = snapshot_storage

    def list_violations(
        self,
        *,
        camera_id: str | None = None,
        status: str | None = None,
        time_from: str | None = None,
        time_to: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if time_from is not None and time_to is not None and time_from > time_to:
            raise AppError(
                status_code=422,
                error_code="VALIDATION_ERROR",
                message="Query parameter 'from' must not exceed 'to'.",
                details=[{"field": "from", "reason": "Must be less than or equal to 'to'."}],
            )

        conditions: list[str] = []
        params: list[Any] = []
        if camera_id is not None:
            conditions.append("v.camera_id = ?")
            params.append(camera_id)
        if status is not None:
            conditions.append("v.status = ?")
            params.append(status)
        if time_from is not None:
            conditions.append("v.started_at >= ?")
            params.append(time_from)
        if time_to is not None:
            conditions.append("v.started_at <= ?")
            params.append(time_to)
        if cursor is not None:
            c_started_at, c_violation_id = decode_violation_cursor(cursor)
            conditions.append("(v.started_at < ? OR (v.started_at = ? AND v.violation_id < ?))")
            params.extend([c_started_at, c_started_at, c_violation_id])

        sql = SELECT_VIOLATION_SQL
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY v.started_at DESC, v.violation_id DESC LIMIT ?"
        params.append(limit + 1)

        with self._db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        items = [row_to_violation(row) for row in page_rows]
        next_cursor = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_violation_cursor(last["started_at"], last["violation_id"])

        return {
            "items": items,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_more": has_more,
            },
        }

    def get_violation(self, violation_id: str) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute(
                f"{SELECT_VIOLATION_SQL} WHERE v.violation_id = ?",
                (violation_id,),
            ).fetchone()
        if row is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Violation not found.",
            )
        return row_to_violation(row)

    def update_status(self, violation_id: str, target_status: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._db.write_transaction() as conn:
            current = conn.execute(
                "SELECT status, acknowledged_at FROM violations WHERE violation_id = ?",
                (violation_id,),
            ).fetchone()
            if current is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Violation not found.",
                )

            current_status = str(current["status"])
            if (current_status, target_status) not in _ALLOWED_TRANSITIONS:
                raise AppError(
                    status_code=409,
                    error_code="INVALID_STATUS_TRANSITION",
                    message=(
                        f"Cannot transition violation status from "
                        f"{current_status} to {target_status}."
                    ),
                )

            if target_status == "ACKNOWLEDGED":
                conn.execute(
                    """
                    UPDATE violations
                    SET status = 'ACKNOWLEDGED',
                        acknowledged_at = ?,
                        updated_at = ?
                    WHERE violation_id = ?
                    """,
                    (now, now, violation_id),
                )
            else:
                ack_at = current["acknowledged_at"]
                resolved_at = max(now, str(ack_at)) if ack_at is not None else now
                conn.execute(
                    """
                    UPDATE violations
                    SET status = 'RESOLVED',
                        resolved_at = ?,
                        updated_at = ?
                    WHERE violation_id = ?
                    """,
                    (resolved_at, now, violation_id),
                )

            row = conn.execute(
                f"{SELECT_VIOLATION_SQL} WHERE v.violation_id = ?",
                (violation_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("Updated violation could not be loaded.")
            return row_to_violation(row)

    def get_snapshot_image_path(self, snapshot_id: str) -> Path:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT storage_status, file_path FROM snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        if row is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Snapshot not found.",
            )

        storage_status = str(row["storage_status"])
        if storage_status == "DELETED_TTL":
            raise AppError(
                status_code=410,
                error_code="SNAPSHOT_EXPIRED_TTL",
                message="Evidence snapshot has expired and was removed by TTL policy.",
            )
        if storage_status == "DELETED_QUOTA":
            raise AppError(
                status_code=410,
                error_code="SNAPSHOT_EVICTED_QUOTA",
                message="Evidence snapshot was removed due to disk quota FIFO policy.",
            )

        path = self._snapshot_storage.resolve_active_path(row["file_path"])
        if path is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Snapshot file is not available.",
            )
        return path
