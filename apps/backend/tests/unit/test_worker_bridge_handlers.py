"""Unit tests for worker_bridge in-transaction event handlers and exhaustive dispatcher."""

from __future__ import annotations

import base64
import json
import sqlite3
from pathlib import Path

import pytest

from apps.backend.core.db import DatabaseManager
from apps.backend.core.errors import AppError
from apps.backend.core.snapshot_storage import SnapshotStorage
from apps.backend.core.state_lifecycle import upsert_slot_states_in_tx
from apps.backend.domains.worker_bridge.event_handlers import (
    BatchEventContext,
    BatchTxEffects,
    dispatch_worker_event,
    handle_connectivity_change,
    handle_eof_loop_reset,
    handle_stream_error,
    handle_violation_opened,
)
from apps.backend.domains.worker_bridge.schemas import (
    AnonymizedSnapshotPayload,
    ConnectivityChangeEvent,
    EofLoopResetEvent,
    SlotStateItem,
    SlotStatesSyncEvent,
    StreamErrorEvent,
    ViolationEndedEvent,
    ViolationOpenedEvent,
    ViolationUpdatedEvent,
)

_RECT_JSON = json.dumps([[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]])
_SAMPLE_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_SAMPLE_JPEG_B64 = base64.b64encode(_SAMPLE_JPEG_BYTES).decode("ascii")


@pytest.fixture()
def handler_env(tmp_path: Path) -> tuple[DatabaseManager, SnapshotStorage]:
    db = DatabaseManager(tmp_path / "worker_bridge_handlers.db")
    db.initialize()
    storage = SnapshotStorage(tmp_path / "snapshots")
    return db, storage


def _seed_camera(
    conn: sqlite3.Connection,
    camera_id: str,
    name: str,
    *,
    connectivity: str = "ONLINE",
    now: str = "2026-12-29T10:00:00Z",
) -> None:
    conn.execute(
        """
        INSERT INTO cameras (
            camera_id, lot_id, name, source_type, source_uri,
            loop_enabled, enabled, connectivity, created_at, updated_at
        ) VALUES (?, 'default-lot', ?, 'VIDEO_FILE', 'data/sample.mp4', 1, 1, ?, ?, ?)
        """,
        (camera_id, name, connectivity, now, now),
    )


def _seed_zone(
    conn: sqlite3.Connection,
    zone_id: str,
    camera_id: str,
    label: str,
    zone_type: str,
    *,
    threshold: int | None = None,
    now: str = "2026-12-29T10:00:00Z",
) -> None:
    conn.execute(
        """
        INSERT INTO zones (
            zone_id, camera_id, label, zone_type, polygon_json,
            violation_threshold_sec, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (zone_id, camera_id, label, zone_type, _RECT_JSON, threshold, now, now),
    )


def _make_violation_opened_event(
    *,
    event_id: str = "evt-open-1",
    violation_id: str = "vio-1",
    zone_id: str = "np-1",
    snapshot_id: str = "snap-1",
    occurred_at: str = "2026-12-29T10:01:00Z",
    started_at: str = "2026-12-29T10:00:00Z",
    detected_at: str = "2026-12-29T10:01:00Z",
    duration_sec: int = 60,
) -> ViolationOpenedEvent:
    return ViolationOpenedEvent(
        event_id=event_id,
        event_type="VIOLATION_OPENED",
        occurred_at=occurred_at,
        violation_id=violation_id,
        zone_id=zone_id,
        started_at=started_at,
        detected_at=detected_at,
        duration_sec=duration_sec,
        snapshot=AnonymizedSnapshotPayload(
            snapshot_id=snapshot_id,
            captured_at=occurred_at,
            anonymized=True,
            mime_type="image/jpeg",
            image_base64=_SAMPLE_JPEG_B64,
        ),
    )


def test_handle_violation_opened_persists_skips_dups_and_raises_decode_error(
    handler_env: tuple[DatabaseManager, SnapshotStorage],
) -> None:
    db, storage = handler_env
    t0 = "2026-12-29T10:00:00Z"

    with db.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cong A", now=t0)
        _seed_zone(conn, "np-1", "cam-1", "NP-01", "NO_PARKING", threshold=60, now=t0)
        _seed_zone(conn, "np-2", "cam-1", "NP-02", "NO_PARKING", threshold=60, now=t0)

        event = _make_violation_opened_event()
        ctx = BatchEventContext(
            camera_id="cam-1",
            camera_name="Cong A",
            effective_last_frame_at=event.occurred_at,
            ttl_days=14,
            decoded_snapshots={event.event_id: _SAMPLE_JPEG_BYTES},
            snapshot_storage=storage,
        )
        effects = BatchTxEffects()
        handle_violation_opened(conn, event, ctx, effects)

        assert effects.need_quota_check is True
        assert len(effects.saved_files) == 1
        assert Path(effects.saved_files[0]).is_file()
        assert len(effects.pending_sse) == 1
        sse_name, sse_payload = effects.pending_sse[0]
        assert sse_name == "violation_opened"
        vio = sse_payload["violation"]
        assert vio["violation_id"] == "vio-1"
        assert vio["camera_id"] == "cam-1"
        assert vio["zone_id"] == "np-1"
        assert vio["camera_name_snapshot"] == "Cong A"
        assert vio["zone_label_snapshot"] == "NP-01"
        assert vio["status"] == "OPEN"
        assert vio["snapshot"] == {
            "snapshot_id": "snap-1",
            "captured_at": "2026-12-29T10:01:00Z",
            "anonymized": True,
            "expires_at": "2027-01-12T10:01:00Z",
            "storage_status": "ACTIVE",
            "image_url": "/api/v1/snapshots/snap-1/image",
            "deleted_at": None,
        }

        # Duplicate violation_id and duplicate open zone must be skipped without writing files.
        dup_id_event = _make_violation_opened_event(
            event_id="evt-dup-id",
            violation_id="vio-1",
            zone_id="np-2",
            snapshot_id="snap-dup-id",
        )
        dup_zone_event = _make_violation_opened_event(
            event_id="evt-dup-zone",
            violation_id="vio-2",
            zone_id="np-1",
            snapshot_id="snap-dup-zone",
        )
        dup_ctx = BatchEventContext(
            camera_id="cam-1",
            camera_name="Cong A",
            effective_last_frame_at=event.occurred_at,
            ttl_days=14,
            decoded_snapshots={
                dup_id_event.event_id: _SAMPLE_JPEG_BYTES,
                dup_zone_event.event_id: _SAMPLE_JPEG_BYTES,
            },
            snapshot_storage=storage,
        )
        handle_violation_opened(conn, dup_id_event, dup_ctx, effects)
        handle_violation_opened(conn, dup_zone_event, dup_ctx, effects)
        assert len(effects.saved_files) == 1
        assert len(effects.pending_sse) == 1
        assert list(storage.snapshots_dir.glob("*.jpg")) == [Path(effects.saved_files[0])]

        # Pre-decoded AppError must raise before saving any file to disk or inserting DB rows.
        bad_event = _make_violation_opened_event(
            event_id="evt-bad-jpeg",
            violation_id="vio-bad",
            zone_id="np-2",
            snapshot_id="snap-bad",
        )
        bad_err = AppError(
            status_code=422,
            error_code="VALIDATION_ERROR",
            message="Invalid JPEG.",
        )
        bad_ctx = BatchEventContext(
            camera_id="cam-1",
            camera_name="Cong A",
            effective_last_frame_at=bad_event.occurred_at,
            ttl_days=14,
            decoded_snapshots={bad_event.event_id: bad_err},
            snapshot_storage=storage,
        )
        with pytest.raises(AppError) as exc_info:
            handle_violation_opened(conn, bad_event, bad_ctx, effects)
        assert exc_info.value is bad_err
        assert not (storage.snapshots_dir / "snap-bad.jpg").exists()

    with db.connection() as conn:
        vio_count = conn.execute("SELECT COUNT(*) FROM violations").fetchone()[0]
        snap_count = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    assert vio_count == 1
    assert snap_count == 1


def test_handle_connectivity_change_offline_and_online(
    handler_env: tuple[DatabaseManager, SnapshotStorage],
) -> None:
    db, storage = handler_env
    t0 = "2026-12-29T10:00:00Z"
    t_last = "2026-12-29T10:02:00Z"
    t_off = "2026-12-29T10:03:00Z"
    t_on = "2026-12-29T10:04:00Z"

    with db.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cong A", connectivity="ONLINE", now=t0)
        _seed_zone(conn, "slot-1", "cam-1", "A-01", "PARKING_SLOT", now=t0)
        _seed_zone(conn, "np-1", "cam-1", "NP-01", "NO_PARKING", threshold=60, now=t0)
        upsert_slot_states_in_tx(conn, slots=[("slot-1", "OCCUPIED", 0.92, t0)])

        open_evt = _make_violation_opened_event(
            event_id="evt-open",
            violation_id="vio-open",
            zone_id="np-1",
            snapshot_id="snap-open",
            started_at=t0,
            detected_at="2026-12-29T10:01:00Z",
            occurred_at="2026-12-29T10:01:00Z",
            duration_sec=60,
        )
        ctx = BatchEventContext(
            camera_id="cam-1",
            camera_name="Cong A",
            effective_last_frame_at=t_last,
            ttl_days=14,
            decoded_snapshots={open_evt.event_id: _SAMPLE_JPEG_BYTES},
            snapshot_storage=storage,
        )
        handle_violation_opened(conn, open_evt, ctx, BatchTxEffects())

        offline_effects = BatchTxEffects()
        offline_evt = ConnectivityChangeEvent(
            event_id="evt-off",
            event_type="CONNECTIVITY_CHANGE",
            occurred_at=t_off,
            previous_connectivity="ONLINE",
            new_connectivity="OFFLINE",
            message="Lost stream rtsp://admin:supersecret@192.168.1.10:554/stream1",
        )
        handle_connectivity_change(conn, offline_evt, ctx, offline_effects)

        assert offline_effects.clear_frame_buffer is True
        event_names = [name for name, _ in offline_effects.pending_sse]
        assert event_names == [
            "slot_states_updated",
            "violation_ended",
            "camera_connectivity_changed",
        ]
        assert offline_effects.pending_sse[0][1]["slots"] == [
            {
                "zone_id": "slot-1",
                "status": "UNKNOWN",
                "confidence": None,
                "updated_at": t_off,
            }
        ]
        assert offline_effects.pending_sse[1][1] == {
            "violation_id": "vio-open",
            "camera_id": "cam-1",
            "zone_id": "np-1",
            "ended_at": t_last,
            "termination_reason": "CAMERA_OFFLINE",
            "duration_sec": 120,
        }

        online_effects = BatchTxEffects()
        online_evt = ConnectivityChangeEvent(
            event_id="evt-on",
            event_type="CONNECTIVITY_CHANGE",
            occurred_at=t_on,
            previous_connectivity="OFFLINE",
            new_connectivity="ONLINE",
            message="Reconnected rtsp://admin:supersecret@192.168.1.10:554/stream1",
        )
        handle_connectivity_change(conn, online_evt, ctx, online_effects)
        assert online_effects.clear_frame_buffer is False
        assert online_effects.pending_sse == [
            (
                "camera_connectivity_changed",
                {
                    "camera_id": "cam-1",
                    "previous_connectivity": "OFFLINE",
                    "new_connectivity": "ONLINE",
                    "occurred_at": t_on,
                },
            )
        ]

    with db.connection() as conn:
        cam_row = conn.execute(
            "SELECT connectivity FROM cameras WHERE camera_id = 'cam-1'"
        ).fetchone()
        slot_row = conn.execute(
            "SELECT status, confidence FROM slot_states WHERE zone_id = 'slot-1'"
        ).fetchone()
        vio_row = conn.execute(
            """
            SELECT ended_at, termination_reason, duration_sec
            FROM violations
            WHERE violation_id = 'vio-open'
            """
        ).fetchone()
        logs = conn.execute(
            """
            SELECT event_type, new_connectivity, message
            FROM camera_status_logs
            ORDER BY log_id ASC
            """
        ).fetchall()

    assert cam_row is not None and cam_row["connectivity"] == "ONLINE"
    assert slot_row is not None
    assert (slot_row["status"], slot_row["confidence"]) == ("UNKNOWN", None)
    assert vio_row is not None and (
        vio_row["ended_at"],
        vio_row["termination_reason"],
        vio_row["duration_sec"],
    ) == (t_last, "CAMERA_OFFLINE", 120)
    assert len(logs) == 2
    assert all(log["event_type"] == "CONNECTIVITY_CHANGE" for log in logs)
    assert all("supersecret" not in str(log["message"]) for log in logs)
    assert all("***" in str(log["message"]) for log in logs)


def test_handle_stream_error_and_eof_loop_reset_mask_secrets(
    handler_env: tuple[DatabaseManager, SnapshotStorage],
) -> None:
    db, storage = handler_env
    t0 = "2026-12-29T10:00:00Z"
    t1 = "2026-12-29T10:01:00Z"
    t2 = "2026-12-29T10:02:00Z"

    with db.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cong A", now=t0)
        ctx = BatchEventContext(
            camera_id="cam-1",
            camera_name="Cong A",
            effective_last_frame_at=t0,
            ttl_days=14,
            decoded_snapshots={},
            snapshot_storage=storage,
        )
        effects = BatchTxEffects()

        handle_stream_error(
            conn,
            StreamErrorEvent(
                event_id="evt-err",
                event_type="STREAM_ERROR",
                occurred_at=t1,
                error_code="RTSP_TIMEOUT",
                message="Timeout opening rtsp://user:topsecret99@10.0.0.5:554/ch1",
            ),
            ctx,
            effects,
        )
        handle_eof_loop_reset(
            conn,
            EofLoopResetEvent(
                event_id="evt-eof",
                event_type="EOF_LOOP_RESET",
                occurred_at=t2,
                loop_count=2,
                message="EOF reached on rtsp://user:topsecret99@10.0.0.5:554/ch1",
            ),
            ctx,
            effects,
        )

    assert effects.pending_sse == []
    with db.connection() as conn:
        cam_err = conn.execute(
            "SELECT last_error_message FROM cameras WHERE camera_id = 'cam-1'"
        ).fetchone()
        logs = conn.execute(
            "SELECT event_type, message FROM camera_status_logs ORDER BY log_id ASC"
        ).fetchall()

    assert cam_err is not None
    assert "topsecret99" not in str(cam_err["last_error_message"])
    assert "***" in str(cam_err["last_error_message"])
    assert [(str(r["event_type"]), "topsecret99" in str(r["message"])) for r in logs] == [
        ("STREAM_ERROR", False),
        ("EOF_LOOP_RESET", False),
    ]
    assert all("***" in str(r["message"]) for r in logs)


def test_dispatch_worker_event_accumulates_multiple_event_types(
    handler_env: tuple[DatabaseManager, SnapshotStorage],
) -> None:
    db, storage = handler_env
    t0 = "2026-12-29T10:00:00Z"
    t1 = "2026-12-29T10:01:00Z"
    t2 = "2026-12-29T10:02:00Z"
    t3 = "2026-12-29T10:03:00Z"

    with db.write_transaction() as conn:
        _seed_camera(conn, "cam-1", "Cong A", now=t0)
        _seed_zone(conn, "slot-1", "cam-1", "A-01", "PARKING_SLOT", now=t0)
        _seed_zone(conn, "np-1", "cam-1", "NP-01", "NO_PARKING", threshold=60, now=t0)

        open_evt = _make_violation_opened_event(
            event_id="evt-2",
            violation_id="vio-dispatch",
            zone_id="np-1",
            snapshot_id="snap-dispatch",
            started_at=t0,
            detected_at=t1,
            occurred_at=t1,
            duration_sec=60,
        )
        events = [
            SlotStatesSyncEvent(
                event_id="evt-1",
                event_type="SLOT_STATES_SYNC",
                occurred_at=t1,
                slots=[
                    SlotStateItem(
                        zone_id="slot-1",
                        status="OCCUPIED",
                        confidence=0.88,
                        updated_at=t1,
                    ),
                    SlotStateItem(
                        zone_id="slot-unknown-ignored",
                        status="EMPTY",
                        confidence=None,
                        updated_at=t1,
                    ),
                ],
            ),
            open_evt,
            ViolationUpdatedEvent(
                event_id="evt-3",
                event_type="VIOLATION_UPDATED",
                occurred_at=t2,
                violation_id="vio-dispatch",
                zone_id="np-1",
                duration_sec=120,
            ),
            ViolationEndedEvent(
                event_id="evt-4",
                event_type="VIOLATION_ENDED",
                occurred_at=t3,
                violation_id="vio-dispatch",
                zone_id="np-1",
                ended_at=t3,
                termination_reason="VEHICLE_LEFT",
                duration_sec=180,
            ),
            StreamErrorEvent(
                event_id="evt-5",
                event_type="STREAM_ERROR",
                occurred_at=t3,
                error_code="DECODE_WARN",
                message="Frame dropped once",
            ),
            EofLoopResetEvent(
                event_id="evt-6",
                event_type="EOF_LOOP_RESET",
                occurred_at=t3,
                loop_count=1,
                message="Loop restarted",
            ),
            ConnectivityChangeEvent(
                event_id="evt-7",
                event_type="CONNECTIVITY_CHANGE",
                occurred_at=t3,
                previous_connectivity="ONLINE",
                new_connectivity="ONLINE",
                message="Steady",
            ),
        ]

        ctx = BatchEventContext(
            camera_id="cam-1",
            camera_name="Cong A",
            effective_last_frame_at=t3,
            ttl_days=14,
            decoded_snapshots={open_evt.event_id: _SAMPLE_JPEG_BYTES},
            snapshot_storage=storage,
        )
        effects = BatchTxEffects()
        for evt in events:
            dispatch_worker_event(conn, evt, ctx, effects)

    assert effects.need_quota_check is True
    assert effects.clear_frame_buffer is False
    assert len(effects.saved_files) == 1
    assert [name for name, _ in effects.pending_sse] == [
        "slot_states_updated",
        "violation_opened",
        "violation_updated",
        "violation_ended",
        "camera_connectivity_changed",
    ]
    assert len(effects.pending_sse[0][1]["slots"]) == 1
    assert effects.pending_sse[2][1]["duration_sec"] == 120
    assert effects.pending_sse[3][1]["termination_reason"] == "VEHICLE_LEFT"
    assert effects.pending_sse[3][1]["duration_sec"] == 180

    with db.connection() as conn:
        slot_row = conn.execute(
            "SELECT status, confidence FROM slot_states WHERE zone_id = 'slot-1'"
        ).fetchone()
        vio_row = conn.execute(
            """
            SELECT ended_at, termination_reason, duration_sec
            FROM violations
            WHERE violation_id = 'vio-dispatch'
            """
        ).fetchone()
        log_types = [
            str(r["event_type"])
            for r in conn.execute("SELECT event_type FROM camera_status_logs ORDER BY log_id ASC")
        ]
    assert slot_row is not None and slot_row["status"] == "OCCUPIED"
    assert vio_row is not None and (
        vio_row["ended_at"],
        vio_row["termination_reason"],
        vio_row["duration_sec"],
    ) == (t3, "VEHICLE_LEFT", 180)
    assert log_types == ["STREAM_ERROR", "EOF_LOOP_RESET", "CONNECTIVITY_CHANGE"]
