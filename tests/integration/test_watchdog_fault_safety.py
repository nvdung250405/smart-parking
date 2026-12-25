"""Worker-Kill fault-safety watchdog and system health/logs tests (Slice 4B)."""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.core.supervisor import WorkerSupervisor
from apps.backend.core.time_utils import utc_now_iso
from apps.backend.main import create_app
from tests._helpers import load_openapi_spec

OPENAPI_SPEC: dict[str, Any] = load_openapi_spec()


def _validate(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": OPENAPI_SPEC["components"],
    }
    Draft202012Validator(schema).validate(payload)


def _make_app(tmp_path: Path, *, spawn_enabled: bool = False) -> Any:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="s4b-wd-launch",
        shutdown_token="s4b-wd-shutdown",
        worker_spawn_enabled=spawn_enabled,
        db_path=tmp_path / "slice4b_wd.db",
    )
    return create_app(settings=settings, on_shutdown_request=lambda: None)


def _seed_online_camera_and_open_violation(app: Any) -> tuple[str, str, str, str]:
    base = datetime(2026, 12, 24, 2, 0, 0, tzinfo=UTC)
    started_at = base.strftime("%Y-%m-%dT%H:%M:%SZ")
    last_frame_at = (base + timedelta(seconds=72)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with app.state.db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO cameras (
                camera_id, lot_id, name, source_type, source_uri,
                enabled, connectivity, last_frame_at, created_at, updated_at
            ) VALUES ('cam-wd', 'default-lot', 'Watchdog Cam', 'VIDEO_FILE', 'w.mp4',
                      1, 'ONLINE', ?, ?, ?)
            """,
            (last_frame_at, started_at, last_frame_at),
        )
        conn.execute(
            """
            INSERT INTO zones (
                zone_id, camera_id, label, zone_type, polygon_json,
                violation_threshold_sec, created_at, updated_at
            ) VALUES ('slot-wd', 'cam-wd', 'A-1', 'PARKING_SLOT',
                      '[[0.1,0.1],[0.3,0.1],[0.3,0.3]]', NULL, ?, ?)
            """,
            (started_at, started_at),
        )
        conn.execute(
            """
            INSERT INTO slot_states (zone_id, status, confidence, updated_at)
            VALUES ('slot-wd', 'OCCUPIED', 0.92, ?)
            """,
            (last_frame_at,),
        )
        conn.execute(
            """
            INSERT INTO violations (
                violation_id, camera_id, zone_id, camera_name_snapshot,
                zone_label_snapshot, started_at, detected_at, duration_sec,
                status, acknowledged_at, created_at, updated_at
            ) VALUES ('vio-wd', 'cam-wd', NULL, 'Watchdog Cam', 'NP-1',
                      ?, ?, 60, 'ACKNOWLEDGED', ?, ?, ?)
            """,
            (started_at, started_at, started_at, started_at, last_frame_at),
        )
    return ("cam-wd", "slot-wd", "vio-wd", last_frame_at)


def test_worker_kill_fault_safety_and_restart_cap(tmp_path: Path) -> None:
    app = _make_app(tmp_path, spawn_enabled=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, slot_id, vio_id, last_frame_at = _seed_online_camera_and_open_violation(app)

        spawn_settings = AppSettings(
            host=app.state.settings.host,
            port=app.state.settings.port,
            launch_token=app.state.settings.launch_token,
            shutdown_token=app.state.settings.shutdown_token,
            worker_spawn_enabled=True,
            db_path=app.state.settings.db_path,
        )
        supervisor = WorkerSupervisor(
            db=app.state.db,
            settings=spawn_settings,
            frame_buffer=app.state.frame_buffer,
            event_bus=app.state.event_bus,
            logger=app.state.logger,
            worker_command_factory=lambda _env: [
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
            ],
            max_restarts_per_minute=2,
            backoff_schedule_sec=(0.0, 0.0),
        )
        prev_supervisor = app.state.supervisor
        app.state.supervisor = supervisor
        try:
            supervisor.ensure_worker_state(now_mono=100.0)
            assert supervisor._proc is not None
            assert supervisor.get_worker_status(1, now_mono=100.0) == "READY"
            assert client.get("/api/health/ready").json()["worker_status"] == "READY"

            # Kill real worker subprocess and trigger watchdog tick.
            supervisor._proc.kill()
            supervisor._proc.wait(timeout=5.0)
            result = supervisor.run_watchdog_tick(now_mono=101.0, now_utc=utc_now_iso())
            assert result["worker_died"] is True
            assert cam_id in result["cameras_offlined"]
            assert result["restarted"] is True

            with app.state.db.connection() as conn:
                cam_row = conn.execute(
                    "SELECT connectivity FROM cameras WHERE camera_id = ?",
                    (cam_id,),
                ).fetchone()
                slot_row = conn.execute(
                    "SELECT status, confidence FROM slot_states WHERE zone_id = ?",
                    (slot_id,),
                ).fetchone()
                vio_row = conn.execute(
                    "SELECT status, ended_at, termination_reason FROM violations "
                    "WHERE violation_id = ?",
                    (vio_id,),
                ).fetchone()
                log_types = {
                    str(r["event_type"])
                    for r in conn.execute("SELECT event_type FROM camera_status_logs").fetchall()
                }
            assert cam_row["connectivity"] == "OFFLINE"
            assert slot_row["status"] == "UNKNOWN"
            assert slot_row["confidence"] is None
            assert vio_row["ended_at"] == last_frame_at
            assert vio_row["termination_reason"] == "CAMERA_OFFLINE"
            assert vio_row["status"] == "ACKNOWLEDGED"
            assert {"CONNECTIVITY_CHANGE", "WORKER_RESTART"}.issubset(log_types)

            # Exceed max_restarts_per_minute (2) and verify supervisor stays DEGRADED.
            assert supervisor._proc is not None
            supervisor._proc.kill()
            supervisor._proc.wait(timeout=5.0)
            r2 = supervisor.run_watchdog_tick(now_mono=102.0, now_utc=utc_now_iso())
            assert r2["restarted"] is True

            assert supervisor._proc is not None
            supervisor._proc.kill()
            supervisor._proc.wait(timeout=5.0)
            r3 = supervisor.run_watchdog_tick(now_mono=103.0, now_utc=utc_now_iso())
            assert r3["restarted"] is False
            assert supervisor.get_worker_status(1, now_mono=103.0) == "DEGRADED"
        finally:
            supervisor.shutdown()
            app.state.supervisor = prev_supervisor


def test_heartbeat_timeout_and_system_health_logs_api(tmp_path: Path) -> None:
    app = _make_app(tmp_path, spawn_enabled=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, slot_id, vio_id, last_frame_at = _seed_online_camera_and_open_violation(app)

        t0 = time.monotonic()
        app.state.supervisor.record_camera_heartbeat(
            cam_id,
            fps=5.0,
            inference_ms=18.5,
            provider="CPU",
            worker_rss_mb=150.0,
            now_mono=t0,
        )
        assert app.state.supervisor.get_worker_status(1, now_mono=t0 + 2.0) == "READY"

        health_resp = client.get("/api/v1/system/health")
        assert health_resp.status_code == 200
        health = health_resp.json()
        _validate("SystemHealthResponse", health)
        assert health["execution_provider"] == "CPU"
        assert health["cameras"][0]["fps"] == 5.0

        # Simulate stale heartbeat > camera_offline_timeout_sec (10s).
        app.state.supervisor.run_watchdog_tick(now_mono=t0 + 15.0, now_utc=utc_now_iso())

        with app.state.db.connection() as conn:
            cam_conn = conn.execute(
                "SELECT connectivity FROM cameras WHERE camera_id = ?",
                (cam_id,),
            ).fetchone()[0]
            slot_status = conn.execute(
                "SELECT status FROM slot_states WHERE zone_id = ?",
                (slot_id,),
            ).fetchone()[0]
            vio_row = conn.execute(
                "SELECT status, ended_at, termination_reason FROM violations "
                "WHERE violation_id = ?",
                (vio_id,),
            ).fetchone()
        assert cam_conn == "OFFLINE"
        assert slot_status == "UNKNOWN"
        assert vio_row["ended_at"] == last_frame_at
        assert vio_row["termination_reason"] == "CAMERA_OFFLINE"
        assert vio_row["status"] == "ACKNOWLEDGED"

        logs_resp = client.get(
            "/api/v1/system/logs",
            params={"camera_id": cam_id, "event_type": "CONNECTIVITY_CHANGE", "limit": 10},
        )
        assert logs_resp.status_code == 200
        logs_body = logs_resp.json()
        _validate("CameraStatusLogListResponse", logs_body)
        assert len(logs_body["items"]) == 1
        assert client.get("/api/v1/system/logs", params={"cursor": "bad!!!"}).status_code == 400


def test_supervisor_spawns_on_first_camera_and_stops_when_last_deleted(tmp_path: Path) -> None:
    app = _make_app(tmp_path, spawn_enabled=False)
    origin = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        spawn_settings = AppSettings(
            host=app.state.settings.host,
            port=app.state.settings.port,
            launch_token=app.state.settings.launch_token,
            shutdown_token=app.state.settings.shutdown_token,
            worker_spawn_enabled=True,
            db_path=app.state.settings.db_path,
        )
        supervisor = WorkerSupervisor(
            db=app.state.db,
            settings=spawn_settings,
            frame_buffer=app.state.frame_buffer,
            event_bus=app.state.event_bus,
            logger=app.state.logger,
            worker_command_factory=lambda _env: [
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
            ],
        )
        prev_supervisor = app.state.supervisor
        app.state.supervisor = supervisor
        try:
            assert (
                client.get(
                    "/__launch",
                    params={"t": app.state.settings.launch_token},
                    follow_redirects=False,
                ).status_code
                == 302
            )
            assert supervisor.get_runtime_snapshot()["worker_pid"] is None

            create_resp = client.post(
                "/api/v1/cameras",
                headers=origin,
                json={"name": "First Cam", "source_type": "VIDEO_FILE", "source_uri": "f.mp4"},
            )
            assert create_resp.status_code == 201
            cam_id = create_resp.json()["camera_id"]
            assert supervisor.get_runtime_snapshot()["worker_pid"] is not None

            app.state.frame_buffer.put_frame(cam_id, b"\xff\xd8\xff\xe0demo\xff\xd9")
            assert app.state.frame_buffer.get_latest_frame(cam_id) is not None

            delete_resp = client.delete(f"/api/v1/cameras/{cam_id}", headers=origin)
            assert delete_resp.status_code == 204
            assert supervisor.get_runtime_snapshot()["worker_pid"] is None
            assert app.state.frame_buffer.get_latest_frame(cam_id) is None
        finally:
            supervisor.shutdown()
            app.state.supervisor = prev_supervisor


def test_supervisor_retries_spawn_after_backoff_window_expires(tmp_path: Path) -> None:
    app = _make_app(tmp_path, spawn_enabled=False)
    with TestClient(app, base_url="http://127.0.0.1:8000"):
        _seed_online_camera_and_open_violation(app)
        spawn_settings = AppSettings(
            host=app.state.settings.host,
            port=app.state.settings.port,
            launch_token=app.state.settings.launch_token,
            shutdown_token=app.state.settings.shutdown_token,
            worker_spawn_enabled=True,
            db_path=app.state.settings.db_path,
        )
        supervisor = WorkerSupervisor(
            db=app.state.db,
            settings=spawn_settings,
            frame_buffer=app.state.frame_buffer,
            event_bus=app.state.event_bus,
            logger=app.state.logger,
            worker_command_factory=lambda _env: [
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
            ],
            max_restarts_per_minute=2,
            backoff_schedule_sec=(2.0, 4.0),
        )
        try:
            supervisor.ensure_worker_state(now_mono=100.0)
            assert supervisor._proc is not None
            supervisor._proc.kill()
            supervisor._proc.wait(timeout=5.0)

            early = supervisor.run_watchdog_tick(now_mono=101.0, now_utc=utc_now_iso())
            assert early["worker_died"] is True
            assert early["restarted"] is False
            assert supervisor._pending_restart is True

            retried = supervisor.run_watchdog_tick(now_mono=103.5, now_utc=utc_now_iso())
            assert retried["restarted"] is True
            assert supervisor._pending_restart is False
            assert supervisor.get_worker_status(1, now_mono=103.5) == "READY"
        finally:
            supervisor.shutdown()


def test_watchdog_kills_hung_worker_and_recovers_after_degraded_window(tmp_path: Path) -> None:
    app = _make_app(tmp_path, spawn_enabled=False)
    with TestClient(app, base_url="http://127.0.0.1:8000"):
        cam_id, slot_id, vio_id, last_frame_at = _seed_online_camera_and_open_violation(app)
        spawn_settings = AppSettings(
            host="::1",
            port=8000,
            launch_token=app.state.settings.launch_token,
            shutdown_token=app.state.settings.shutdown_token,
            worker_spawn_enabled=True,
            db_path=app.state.settings.db_path,
        )
        supervisor = WorkerSupervisor(
            db=app.state.db,
            settings=spawn_settings,
            frame_buffer=app.state.frame_buffer,
            event_bus=app.state.event_bus,
            logger=app.state.logger,
            worker_command_factory=lambda _env: [
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
            ],
            max_restarts_per_minute=1,
            backoff_schedule_sec=(0.0,),
        )
        try:
            env_v6 = supervisor._build_worker_env("wrk-v6")
            assert env_v6["APP_BACKEND_URL"] == "http://[::1]:8000"

            supervisor.ensure_worker_state(now_mono=100.0)
            assert supervisor._proc is not None
            hung_pid = supervisor._proc.pid
            supervisor.record_camera_heartbeat(
                cam_id,
                fps=5.0,
                inference_ms=10.0,
                provider="CPU",
                worker_rss_mb=128.0,
                now_mono=101.0,
            )

            hung_tick = supervisor.run_watchdog_tick(now_mono=115.0, now_utc=utc_now_iso())
            assert hung_tick["worker_died"] is True
            assert hung_tick["restarted"] is True
            assert supervisor._proc is not None
            assert supervisor._proc.pid != hung_pid
            assert supervisor.get_runtime_snapshot()["execution_provider"] == "NONE"

            with app.state.db.connection() as conn:
                cam_conn = conn.execute(
                    "SELECT connectivity FROM cameras WHERE camera_id = ?",
                    (cam_id,),
                ).fetchone()[0]
                slot_status = conn.execute(
                    "SELECT status FROM slot_states WHERE zone_id = ?",
                    (slot_id,),
                ).fetchone()[0]
                vio_row = conn.execute(
                    "SELECT ended_at, termination_reason FROM violations WHERE violation_id = ?",
                    (vio_id,),
                ).fetchone()
                conn_logs_1 = conn.execute(
                    "SELECT COUNT(*) FROM camera_status_logs "
                    "WHERE event_type = 'CONNECTIVITY_CHANGE'"
                ).fetchone()[0]
            assert cam_conn == "OFFLINE"
            assert slot_status == "UNKNOWN"
            assert vio_row["ended_at"] == last_frame_at
            assert vio_row["termination_reason"] == "CAMERA_OFFLINE"
            assert conn_logs_1 == 1

            # Second death within 60s hits max_restarts_per_minute=1 -> DEGRADED,
            # camera is already OFFLINE so no redundant CONNECTIVITY_CHANGE log is added.
            supervisor._proc.kill()
            supervisor._proc.wait(timeout=5.0)
            degraded_tick = supervisor.run_watchdog_tick(now_mono=116.0, now_utc=utc_now_iso())
            assert degraded_tick["worker_died"] is True
            assert degraded_tick["restarted"] is False
            assert supervisor.get_worker_status(1, now_mono=116.0) == "DEGRADED"

            with app.state.db.connection() as conn:
                conn_logs_2 = conn.execute(
                    "SELECT COUNT(*) FROM camera_status_logs "
                    "WHERE event_type = 'CONNECTIVITY_CHANGE'"
                ).fetchone()[0]
            assert conn_logs_2 == 1

            # After the 60s window expires, watchdog recovers out of DEGRADED automatically.
            recovered_tick = supervisor.run_watchdog_tick(now_mono=180.0, now_utc=utc_now_iso())
            assert recovered_tick["restarted"] is True
            assert supervisor.get_worker_status(1, now_mono=180.0) == "READY"
        finally:
            supervisor.shutdown()


def test_supervisor_handles_popen_oserror_gracefully(tmp_path: Path) -> None:
    app = _make_app(tmp_path, spawn_enabled=False)
    origin = {"Origin": "http://127.0.0.1:8000"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        spawn_settings = AppSettings(
            host="*",
            port=8000,
            launch_token=app.state.settings.launch_token,
            shutdown_token=app.state.settings.shutdown_token,
            worker_spawn_enabled=True,
            db_path=app.state.settings.db_path,
        )
        supervisor = WorkerSupervisor(
            db=app.state.db,
            settings=spawn_settings,
            frame_buffer=app.state.frame_buffer,
            event_bus=app.state.event_bus,
            logger=app.state.logger,
            worker_command_factory=lambda _env: ["nonexistent-smart-parking-worker-binary-xyz"],
        )
        assert (
            supervisor._build_worker_env("wrk-wild")["APP_BACKEND_URL"] == "http://127.0.0.1:8000"
        )
        prev_supervisor = app.state.supervisor
        app.state.supervisor = supervisor
        try:
            assert (
                client.get(
                    "/__launch",
                    params={"t": app.state.settings.launch_token},
                    follow_redirects=False,
                ).status_code
                == 302
            )
            create_resp = client.post(
                "/api/v1/cameras",
                headers=origin,
                json={"name": "OSError Cam", "source_type": "VIDEO_FILE", "source_uri": "o.mp4"},
            )
            assert create_resp.status_code == 201
            assert supervisor.get_worker_status(1) == "DEGRADED"
        finally:
            supervisor.shutdown()
            app.state.supervisor = prev_supervisor
