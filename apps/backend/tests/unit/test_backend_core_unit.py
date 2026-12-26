"""Isolated unit tests for apps/backend/core and pure domain validators."""

from __future__ import annotations

import asyncio
import logging
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from apps.backend.core import frame_buffer as frame_buffer_mod
from apps.backend.core.config import AppSettings
from apps.backend.core.db import DatabaseManager
from apps.backend.core.errors import AppError
from apps.backend.core.event_bus import EventBus
from apps.backend.core.frame_buffer import FrameBuffer
from apps.backend.core.snapshot_storage import SnapshotStorage
from apps.backend.core.supervisor import WorkerSupervisor
from apps.backend.core.time_utils import utc_now_iso, validate_utc_timestamp
from apps.backend.domains.violations.repository import row_to_violation
from apps.backend.domains.zones.geometry import validate_normalized_polygon

FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def test_event_bus_bounded_drop_oldest_filtering_close_and_cap() -> None:
    async def _run() -> None:
        bus = EventBus(maxsize=2, max_subscribers=2)
        async with (
            bus.subscribe(lot_id="lot-1", camera_id="cam-1") as q1,
            bus.subscribe(lot_id="lot-2") as q2,
        ):
            assert bus.subscriber_count() == 2

            with pytest.raises(AppError) as cap_exc:
                async with bus.subscribe(lot_id="lot-1"):
                    pass
            assert cap_exc.value.status_code == 503
            assert cap_exc.value.error_code == "SERVICE_UNAVAILABLE"

            bus.publish("evt", {"n": 1}, lot_id="lot-1", camera_id="cam-1")
            bus.publish("evt", {"n": 2}, lot_id="lot-1", camera_id="cam-1")
            bus.publish("evt", {"n": 3}, lot_id="lot-1", camera_id="cam-1")
            bus.publish("evt", {"n": 99}, lot_id="lot-1", camera_id="cam-other")
            bus.publish("evt", {"n": 200}, lot_id="lot-2", camera_id="cam-2")
            await asyncio.sleep(0)

            first = await asyncio.wait_for(q1.get(), timeout=1.0)
            second = await asyncio.wait_for(q1.get(), timeout=1.0)
            assert first == ("evt", {"n": 2})
            assert second == ("evt", {"n": 3})
            assert q1.empty()

            q2_item = await asyncio.wait_for(q2.get(), timeout=1.0)
            assert q2_item == ("evt", {"n": 200})
            assert q2.empty()

            bus.close_all()
            await asyncio.sleep(0)
            assert await asyncio.wait_for(q1.get(), timeout=1.0) is None
            assert await asyncio.wait_for(q2.get(), timeout=1.0) is None

        assert bus.subscriber_count() == 0

    asyncio.run(_run())


def test_frame_buffer_wait_ttl_close_all_and_viewer_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_now = [100.0]
    monkeypatch.setattr(frame_buffer_mod.time, "monotonic", lambda: fake_now[0])

    fb = FrameBuffer(max_viewers_per_camera=2)
    assert fb.is_stream_needed("cam-1") is False
    fb.mark_snapshot_demand("cam-1", ttl_sec=5.0)
    assert fb.is_stream_needed("cam-1") is True
    fake_now[0] = 106.0
    assert fb.is_stream_needed("cam-1") is False
    monkeypatch.undo()

    with fb.acquire_viewer("cam-1"):
        with fb.acquire_viewer("cam-1"):
            assert fb.get_viewer_count("cam-1") == 2
            with pytest.raises(AppError) as cap_exc:
                with fb.acquire_viewer("cam-1"):
                    pass
            assert cap_exc.value.status_code == 503
            assert cap_exc.value.error_code == "SERVICE_UNAVAILABLE"
    assert fb.get_viewer_count("cam-1") == 0

    async def _run_wait_and_close() -> None:
        seq1 = fb.put_frame("cam-1", FAKE_JPEG)
        assert seq1 == 1
        immediate = await fb.wait_for_next_frame("cam-1", last_seq=0, timeout_sec=1.0)
        assert immediate == (1, FAKE_JPEG)

        wait_task = asyncio.create_task(
            fb.wait_for_next_frame("cam-1", last_seq=1, timeout_sec=5.0)
        )
        await asyncio.sleep(0.02)
        fb.put_frame("cam-1", FAKE_JPEG + b"2")
        result = await asyncio.wait_for(wait_task, timeout=1.0)
        assert result == (2, FAKE_JPEG + b"2")

        close_wait_task = asyncio.create_task(
            fb.wait_for_next_frame("cam-1", last_seq=2, timeout_sec=5.0)
        )
        await asyncio.sleep(0.02)
        fb.close_all()
        closed_result = await asyncio.wait_for(close_wait_task, timeout=1.0)
        assert closed_result is None
        assert await fb.wait_for_next_frame("cam-1", last_seq=0, timeout_sec=1.0) is None

    asyncio.run(_run_wait_and_close())


def test_snapshot_storage_path_traversal_unique_temp_and_orphan_sweep(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "snap.db")
    db.initialize()
    storage = SnapshotStorage(tmp_path / "snapshots")

    for bad_id in ("", "../escape", "sub/file", "bad\\name", "snap with space"):
        with pytest.raises(AppError) as exc:
            storage.save_anonymized_snapshot(bad_id, FAKE_JPEG)
        assert exc.value.status_code == 422

    active_path, active_size = storage.save_anonymized_snapshot("snap-active-1", FAKE_JPEG)
    assert Path(active_path).is_file()
    assert active_size == len(FAKE_JPEG)

    now = utc_now_iso()
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO violations (
                violation_id, camera_id, zone_id, camera_name_snapshot,
                zone_label_snapshot, started_at, detected_at, duration_sec,
                status, created_at, updated_at
            ) VALUES ('vio-1', NULL, NULL, 'Cam', 'NP', ?, ?, 60, 'OPEN', ?, ?)
            """,
            (now, now, now, now),
        )
        conn.execute(
            """
            INSERT INTO snapshots (
                snapshot_id, violation_id, captured_at, anonymized,
                expires_at, storage_status, file_path, file_size_bytes, deleted_at
            ) VALUES ('snap-active-1', 'vio-1', ?, 1, '2027-01-01T00:00:00Z', 'ACTIVE', ?, ?, NULL)
            """,
            (now, active_path, active_size),
        )

    orphan_jpg = storage.snapshots_dir / "orphan-crash.jpg"
    orphan_tmp = storage.snapshots_dir / "snap-partial.deadbeef.jpg.tmp"
    orphan_jpg.write_bytes(FAKE_JPEG)
    orphan_tmp.write_bytes(b"partial")

    removed = storage.sweep_orphan_files(db)
    assert removed == 1
    assert Path(active_path).is_file()
    assert not orphan_jpg.exists()
    assert not orphan_tmp.exists()


def test_supervisor_runtime_rss_clears_when_stopped_and_skips_clean_offline_sse(
    tmp_path: Path,
) -> None:
    db = DatabaseManager(tmp_path / "sup.db")
    db.initialize()
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="t-launch",
        shutdown_token="t-shutdown",
        worker_spawn_enabled=True,
        db_path=db.db_path,
    )
    frame_buffer = FrameBuffer()
    event_bus = EventBus()
    logger = logging.getLogger("test.supervisor.unit")
    supervisor = WorkerSupervisor(
        db=db,
        settings=settings,
        frame_buffer=frame_buffer,
        event_bus=event_bus,
        logger=logger,
        worker_command_factory=lambda _env: [
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
        ],
        max_restarts_per_minute=3,
        backoff_schedule_sec=(0.0, 0.0, 0.0),
    )

    now = utc_now_iso()
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO cameras (
                camera_id, lot_id, name, source_type, source_uri,
                enabled, connectivity, created_at, updated_at
            ) VALUES ('cam-clean-off', 'default-lot', 'Offline Cam', 'VIDEO_FILE', 'a.mp4',
                      1, 'OFFLINE', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO zones (
                zone_id, camera_id, label, zone_type, polygon_json,
                violation_threshold_sec, created_at, updated_at
            ) VALUES ('slot-clean-off', 'cam-clean-off', 'S-1', 'PARKING_SLOT',
                      '[[0.1,0.1],[0.3,0.1],[0.3,0.3]]', NULL, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO slot_states (zone_id, status, confidence, updated_at)
            VALUES ('slot-clean-off', 'UNKNOWN', NULL, ?)
            """,
            (now,),
        )

    try:
        # P3-9: rss_mb is returned while heartbeat is fresh and becomes None once stale & stopped.
        supervisor.record_camera_heartbeat(
            "cam-clean-off",
            fps=4.0,
            inference_ms=15.0,
            provider="CPU",
            worker_rss_mb=142.5,
            now_mono=50.0,
        )
        assert supervisor.get_runtime_snapshot(now_mono=55.0)["worker_rss_mb"] == 142.5
        assert supervisor.get_runtime_snapshot(now_mono=75.0)["worker_rss_mb"] is None

        # Spawn worker, then test hung timeout + 3/min restart cap -> DEGRADED,
        # and confirm already-OFFLINE camera emits zero redundant slot_states_updated SSE.
        published: list[tuple[str, dict[str, Any]]] = []
        original_publish = event_bus.publish

        def _capture_publish(
            event_name: str,
            data: dict[str, Any],
            *,
            lot_id: str | None = None,
            camera_id: str | None = None,
        ) -> None:
            published.append((event_name, data))
            original_publish(event_name, data, lot_id=lot_id, camera_id=camera_id)

        event_bus.publish = _capture_publish  # type: ignore[method-assign]

        supervisor.ensure_worker_state(now_mono=100.0)
        assert supervisor._proc is not None

        # 1st restart via hung detection (>10s without heartbeat).
        r1 = supervisor.run_watchdog_tick(now_mono=112.0, now_utc=now)
        assert r1["worker_died"] is True
        assert r1["cameras_offlined"] == []
        assert r1["restarted"] is True
        assert published == []

        # 2nd and 3rd restarts via process crash hit the 3/min cap; 4th stays DEGRADED.
        for mono in (113.0, 114.0):
            assert supervisor._proc is not None
            supervisor._proc.kill()
            supervisor._proc.wait(timeout=5.0)
            res = supervisor.run_watchdog_tick(now_mono=mono, now_utc=now)
            assert res["restarted"] is True
            assert res["cameras_offlined"] == []

        assert supervisor._proc is not None
        supervisor._proc.kill()
        supervisor._proc.wait(timeout=5.0)
        r4 = supervisor.run_watchdog_tick(now_mono=115.0, now_utc=now)
        assert r4["worker_died"] is True
        assert r4["restarted"] is False
        assert supervisor.get_worker_status(1, now_mono=115.0) == "DEGRADED"
        assert published == []
    finally:
        supervisor.shutdown()


def test_validate_utc_timestamp_and_polygon_edge_cases() -> None:
    assert validate_utc_timestamp("2024-02-29T23:59:59Z") == "2024-02-29T23:59:59Z"
    assert validate_utc_timestamp("2026-12-25T00:00:00Z") == "2026-12-25T00:00:00Z"

    for invalid_ts in (
        "2026-02-31T00:00:00Z",
        "2026-02-29T00:00:00Z",
        "2026-12-25T25:00:00Z",
        "2026-12-25T12:60:00Z",
        "2026-2-5T00:00:00Z",
        "not-a-timestamp",
    ):
        with pytest.raises(ValueError):
            validate_utc_timestamp(invalid_ts)

    valid_poly = validate_normalized_polygon([[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]])
    assert len(valid_poly) == 4

    invalid_polygons: list[Any] = [
        [[0.1, 0.1], [0.5, 0.5], [0.5, 0.1], [0.1, 0.5]],
        [[0.1, 0.1], [0.5, 0.1], [0.3, 0.1], [0.5, 0.5], [0.1, 0.5]],
        [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],
        [[math.nan, 0.1], [0.5, 0.1], [0.5, 0.5]],
        [[math.inf, 0.1], [0.5, 0.1], [0.5, 0.5]],
    ]
    for poly in invalid_polygons:
        with pytest.raises(AppError) as exc:
            validate_normalized_polygon(poly)
        assert exc.value.status_code == 422
        assert exc.value.error_code == "INVALID_POLYGON"


def test_row_to_violation_preserves_anonymized_flag() -> None:
    row: dict[str, Any] = {
        "violation_id": "v-1",
        "camera_id": "cam-1",
        "zone_id": "zone-1",
        "camera_name_snapshot": "Gate",
        "zone_label_snapshot": "NP-1",
        "started_at": "2026-12-25T10:00:00Z",
        "detected_at": "2026-12-25T10:01:00Z",
        "ended_at": None,
        "termination_reason": None,
        "duration_sec": 60,
        "status": "OPEN",
        "acknowledged_at": None,
        "resolved_at": None,
        "snapshot_id": "snap-1",
        "captured_at": "2026-12-25T10:01:00Z",
        "anonymized": 0,
        "expires_at": "2027-01-08T10:01:00Z",
        "storage_status": "ACTIVE",
        "snapshot_deleted_at": None,
    }
    mapped = row_to_violation(row)  # type: ignore[arg-type]
    assert mapped["snapshot"]["anonymized"] is False
    row["anonymized"] = 1
    assert row_to_violation(row)["snapshot"]["anonymized"] is True  # type: ignore[arg-type]


def test_database_runtime_caches_and_pragmas_invalidate_on_mutations(tmp_path: Path) -> None:
    from apps.backend.domains.cameras.repository import CameraRepository
    from apps.backend.domains.cameras.schemas import CameraCreateRequest, CameraUpdateRequest
    from apps.backend.domains.settings.repository import SettingsRepository
    from apps.backend.domains.settings.schemas import SystemSettingsUpdateRequest

    db = DatabaseManager(tmp_path / "cache_test.db")
    db.initialize()

    with db.connection() as conn:
        temp_store = conn.execute("PRAGMA temp_store;").fetchone()[0]
        cache_size = conn.execute("PRAGMA cache_size;").fetchone()[0]
    assert int(temp_store) == 2  # MEMORY
    assert int(cache_size) == -8000

    assert db.get_offline_timeout_sec() == 10.0
    settings_repo = SettingsRepository(db)
    settings_repo.update_settings(SystemSettingsUpdateRequest(camera_offline_timeout_sec=25))
    assert db.get_offline_timeout_sec() == 25.0

    cam_repo = CameraRepository(db)
    assert db.is_camera_enabled("cam-missing") is None
    created = cam_repo.create_camera(
        CameraCreateRequest(
            name="Cache Cam",
            source_type="VIDEO_FILE",
            source_uri="demo.mp4",
            enabled=True,
        )
    )
    cam_id = created["camera_id"]
    assert db.is_camera_enabled(cam_id) is True

    cam_repo.update_camera(cam_id, CameraUpdateRequest(enabled=False))
    assert db.is_camera_enabled(cam_id) is False

    cam_repo.delete_camera(cam_id)
    assert db.is_camera_enabled(cam_id) is None


def test_prune_camera_status_logs_removes_expired_and_excess_rows(tmp_path: Path) -> None:
    from apps.backend.main import _prune_camera_status_logs

    db = DatabaseManager(tmp_path / "prune_logs.db")
    db.initialize()

    with db.write_transaction() as conn:
        # 2 expired rows (> 30 days old relative to 2026-12-26T00:00:00Z)
        conn.execute(
            """
            INSERT INTO camera_status_logs (camera_id, event_type, message, occurred_at)
            VALUES
                (NULL, 'WORKER_RESTART', 'old-1', '2026-10-01T00:00:00Z'),
                (NULL, 'WORKER_RESTART', 'old-2', '2026-11-20T00:00:00Z')
            """
        )
        # 5 recent rows
        for day in range(21, 26):
            conn.execute(
                """
                INSERT INTO camera_status_logs (camera_id, event_type, message, occurred_at)
                VALUES (NULL, 'WORKER_RESTART', ?, ?)
                """,
                (f"recent-{day}", f"2026-12-{day:02d}T12:00:00Z"),
            )

    deleted = _prune_camera_status_logs(
        db,
        max_rows=3,
        max_age_days=30,
        now_utc="2026-12-26T00:00:00Z",
    )
    assert deleted == 4

    with db.connection() as conn:
        kept = [
            str(r["message"])
            for r in conn.execute(
                "SELECT message FROM camera_status_logs ORDER BY occurred_at ASC"
            ).fetchall()
        ]
    assert kept == ["recent-23", "recent-24", "recent-25"]

    # Second run with nothing to prune should be a no-op returning 0.
    assert (
        _prune_camera_status_logs(
            db,
            max_rows=3,
            max_age_days=30,
            now_utc="2026-12-26T00:00:00Z",
        )
        == 0
    )
