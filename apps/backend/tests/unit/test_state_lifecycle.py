"""Unit tests for consolidated SQLite lifecycle helpers in state_lifecycle.py."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from apps.backend.core.db import DatabaseManager
from apps.backend.core.state_lifecycle import (
    close_open_violations_for_camera_in_tx,
    close_open_violations_for_zone_in_tx,
    create_initial_slot_state_in_tx,
    reset_camera_slots_unknown_in_tx,
    reset_zone_slot_unknown_in_tx,
    upsert_slot_states_in_tx,
)

_RECT_JSON = json.dumps([[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]])


@pytest.fixture()
def db_manager(tmp_path: Path) -> DatabaseManager:
    db = DatabaseManager(tmp_path / "state_lifecycle.db")
    db.initialize()
    return db


def _seed_camera(
    conn: sqlite3.Connection,
    camera_id: str,
    name: str,
    *,
    now: str = "2026-12-29T10:00:00Z",
) -> None:
    conn.execute(
        """
        INSERT INTO cameras (
            camera_id, lot_id, name, source_type, source_uri,
            loop_enabled, enabled, connectivity, created_at, updated_at
        ) VALUES (?, 'default-lot', ?, 'VIDEO_FILE', 'data/sample.mp4', 1, 1, 'ONLINE', ?, ?)
        """,
        (camera_id, name, now, now),
    )


def _seed_zone(
    conn: sqlite3.Connection,
    zone_id: str,
    camera_id: str,
    label: str,
    zone_type: str,
    *,
    threshold: int | None = None,
    deleted_at: str | None = None,
    now: str = "2026-12-29T10:00:00Z",
) -> None:
    conn.execute(
        """
        INSERT INTO zones (
            zone_id, camera_id, label, zone_type, polygon_json,
            violation_threshold_sec, created_at, updated_at, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (zone_id, camera_id, label, zone_type, _RECT_JSON, threshold, now, now, deleted_at),
    )


def _seed_violation(
    conn: sqlite3.Connection,
    violation_id: str,
    camera_id: str,
    zone_id: str,
    *,
    started_at: str,
    detected_at: str | None = None,
    ended_at: str | None = None,
    termination_reason: str | None = None,
    duration_sec: int = 60,
    status: str = "OPEN",
    acknowledged_at: str | None = None,
    resolved_at: str | None = None,
    now: str = "2026-12-29T10:00:00Z",
) -> None:
    conn.execute(
        """
        INSERT INTO violations (
            violation_id, camera_id, zone_id, camera_name_snapshot, zone_label_snapshot,
            started_at, detected_at, ended_at, termination_reason, duration_sec,
            status, acknowledged_at, resolved_at, created_at, updated_at
        ) VALUES (?, ?, ?, 'Cam', 'NP', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            violation_id,
            camera_id,
            zone_id,
            started_at,
            detected_at or started_at,
            ended_at,
            termination_reason,
            duration_sec,
            status,
            acknowledged_at,
            resolved_at,
            now,
            now,
        ),
    )


def test_create_initial_and_upsert_slot_states(db_manager: DatabaseManager) -> None:
    t0 = "2026-12-29T10:00:00Z"
    t1 = "2026-12-29T10:01:00Z"
    t2 = "2026-12-29T10:02:00Z"

    with db_manager.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cam 1", now=t0)
        _seed_zone(conn, "z-slot-1", "cam-1", "A-01", "PARKING_SLOT", now=t0)
        _seed_zone(conn, "z-slot-2", "cam-1", "A-02", "PARKING_SLOT", now=t0)

        create_initial_slot_state_in_tx(conn, zone_id="z-slot-1", now=t0)
        row1 = conn.execute(
            "SELECT status, confidence, updated_at FROM slot_states WHERE zone_id = ?",
            ("z-slot-1",),
        ).fetchone()
        assert row1 is not None
        assert (row1["status"], row1["confidence"], row1["updated_at"]) == ("UNKNOWN", None, t0)

        # Empty sequence is a safe no-op.
        upsert_slot_states_in_tx(conn, slots=[])

        # Upsert updates existing row and inserts missing row atomically.
        upsert_slot_states_in_tx(
            conn,
            slots=[
                ("z-slot-1", "OCCUPIED", 0.91, t1),
                ("z-slot-2", "EMPTY", None, t1),
            ],
        )
        upsert_slot_states_in_tx(
            conn,
            slots=[("z-slot-2", "OCCUPIED", 0.85, t2)],
        )

    with db_manager.connection() as conn:
        rows = {
            str(r["zone_id"]): (r["status"], r["confidence"], r["updated_at"])
            for r in conn.execute("SELECT zone_id, status, confidence, updated_at FROM slot_states")
        }
    assert rows["z-slot-1"] == ("OCCUPIED", pytest.approx(0.91), t1)
    assert rows["z-slot-2"] == ("OCCUPIED", pytest.approx(0.85), t2)


def test_reset_camera_slots_unknown_filters_active_parking_slots(
    db_manager: DatabaseManager,
) -> None:
    t0 = "2026-12-29T10:00:00Z"
    t1 = "2026-12-29T10:05:00Z"

    with db_manager.write_transaction() as conn:
        _seed_camera(conn, "cam-empty", "Cam Empty", now=t0)
        assert (
            reset_camera_slots_unknown_in_tx(conn, camera_id="cam-empty", now=t1)
            is None
        )

        _seed_camera(conn, "cam-1", "Cam 1", now=t0)
        _seed_camera(conn, "cam-2", "Cam 2", now=t0)
        _seed_zone(conn, "z-1a", "cam-1", "A-01", "PARKING_SLOT", now=t0)
        _seed_zone(conn, "z-1b", "cam-1", "A-02", "PARKING_SLOT", now=t0)
        _seed_zone(conn, "z-1del", "cam-1", "A-DEL", "PARKING_SLOT", deleted_at=t0, now=t0)
        _seed_zone(conn, "z-1np", "cam-1", "NP-01", "NO_PARKING", threshold=60, now=t0)
        _seed_zone(conn, "z-2a", "cam-2", "B-01", "PARKING_SLOT", now=t0)

        upsert_slot_states_in_tx(
            conn,
            slots=[
                ("z-1a", "OCCUPIED", 0.9, t0),
                ("z-1b", "EMPTY", None, t0),
                ("z-1del", "OCCUPIED", 0.8, t0),
                ("z-2a", "OCCUPIED", 0.95, t0),
            ],
        )

        event = reset_camera_slots_unknown_in_tx(conn, camera_id="cam-1", now=t1)

    assert event is not None
    assert event["camera_id"] == "cam-1"
    assert event["updated_at"] == t1
    returned_ids = {s["zone_id"] for s in event["slots"]}
    assert returned_ids == {"z-1a", "z-1b"}
    assert all(
        s["status"] == "UNKNOWN" and s["confidence"] is None and s["updated_at"] == t1
        for s in event["slots"]
    )

    with db_manager.connection() as conn:
        states = {
            str(r["zone_id"]): (r["status"], r["confidence"], r["updated_at"])
            for r in conn.execute("SELECT zone_id, status, confidence, updated_at FROM slot_states")
        }
    assert states["z-1a"] == ("UNKNOWN", None, t1)
    assert states["z-1b"] == ("UNKNOWN", None, t1)
    # Soft-deleted slot and other camera's slot must remain untouched.
    assert states["z-1del"] == ("OCCUPIED", pytest.approx(0.8), t0)
    assert states["z-2a"] == ("OCCUPIED", pytest.approx(0.95), t0)


def test_reset_zone_slot_unknown_existing_and_missing(db_manager: DatabaseManager) -> None:
    t0 = "2026-12-29T10:00:00Z"
    t1 = "2026-12-29T10:03:00Z"

    with db_manager.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cam 1", now=t0)
        _seed_zone(conn, "z-1", "cam-1", "A-01", "PARKING_SLOT", now=t0)
        upsert_slot_states_in_tx(conn, slots=[("z-1", "OCCUPIED", 0.88, t0)])

        missing_event = reset_zone_slot_unknown_in_tx(
            conn,
            camera_id="cam-1",
            zone_id="z-does-not-exist",
            now=t1,
        )
        assert missing_event is None

        event = reset_zone_slot_unknown_in_tx(
            conn,
            camera_id="cam-1",
            zone_id="z-1",
            now=t1,
        )

    assert event == {
        "camera_id": "cam-1",
        "updated_at": t1,
        "slots": [
            {
                "zone_id": "z-1",
                "status": "UNKNOWN",
                "confidence": None,
                "updated_at": t1,
            }
        ],
    }
    with db_manager.connection() as conn:
        row = conn.execute(
            "SELECT status, confidence, updated_at FROM slot_states WHERE zone_id = ?",
            ("z-1",),
        ).fetchone()
    assert row is not None
    assert (row["status"], row["confidence"], row["updated_at"]) == ("UNKNOWN", None, t1)


def test_close_open_violations_for_camera_clamps_and_preserves_status(
    db_manager: DatabaseManager,
) -> None:
    t0 = "2026-12-29T10:00:00Z"
    t_now = "2026-12-29T10:05:00Z"

    with db_manager.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cam 1", now=t0)
        _seed_zone(conn, "np-1", "cam-1", "NP-01", "NO_PARKING", threshold=60, now=t0)
        _seed_zone(conn, "np-2", "cam-1", "NP-02", "NO_PARKING", threshold=60, now=t0)
        _seed_zone(conn, "np-3", "cam-1", "NP-03", "NO_PARKING", threshold=60, now=t0)

        # Open & OPEN status: normal progression (base_ended_at > started_at)
        _seed_violation(
            conn,
            "vio-open",
            "cam-1",
            "np-1",
            started_at="2026-12-29T10:00:00Z",
            detected_at="2026-12-29T10:01:00Z",
            duration_sec=60,
            status="OPEN",
            now=t0,
        )
        # Open & ACKNOWLEDGED status: base_ended_at < started_at -> must clamp to started_at
        _seed_violation(
            conn,
            "vio-ack",
            "cam-1",
            "np-2",
            started_at="2026-12-29T10:04:00Z",
            detected_at="2026-12-29T10:04:30Z",
            duration_sec=75,
            status="ACKNOWLEDGED",
            acknowledged_at="2026-12-29T10:04:40Z",
            now=t0,
        )
        # Already closed violation: must remain unchanged
        _seed_violation(
            conn,
            "vio-closed",
            "cam-1",
            "np-3",
            started_at="2026-12-29T09:50:00Z",
            detected_at="2026-12-29T09:51:00Z",
            ended_at="2026-12-29T09:55:00Z",
            termination_reason="VEHICLE_LEFT",
            duration_sec=300,
            status="RESOLVED",
            resolved_at="2026-12-29T09:56:00Z",
            now=t0,
        )

        closed = close_open_violations_for_camera_in_tx(
            conn,
            camera_id="cam-1",
            base_ended_at="2026-12-29T10:02:00Z",
            now=t_now,
            termination_reason="CAMERA_OFFLINE",
        )

    by_id = {e["violation_id"]: e for e in closed}
    assert set(by_id) == {"vio-open", "vio-ack"}
    assert by_id["vio-open"] == {
        "violation_id": "vio-open",
        "camera_id": "cam-1",
        "zone_id": "np-1",
        "ended_at": "2026-12-29T10:02:00Z",
        "termination_reason": "CAMERA_OFFLINE",
        "duration_sec": 120,
    }
    assert by_id["vio-ack"] == {
        "violation_id": "vio-ack",
        "camera_id": "cam-1",
        "zone_id": "np-2",
        "ended_at": "2026-12-29T10:04:00Z",
        "termination_reason": "CAMERA_OFFLINE",
        "duration_sec": 75,
    }

    with db_manager.connection() as conn:
        rows = {
            str(r["violation_id"]): dict(r)
            for r in conn.execute(
                """
                SELECT violation_id, ended_at, termination_reason, duration_sec, status, updated_at
                FROM violations
                """
            )
        }
    assert rows["vio-open"]["status"] == "OPEN"
    assert rows["vio-open"]["updated_at"] == t_now
    assert rows["vio-ack"]["status"] == "ACKNOWLEDGED"
    assert rows["vio-ack"]["ended_at"] == "2026-12-29T10:04:00Z"
    assert rows["vio-ack"]["updated_at"] == t_now
    # Previously closed violation untouched
    assert rows["vio-closed"]["ended_at"] == "2026-12-29T09:55:00Z"
    assert rows["vio-closed"]["termination_reason"] == "VEHICLE_LEFT"
    assert rows["vio-closed"]["duration_sec"] == 300
    assert rows["vio-closed"]["status"] == "RESOLVED"
    assert rows["vio-closed"]["updated_at"] == t0


def test_close_open_violations_for_zone_both_termination_reasons(
    db_manager: DatabaseManager,
) -> None:
    t0 = "2026-12-29T10:00:00Z"
    t_edit = "2026-12-29T10:03:00Z"
    t_del = "2026-12-29T10:04:00Z"

    with db_manager.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cam 1", now=t0)
        _seed_zone(conn, "np-edit", "cam-1", "NP-EDIT", "NO_PARKING", threshold=60, now=t0)
        _seed_zone(conn, "np-del", "cam-1", "NP-DEL", "NO_PARKING", threshold=60, now=t0)

        _seed_violation(
            conn,
            "vio-edit",
            "cam-1",
            "np-edit",
            started_at="2026-12-29T10:00:00Z",
            detected_at="2026-12-29T10:01:00Z",
            duration_sec=60,
            status="OPEN",
            now=t0,
        )
        _seed_violation(
            conn,
            "vio-del",
            "cam-1",
            "np-del",
            started_at="2026-12-29T10:00:00Z",
            detected_at="2026-12-29T10:01:00Z",
            duration_sec=60,
            status="ACKNOWLEDGED",
            acknowledged_at="2026-12-29T10:01:30Z",
            now=t0,
        )

        closed_edit = close_open_violations_for_zone_in_tx(
            conn,
            zone_id="np-edit",
            now=t_edit,
            termination_reason="VEHICLE_LEFT",
        )
        closed_del = close_open_violations_for_zone_in_tx(
            conn,
            zone_id="np-del",
            now=t_del,
            termination_reason="CAMERA_OFFLINE",
        )

    assert closed_edit == [
        {
            "violation_id": "vio-edit",
            "camera_id": "cam-1",
            "zone_id": "np-edit",
            "ended_at": t_edit,
            "termination_reason": "VEHICLE_LEFT",
            "duration_sec": 180,
        }
    ]
    assert closed_del == [
        {
            "violation_id": "vio-del",
            "camera_id": "cam-1",
            "zone_id": "np-del",
            "ended_at": t_del,
            "termination_reason": "CAMERA_OFFLINE",
            "duration_sec": 240,
        }
    ]

    with db_manager.connection() as conn:
        rows = {
            str(r["violation_id"]): (r["termination_reason"], r["ended_at"], r["status"])
            for r in conn.execute(
                "SELECT violation_id, termination_reason, ended_at, status FROM violations"
            )
        }
    assert rows["vio-edit"] == ("VEHICLE_LEFT", t_edit, "OPEN")
    assert rows["vio-del"] == ("CAMERA_OFFLINE", t_del, "ACKNOWLEDGED")
