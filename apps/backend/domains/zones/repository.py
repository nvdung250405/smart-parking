"""SQLite repository for zones CRUD and soft-delete preserving violations."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from ...core.db import DatabaseManager
from ...core.errors import AppError
from ...core.time_utils import compute_duration_sec, utc_now_iso
from .geometry import validate_normalized_polygon
from .schemas import ZoneCreateRequest, ZoneUpdateRequest


@dataclass(frozen=True)
class ZoneDeleteResult:
    lot_id: str
    camera_id: str
    closed_violations: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ZoneUpdateResult:
    zone: dict[str, Any]
    lot_id: str
    camera_id: str
    reset_slots_event: dict[str, Any] | None = None
    closed_violations: list[dict[str, Any]] = field(default_factory=list)


def _validate_threshold(zone_type: str, value: Any) -> int | None:
    if zone_type == "PARKING_SLOT":
        if value is not None:
            raise AppError(
                status_code=422,
                error_code="VALIDATION_ERROR",
                message="PARKING_SLOT zones must set violation_threshold_sec to null.",
                details=[
                    {
                        "field": "violation_threshold_sec",
                        "reason": "Must be null for PARKING_SLOT zones.",
                    }
                ],
            )
        return None

    if zone_type == "NO_PARKING":
        if isinstance(value, bool) or not isinstance(value, int) or value < 5:
            raise AppError(
                status_code=422,
                error_code="VALIDATION_ERROR",
                message="NO_PARKING zones require violation_threshold_sec >= 5.",
                details=[
                    {
                        "field": "violation_threshold_sec",
                        "reason": "Must be an integer >= 5 for NO_PARKING zones.",
                    }
                ],
            )
        return value

    raise AppError(
        status_code=422,
        error_code="VALIDATION_ERROR",
        message="Invalid zone_type.",
        details=[{"field": "zone_type", "reason": "Must be PARKING_SLOT or NO_PARKING."}],
    )


def _row_to_zone(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "zone_id": str(row["zone_id"]),
        "camera_id": str(row["camera_id"]),
        "label": str(row["label"]),
        "zone_type": str(row["zone_type"]),
        "polygon": json.loads(str(row["polygon_json"])),
        "violation_threshold_sec": row["violation_threshold_sec"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _duplicate_zone_error(label: str) -> AppError:
    return AppError(
        status_code=409,
        error_code="DUPLICATE_NAME",
        message="An active zone with this label already exists on the camera.",
        details=[{"field": "label", "reason": f"Duplicate active zone label '{label}'."}],
    )


class ZoneRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def list_camera_zones(
        self,
        camera_id: str,
        *,
        zone_type: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            cam = conn.execute(
                "SELECT camera_id FROM cameras WHERE camera_id = ? AND deleted_at IS NULL",
                (camera_id,),
            ).fetchone()
            if cam is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Camera not found.",
                )

            query = """
                SELECT zone_id, camera_id, label, zone_type, polygon_json,
                       violation_threshold_sec, created_at, updated_at
                FROM zones
                WHERE camera_id = ? AND deleted_at IS NULL
            """
            params: list[Any] = [camera_id]
            if zone_type is not None:
                query += " AND zone_type = ?"
                params.append(zone_type)
            query += " ORDER BY created_at ASC, zone_id ASC"
            rows = conn.execute(query, params).fetchall()
        return [_row_to_zone(row) for row in rows]

    def get_zone(self, zone_id: str) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT z.zone_id, z.camera_id, z.label, z.zone_type, z.polygon_json,
                       z.violation_threshold_sec, z.created_at, z.updated_at
                FROM zones AS z
                INNER JOIN cameras AS c ON c.camera_id = z.camera_id
                WHERE z.zone_id = ? AND z.deleted_at IS NULL AND c.deleted_at IS NULL
                """,
                (zone_id,),
            ).fetchone()
        if row is None:
            raise AppError(
                status_code=404,
                error_code="NOT_FOUND",
                message="Zone not found.",
            )
        return _row_to_zone(row)

    def create_camera_zone(self, camera_id: str, payload: ZoneCreateRequest) -> dict[str, Any]:
        normalized_polygon = validate_normalized_polygon(payload.polygon)
        threshold = _validate_threshold(payload.zone_type, payload.violation_threshold_sec)
        zone_id = f"zone-{uuid4().hex[:12]}"
        label = payload.label.strip()
        now = utc_now_iso()

        with self._db.write_transaction() as conn:
            cam = conn.execute(
                "SELECT camera_id FROM cameras WHERE camera_id = ? AND deleted_at IS NULL",
                (camera_id,),
            ).fetchone()
            if cam is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Camera not found.",
                )

            try:
                conn.execute(
                    """
                    INSERT INTO zones (
                        zone_id, camera_id, label, zone_type, polygon_json,
                        violation_threshold_sec, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        zone_id,
                        camera_id,
                        label,
                        payload.zone_type,
                        json.dumps(normalized_polygon),
                        threshold,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise _duplicate_zone_error(label) from exc

            if payload.zone_type == "PARKING_SLOT":
                conn.execute(
                    """
                    INSERT INTO slot_states (zone_id, status, confidence, updated_at)
                    VALUES (?, 'UNKNOWN', NULL, ?)
                    """,
                    (zone_id, now),
                )

            self._db.bump_config_version(conn, now)
            row = conn.execute(
                """
                SELECT zone_id, camera_id, label, zone_type, polygon_json,
                       violation_threshold_sec, created_at, updated_at
                FROM zones
                WHERE zone_id = ?
                """,
                (zone_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("Inserted zone could not be loaded.")
            return _row_to_zone(row)

    def update_zone(self, zone_id: str, payload: ZoneUpdateRequest) -> ZoneUpdateResult:
        fields = payload.model_fields_set
        now = utc_now_iso()

        with self._db.write_transaction() as conn:
            current = conn.execute(
                """
                SELECT z.zone_id, z.camera_id, c.lot_id, z.label, z.zone_type, z.polygon_json,
                       z.violation_threshold_sec
                FROM zones AS z
                INNER JOIN cameras AS c ON c.camera_id = z.camera_id
                WHERE z.zone_id = ? AND z.deleted_at IS NULL AND c.deleted_at IS NULL
                """,
                (zone_id,),
            ).fetchone()
            if current is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Zone not found.",
                )

            lot_id = str(current["lot_id"])
            camera_id = str(current["camera_id"])
            zone_type = str(current["zone_type"])
            new_label = (
                payload.label.strip()
                if "label" in fields and payload.label is not None
                else str(current["label"])
            )
            if "polygon" in fields:
                new_polygon_json = json.dumps(validate_normalized_polygon(payload.polygon))
            else:
                new_polygon_json = str(current["polygon_json"])

            polygon_changed = "polygon" in fields and new_polygon_json != str(
                current["polygon_json"]
            )

            if "violation_threshold_sec" in fields:
                new_threshold = _validate_threshold(zone_type, payload.violation_threshold_sec)
            else:
                new_threshold = current["violation_threshold_sec"]

            try:
                conn.execute(
                    """
                    UPDATE zones
                    SET label = ?,
                        polygon_json = ?,
                        violation_threshold_sec = ?,
                        updated_at = ?
                    WHERE zone_id = ? AND deleted_at IS NULL
                    """,
                    (new_label, new_polygon_json, new_threshold, now, zone_id),
                )
            except sqlite3.IntegrityError as exc:
                raise _duplicate_zone_error(new_label) from exc

            reset_slots_event: dict[str, Any] | None = None
            closed_violations: list[dict[str, Any]] = []
            if polygon_changed:
                if zone_type == "PARKING_SLOT":
                    conn.execute(
                        """
                        UPDATE slot_states
                        SET status = 'UNKNOWN',
                            confidence = NULL,
                            updated_at = ?
                        WHERE zone_id = ?
                        """,
                        (now, zone_id),
                    )
                    reset_slots_event = {
                        "camera_id": camera_id,
                        "updated_at": now,
                        "slots": [
                            {
                                "zone_id": zone_id,
                                "status": "UNKNOWN",
                                "confidence": None,
                                "updated_at": now,
                            }
                        ],
                    }
                elif zone_type == "NO_PARKING":
                    open_violations = conn.execute(
                        """
                        SELECT violation_id, camera_id, zone_id, started_at, duration_sec
                        FROM violations
                        WHERE zone_id = ? AND ended_at IS NULL
                        """,
                        (zone_id,),
                    ).fetchall()
                    for vio in open_violations:
                        ended_at = max(str(vio["started_at"]), now)
                        new_duration = compute_duration_sec(
                            str(vio["started_at"]),
                            ended_at,
                            int(vio["duration_sec"]),
                        )
                        conn.execute(
                            """
                            UPDATE violations
                            SET ended_at = ?,
                                termination_reason = 'VEHICLE_LEFT',
                                duration_sec = ?,
                                updated_at = ?
                            WHERE violation_id = ? AND ended_at IS NULL
                            """,
                            (ended_at, new_duration, now, vio["violation_id"]),
                        )
                        closed_violations.append(
                            {
                                "violation_id": str(vio["violation_id"]),
                                "camera_id": vio["camera_id"],
                                "zone_id": vio["zone_id"],
                                "ended_at": ended_at,
                                "termination_reason": "VEHICLE_LEFT",
                                "duration_sec": new_duration,
                            }
                        )

            self._db.bump_config_version(conn, now)
            row = conn.execute(
                """
                SELECT zone_id, camera_id, label, zone_type, polygon_json,
                       violation_threshold_sec, created_at, updated_at
                FROM zones
                WHERE zone_id = ?
                """,
                (zone_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("Updated zone could not be loaded.")
            return ZoneUpdateResult(
                zone=_row_to_zone(row),
                lot_id=lot_id,
                camera_id=camera_id,
                reset_slots_event=reset_slots_event,
                closed_violations=closed_violations,
            )

    def delete_zone(self, zone_id: str) -> ZoneDeleteResult:
        now = utc_now_iso()
        with self._db.write_transaction() as conn:
            current = conn.execute(
                """
                SELECT z.zone_id, z.camera_id, c.lot_id
                FROM zones AS z
                INNER JOIN cameras AS c ON c.camera_id = z.camera_id
                WHERE z.zone_id = ? AND z.deleted_at IS NULL AND c.deleted_at IS NULL
                """,
                (zone_id,),
            ).fetchone()
            if current is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Zone not found.",
                )

            lot_id = str(current["lot_id"])
            camera_id = str(current["camera_id"])
            open_violations = conn.execute(
                """
                SELECT violation_id, camera_id, zone_id, started_at, duration_sec
                FROM violations
                WHERE zone_id = ? AND ended_at IS NULL
                """,
                (zone_id,),
            ).fetchall()
            closed_violations: list[dict[str, Any]] = []
            for vio in open_violations:
                ended_at = max(str(vio["started_at"]), now)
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
                closed_violations.append(
                    {
                        "violation_id": str(vio["violation_id"]),
                        "camera_id": vio["camera_id"],
                        "zone_id": vio["zone_id"],
                        "ended_at": ended_at,
                        "termination_reason": "CAMERA_OFFLINE",
                        "duration_sec": new_duration,
                    }
                )

            conn.execute(
                """
                UPDATE zones
                SET deleted_at = ?,
                    updated_at = ?
                WHERE zone_id = ? AND deleted_at IS NULL
                """,
                (now, now, zone_id),
            )
            self._db.bump_config_version(conn, now)
            return ZoneDeleteResult(
                lot_id=lot_id,
                camera_id=camera_id,
                closed_violations=closed_violations,
            )
