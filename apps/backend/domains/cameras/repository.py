"""SQLite repository for cameras CRUD and soft-delete preserving violations."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from ...core.db import DatabaseManager
from ...core.errors import AppError
from ...core.time_utils import compute_duration_sec, utc_now_iso
from .schemas import CameraCreateRequest, CameraUpdateRequest
from .validators import mask_source_uri, validate_source_uri


@dataclass(frozen=True)
class CameraMutationEvents:
    lot_id: str
    camera_id: str
    connectivity_change: dict[str, Any] | None = None
    closed_violations: list[dict[str, Any]] = field(default_factory=list)
    reset_slots_event: dict[str, Any] | None = None
    clear_frame_buffer: bool = False


def _close_open_violations_in_tx(
    conn: sqlite3.Connection,
    *,
    camera_id: str,
    last_frame_at: str | None,
    now: str,
) -> list[dict[str, Any]]:
    open_violations = conn.execute(
        """
        SELECT violation_id, zone_id, started_at, duration_sec
        FROM violations
        WHERE camera_id = ? AND ended_at IS NULL
        """,
        (camera_id,),
    ).fetchall()
    base_ended_at = last_frame_at if last_frame_at is not None else now
    closed: list[dict[str, Any]] = []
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
            (ended_at, new_duration, now, vio["violation_id"]),
        )
        closed.append(
            {
                "violation_id": str(vio["violation_id"]),
                "camera_id": camera_id,
                "zone_id": vio["zone_id"],
                "ended_at": ended_at,
                "termination_reason": "CAMERA_OFFLINE",
                "duration_sec": new_duration,
            }
        )
    return closed


def _reset_camera_slots_in_tx(
    conn: sqlite3.Connection,
    *,
    camera_id: str,
    now: str,
) -> dict[str, Any] | None:
    slot_rows = conn.execute(
        """
        SELECT zone_id
        FROM zones
        WHERE camera_id = ?
          AND deleted_at IS NULL
          AND zone_type = 'PARKING_SLOT'
        """,
        (camera_id,),
    ).fetchall()
    if not slot_rows:
        return None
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
        (now, camera_id),
    )
    return {
        "camera_id": camera_id,
        "updated_at": now,
        "slots": [
            {
                "zone_id": str(s["zone_id"]),
                "status": "UNKNOWN",
                "confidence": None,
                "updated_at": now,
            }
            for s in slot_rows
        ],
    }


def _row_to_camera(row: sqlite3.Row) -> dict[str, Any]:
    source_type = str(row["source_type"])
    return {
        "camera_id": str(row["camera_id"]),
        "lot_id": str(row["lot_id"]),
        "name": str(row["name"]),
        "source_type": source_type,
        "source_uri_masked": mask_source_uri(source_type, str(row["source_uri"])),
        "loop_enabled": bool(row["loop_enabled"]),
        "enabled": bool(row["enabled"]),
        "connectivity": str(row["connectivity"]),
        "last_frame_at": row["last_frame_at"],
        "last_heartbeat_at": row["last_heartbeat_at"],
        "last_error_message": row["last_error_message"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _duplicate_camera_error(name: str) -> AppError:
    return AppError(
        status_code=409,
        error_code="DUPLICATE_NAME",
        message="An active camera with this name already exists in the lot.",
        details=[{"field": "name", "reason": f"Duplicate active camera name '{name}'."}],
    )


class CameraRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def list_cameras(
        self,
        *,
        lot_id: str = "default-lot",
        enabled: bool | None = None,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT camera_id, lot_id, name, source_type, source_uri, loop_enabled,
                   enabled, connectivity, last_frame_at, last_heartbeat_at,
                   last_error_message, created_at, updated_at
            FROM cameras
            WHERE deleted_at IS NULL AND lot_id = ?
        """
        params: list[Any] = [lot_id]
        if enabled is not None:
            query += " AND enabled = ?"
            params.append(1 if enabled else 0)
        query += " ORDER BY created_at ASC, camera_id ASC"

        with self._db.connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_camera(row) for row in rows]

    def get_camera(self, camera_id: str) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT camera_id, lot_id, name, source_type, source_uri, loop_enabled,
                       enabled, connectivity, last_frame_at, last_heartbeat_at,
                       last_error_message, created_at, updated_at
                FROM cameras
                WHERE camera_id = ? AND deleted_at IS NULL
                """,
                (camera_id,),
            ).fetchone()
        if row is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Camera not found.",
            )
        return _row_to_camera(row)

    def create_camera(self, payload: CameraCreateRequest) -> dict[str, Any]:
        normalized_uri = validate_source_uri(payload.source_type, payload.source_uri)
        camera_id = f"cam-{uuid4().hex[:12]}"
        name = payload.name.strip()
        lot_id = payload.lot_id.strip()
        now = utc_now_iso()

        with self._db.write_transaction() as conn:
            lot_exists = conn.execute(
                "SELECT 1 FROM parking_lots WHERE lot_id = ?",
                (lot_id,),
            ).fetchone()
            if lot_exists is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Parking lot not found.",
                )

            try:
                conn.execute(
                    """
                    INSERT INTO cameras (
                        camera_id, lot_id, name, source_type, source_uri,
                        loop_enabled, enabled, connectivity, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'OFFLINE', ?, ?)
                    """,
                    (
                        camera_id,
                        lot_id,
                        name,
                        payload.source_type,
                        normalized_uri,
                        1 if payload.loop_enabled else 0,
                        1 if payload.enabled else 0,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise _duplicate_camera_error(name) from exc

            self._db.bump_config_version(conn, now)
            row = conn.execute(
                """
                SELECT camera_id, lot_id, name, source_type, source_uri, loop_enabled,
                       enabled, connectivity, last_frame_at, last_heartbeat_at,
                       last_error_message, created_at, updated_at
                FROM cameras
                WHERE camera_id = ?
                """,
                (camera_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("Inserted camera could not be loaded.")
            result = _row_to_camera(row)
        self._db.invalidate_camera_cache()
        return result

    def update_camera(
        self,
        camera_id: str,
        payload: CameraUpdateRequest,
    ) -> tuple[dict[str, Any], CameraMutationEvents]:
        fields = payload.model_fields_set
        now = utc_now_iso()

        with self._db.write_transaction() as conn:
            current = conn.execute(
                """
                SELECT camera_id, lot_id, name, source_type, source_uri, loop_enabled,
                       enabled, connectivity, last_frame_at
                FROM cameras
                WHERE camera_id = ? AND deleted_at IS NULL
                """,
                (camera_id,),
            ).fetchone()
            if current is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Camera not found.",
                )

            lot_id = str(current["lot_id"])
            prev_enabled = int(current["enabled"])
            prev_connectivity = str(current["connectivity"])
            last_frame_at = current["last_frame_at"]

            new_name = (
                payload.name.strip()
                if "name" in fields and payload.name is not None
                else str(current["name"])
            )
            new_source_type = (
                payload.source_type
                if "source_type" in fields and payload.source_type is not None
                else str(current["source_type"])
            )
            raw_source_uri = (
                payload.source_uri
                if "source_uri" in fields and payload.source_uri is not None
                else str(current["source_uri"])
            )
            new_source_uri = validate_source_uri(new_source_type, raw_source_uri)
            new_loop_enabled = (
                (1 if payload.loop_enabled else 0)
                if "loop_enabled" in fields
                else int(current["loop_enabled"])
            )
            new_enabled = (1 if payload.enabled else 0) if "enabled" in fields else prev_enabled
            source_changed = new_source_type != str(
                current["source_type"]
            ) or new_source_uri != str(current["source_uri"])
            needs_offline_reset = new_enabled == 0 or source_changed
            new_connectivity = "OFFLINE" if needs_offline_reset else prev_connectivity

            try:
                if source_changed:
                    conn.execute(
                        """
                        UPDATE cameras
                        SET name = ?,
                            source_type = ?,
                            source_uri = ?,
                            loop_enabled = ?,
                            enabled = ?,
                            connectivity = ?,
                            last_frame_at = NULL,
                            last_error_message = NULL,
                            updated_at = ?
                        WHERE camera_id = ? AND deleted_at IS NULL
                        """,
                        (
                            new_name,
                            new_source_type,
                            new_source_uri,
                            new_loop_enabled,
                            new_enabled,
                            new_connectivity,
                            now,
                            camera_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE cameras
                        SET name = ?,
                            source_type = ?,
                            source_uri = ?,
                            loop_enabled = ?,
                            enabled = ?,
                            connectivity = ?,
                            updated_at = ?
                        WHERE camera_id = ? AND deleted_at IS NULL
                        """,
                        (
                            new_name,
                            new_source_type,
                            new_source_uri,
                            new_loop_enabled,
                            new_enabled,
                            new_connectivity,
                            now,
                            camera_id,
                        ),
                    )
            except sqlite3.IntegrityError as exc:
                raise _duplicate_camera_error(new_name) from exc

            closed_violations: list[dict[str, Any]] = []
            reset_slots_event: dict[str, Any] | None = None
            connectivity_change: dict[str, Any] | None = None
            if needs_offline_reset:
                closed_violations = _close_open_violations_in_tx(
                    conn,
                    camera_id=camera_id,
                    last_frame_at=last_frame_at,
                    now=now,
                )
                reset_slots = _reset_camera_slots_in_tx(conn, camera_id=camera_id, now=now)
                if prev_enabled == 1 or source_changed:
                    reset_slots_event = reset_slots
                if prev_connectivity == "ONLINE":
                    connectivity_change = {
                        "camera_id": camera_id,
                        "previous_connectivity": "ONLINE",
                        "new_connectivity": "OFFLINE",
                        "occurred_at": now,
                    }

            self._db.bump_config_version(conn, now)
            row = conn.execute(
                """
                SELECT camera_id, lot_id, name, source_type, source_uri, loop_enabled,
                       enabled, connectivity, last_frame_at, last_heartbeat_at,
                       last_error_message, created_at, updated_at
                FROM cameras
                WHERE camera_id = ?
                """,
                (camera_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("Updated camera could not be loaded.")
            result_tuple = (
                _row_to_camera(row),
                CameraMutationEvents(
                    lot_id=lot_id,
                    camera_id=camera_id,
                    connectivity_change=connectivity_change,
                    closed_violations=closed_violations,
                    reset_slots_event=reset_slots_event,
                    clear_frame_buffer=needs_offline_reset,
                ),
            )
        self._db.invalidate_camera_cache()
        return result_tuple

    def delete_camera(self, camera_id: str) -> CameraMutationEvents:
        now = utc_now_iso()
        with self._db.write_transaction() as conn:
            current = conn.execute(
                """
                SELECT camera_id, lot_id, connectivity, last_frame_at
                FROM cameras
                WHERE camera_id = ? AND deleted_at IS NULL
                """,
                (camera_id,),
            ).fetchone()
            if current is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Camera not found.",
                )

            lot_id = str(current["lot_id"])
            prev_connectivity = str(current["connectivity"])
            last_frame_at = current["last_frame_at"]

            closed_violations = _close_open_violations_in_tx(
                conn,
                camera_id=camera_id,
                last_frame_at=last_frame_at,
                now=now,
            )
            reset_slots_event = _reset_camera_slots_in_tx(conn, camera_id=camera_id, now=now)
            conn.execute(
                """
                UPDATE zones
                SET deleted_at = ?,
                    updated_at = ?
                WHERE camera_id = ? AND deleted_at IS NULL
                """,
                (now, now, camera_id),
            )
            conn.execute(
                """
                UPDATE cameras
                SET deleted_at = ?,
                    enabled = 0,
                    connectivity = 'OFFLINE',
                    updated_at = ?
                WHERE camera_id = ? AND deleted_at IS NULL
                """,
                (now, now, camera_id),
            )
            self._db.bump_config_version(conn, now)

            connectivity_change = (
                {
                    "camera_id": camera_id,
                    "previous_connectivity": "ONLINE",
                    "new_connectivity": "OFFLINE",
                    "occurred_at": now,
                }
                if prev_connectivity == "ONLINE"
                else None
            )
            events = CameraMutationEvents(
                lot_id=lot_id,
                camera_id=camera_id,
                connectivity_change=connectivity_change,
                closed_violations=closed_violations,
                reset_slots_event=reset_slots_event,
            )
        self._db.invalidate_camera_cache()
        return events
