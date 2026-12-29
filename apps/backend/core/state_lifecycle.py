"""Consolidated in-transaction lifecycle helpers for slot_states and violations."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any, Literal

from .time_utils import compute_duration_sec


def reset_camera_slots_unknown_in_tx(
    conn: sqlite3.Connection,
    *,
    camera_id: str,
    now: str,
) -> dict[str, Any] | None:
    """Reset all active PARKING_SLOT states for a camera to UNKNOWN inside an active tx."""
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
            SELECT zone_id
            FROM zones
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
                "zone_id": str(r["zone_id"]),
                "status": "UNKNOWN",
                "confidence": None,
                "updated_at": now,
            }
            for r in slot_rows
        ],
    }


def reset_zone_slot_unknown_in_tx(
    conn: sqlite3.Connection,
    *,
    camera_id: str,
    zone_id: str,
    now: str,
) -> dict[str, Any] | None:
    """Reset a single PARKING_SLOT state to UNKNOWN inside an active tx."""
    cur = conn.execute(
        """
        UPDATE slot_states
        SET status = 'UNKNOWN',
            confidence = NULL,
            updated_at = ?
        WHERE zone_id = ?
        """,
        (now, zone_id),
    )
    if cur.rowcount == 0:
        return None
    return {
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


def create_initial_slot_state_in_tx(
    conn: sqlite3.Connection,
    *,
    zone_id: str,
    now: str,
) -> None:
    """Insert initial UNKNOWN slot_states row for a newly created PARKING_SLOT zone."""
    conn.execute(
        """
        INSERT INTO slot_states (zone_id, status, confidence, updated_at)
        VALUES (?, 'UNKNOWN', NULL, ?)
        """,
        (zone_id, now),
    )


def upsert_slot_states_in_tx(
    conn: sqlite3.Connection,
    *,
    slots: Sequence[tuple[str, str, float | None, str]],
) -> None:
    """Batch upsert slot_states rows inside an active tx."""
    if not slots:
        return
    conn.executemany(
        """
        INSERT INTO slot_states (zone_id, status, confidence, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(zone_id) DO UPDATE SET
            status = excluded.status,
            confidence = excluded.confidence,
            updated_at = excluded.updated_at
        """,
        slots,
    )


def close_open_violations_for_camera_in_tx(
    conn: sqlite3.Connection,
    *,
    camera_id: str,
    base_ended_at: str,
    now: str,
    termination_reason: Literal["VEHICLE_LEFT", "CAMERA_OFFLINE"] = "CAMERA_OFFLINE",
) -> list[dict[str, Any]]:
    """Close all open violations belonging to a camera inside an active tx."""
    open_violations = conn.execute(
        """
        SELECT violation_id, zone_id, started_at, duration_sec
        FROM violations
        WHERE camera_id = ? AND ended_at IS NULL
        """,
        (camera_id,),
    ).fetchall()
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
                termination_reason = ?,
                duration_sec = ?,
                updated_at = ?
            WHERE violation_id = ? AND ended_at IS NULL
            """,
            (ended_at, termination_reason, new_duration, now, vio["violation_id"]),
        )
        closed.append(
            {
                "violation_id": str(vio["violation_id"]),
                "camera_id": camera_id,
                "zone_id": vio["zone_id"],
                "ended_at": ended_at,
                "termination_reason": termination_reason,
                "duration_sec": new_duration,
            }
        )
    return closed


def close_open_violations_for_zone_in_tx(
    conn: sqlite3.Connection,
    *,
    zone_id: str,
    now: str,
    termination_reason: Literal["VEHICLE_LEFT", "CAMERA_OFFLINE"],
) -> list[dict[str, Any]]:
    """Close all open violations for a zone with an explicit termination_reason."""
    open_violations = conn.execute(
        """
        SELECT violation_id, camera_id, zone_id, started_at, duration_sec
        FROM violations
        WHERE zone_id = ? AND ended_at IS NULL
        """,
        (zone_id,),
    ).fetchall()
    closed: list[dict[str, Any]] = []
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
                termination_reason = ?,
                duration_sec = ?,
                updated_at = ?
            WHERE violation_id = ? AND ended_at IS NULL
            """,
            (ended_at, termination_reason, new_duration, now, vio["violation_id"]),
        )
        closed.append(
            {
                "violation_id": str(vio["violation_id"]),
                "camera_id": vio["camera_id"],
                "zone_id": vio["zone_id"],
                "ended_at": ended_at,
                "termination_reason": termination_reason,
                "duration_sec": new_duration,
            }
        )
    return closed
