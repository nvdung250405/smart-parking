"""SQLite read-only repository enforcing BR-05 via SQL VIEWs."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ...core.db import DatabaseManager
from ...core.errors import AppError


def _row_to_camera_summary(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "camera_id": str(row["camera_id"]),
        "lot_id": str(row["lot_id"]),
        "camera_name": str(row["camera_name"]),
        "enabled": bool(row["enabled"]),
        "connectivity": str(row["connectivity"]),
        "last_frame_at": row["last_frame_at"],
        "total_slots": int(row["total_slots"]),
        "empty_slots": int(row["empty_slots"]),
        "occupied_slots": int(row["occupied_slots"]),
        "unknown_slots": int(row["unknown_slots"]),
        "updated_at": row["last_slot_updated_at"],
    }


def _row_to_slot_detail(row: sqlite3.Row) -> dict[str, Any]:
    enabled = int(row["camera_enabled"])
    connectivity = str(row["camera_connectivity"])
    raw_status = row["raw_status"]
    raw_confidence = row["raw_confidence"]

    # BR-05 invariant: offline/disabled cameras or missing states must report UNKNOWN.
    if enabled == 1 and connectivity == "ONLINE" and raw_status in ("EMPTY", "OCCUPIED"):
        effective_status = str(raw_status)
        effective_confidence = float(raw_confidence) if raw_confidence is not None else None
    else:
        effective_status = "UNKNOWN"
        effective_confidence = None

    return {
        "zone_id": str(row["zone_id"]),
        "camera_id": str(row["camera_id"]),
        "label": str(row["label"]),
        "polygon": json.loads(str(row["polygon_json"])),
        "status": effective_status,
        "confidence": effective_confidence,
        "camera_connectivity": connectivity,
        "updated_at": row["slot_updated_at"],
    }


def _latest_updated_at(items: list[dict[str, Any]]) -> str | None:
    timestamps = [item["updated_at"] for item in items if item["updated_at"] is not None]
    return max(timestamps) if timestamps else None


class MonitoringRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_lot_summary(self, lot_id: str) -> dict[str, Any]:
        with self._db.connection() as conn:
            lot_row = conn.execute(
                """
                SELECT lot_id, lot_name, active_cameras, online_cameras,
                       total_slots, empty_slots, occupied_slots, unknown_slots,
                       last_slot_updated_at
                FROM v_lot_occupancy_summary
                WHERE lot_id = ?
                """,
                (lot_id,),
            ).fetchone()
            if lot_row is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Parking lot not found.",
                )

            camera_rows = conn.execute(
                """
                SELECT camera_id, lot_id, camera_name, enabled, connectivity,
                       last_frame_at, total_slots, empty_slots, occupied_slots,
                       unknown_slots, last_slot_updated_at
                FROM v_camera_occupancy_summary
                WHERE lot_id = ?
                ORDER BY camera_id ASC
                """,
                (lot_id,),
            ).fetchall()

        return {
            "lot_id": str(lot_row["lot_id"]),
            "lot_name": str(lot_row["lot_name"]),
            "active_cameras": int(lot_row["active_cameras"]),
            "online_cameras": int(lot_row["online_cameras"]),
            "total_slots": int(lot_row["total_slots"]),
            "empty_slots": int(lot_row["empty_slots"]),
            "occupied_slots": int(lot_row["occupied_slots"]),
            "unknown_slots": int(lot_row["unknown_slots"]),
            "updated_at": lot_row["last_slot_updated_at"],
            "cameras": [_row_to_camera_summary(row) for row in camera_rows],
        }

    def list_lot_slots(
        self,
        lot_id: str,
        *,
        camera_id: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        with self._db.connection() as conn:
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

            query = """
                SELECT
                    z.zone_id,
                    z.camera_id,
                    z.label,
                    z.polygon_json,
                    c.enabled AS camera_enabled,
                    c.connectivity AS camera_connectivity,
                    ss.status AS raw_status,
                    ss.confidence AS raw_confidence,
                    ss.updated_at AS slot_updated_at
                FROM zones AS z
                INNER JOIN cameras AS c ON c.camera_id = z.camera_id
                LEFT JOIN slot_states AS ss ON ss.zone_id = z.zone_id
                WHERE z.deleted_at IS NULL
                  AND z.zone_type = 'PARKING_SLOT'
                  AND c.deleted_at IS NULL
                  AND c.lot_id = ?
            """
            params: list[Any] = [lot_id]
            if camera_id is not None:
                query += " AND c.camera_id = ?"
                params.append(camera_id)
            query += " ORDER BY c.camera_id ASC, z.label ASC, z.zone_id ASC"
            rows = conn.execute(query, params).fetchall()

        items = [_row_to_slot_detail(row) for row in rows]
        if status is not None:
            items = [item for item in items if item["status"] == status]

        return {
            "lot_id": lot_id,
            "updated_at": _latest_updated_at(items),
            "items": items,
        }

    def list_camera_slots(self, camera_id: str) -> dict[str, Any]:
        with self._db.connection() as conn:
            summary_row = conn.execute(
                """
                SELECT camera_id, lot_id, camera_name, enabled, connectivity,
                       last_frame_at, total_slots, empty_slots, occupied_slots,
                       unknown_slots, last_slot_updated_at
                FROM v_camera_occupancy_summary
                WHERE camera_id = ?
                """,
                (camera_id,),
            ).fetchone()
            if summary_row is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Camera not found.",
                )

            slot_rows = conn.execute(
                """
                SELECT
                    z.zone_id,
                    z.camera_id,
                    z.label,
                    z.polygon_json,
                    c.enabled AS camera_enabled,
                    c.connectivity AS camera_connectivity,
                    ss.status AS raw_status,
                    ss.confidence AS raw_confidence,
                    ss.updated_at AS slot_updated_at
                FROM zones AS z
                INNER JOIN cameras AS c ON c.camera_id = z.camera_id
                LEFT JOIN slot_states AS ss ON ss.zone_id = z.zone_id
                WHERE z.deleted_at IS NULL
                  AND z.zone_type = 'PARKING_SLOT'
                  AND c.deleted_at IS NULL
                  AND c.camera_id = ?
                ORDER BY z.label ASC, z.zone_id ASC
                """,
                (camera_id,),
            ).fetchall()

        summary = _row_to_camera_summary(summary_row)
        items = [_row_to_slot_detail(row) for row in slot_rows]
        return {
            "camera_id": summary["camera_id"],
            "lot_id": summary["lot_id"],
            "camera_name": summary["camera_name"],
            "connectivity": summary["connectivity"],
            "last_frame_at": summary["last_frame_at"],
            "updated_at": summary["updated_at"],
            "summary": summary,
            "items": items,
        }
