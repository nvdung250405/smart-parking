"""Contract and domain tests for Cameras (5 ops) and Zones (5 ops) in Slice 2."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.core.time_utils import utc_now_iso
from apps.backend.main import create_app
from tests._helpers import load_openapi_spec

OPENAPI_SPEC: dict[str, Any] = load_openapi_spec()
ORIGIN_HEADER = {"Origin": "http://127.0.0.1:8000"}


def _validate(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": OPENAPI_SPEC["components"],
    }
    Draft202012Validator(schema).validate(payload)


def _authenticated_client(tmp_path: Path) -> tuple[Any, TestClient]:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="slice2-launch-tok",
        shutdown_token="slice2-shutdown-tok",
        db_path=tmp_path / "slice2_cz.db",
    )
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    return app, TestClient(app, base_url="http://127.0.0.1:8000")


def _login(client: TestClient, app: Any) -> None:
    resp = client.get(
        "/__launch",
        params={"t": app.state.settings.launch_token},
        follow_redirects=False,
    )
    assert resp.status_code == 302


def _config_version(client: TestClient) -> int:
    resp = client.get("/api/v1/system/settings")
    assert resp.status_code == 200
    return int(resp.json()["config_version"])


def test_camera_crud_masking_duplicates_and_violation_preservation(tmp_path: Path) -> None:
    app, raw_client = _authenticated_client(tmp_path)
    with raw_client as client:
        _login(client, app)
        v0 = _config_version(client)

        create_rtsp = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Gate RTSP",
                "source_type": "RTSP",
                "source_uri": "rtsp://admin:s3cr3t@10.0.0.5/live",
            },
        )
        assert create_rtsp.status_code == 201
        cam = create_rtsp.json()
        _validate("CameraResponse", cam)
        assert create_rtsp.headers["location"] == f"/api/v1/cameras/{cam['camera_id']}"
        assert "source_uri" not in cam
        assert "s3cr3t" not in cam["source_uri_masked"]
        assert "rtsp://admin:***@10.0.0.5/live" == cam["source_uri_masked"]
        assert _config_version(client) == v0 + 1

        for idx, ext in enumerate((".mp4", ".mkv", ".avi")):
            r = client.post(
                "/api/v1/cameras",
                headers=ORIGIN_HEADER,
                json={
                    "name": f"File Cam {idx}",
                    "source_type": "VIDEO_FILE",
                    "source_uri": f"C:/videos/demo_{idx}{ext}",
                    "enabled": idx % 2 == 0,
                },
            )
            assert r.status_code == 201
            _validate("CameraResponse", r.json())

        dup = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Gate RTSP",
                "source_type": "VIDEO_FILE",
                "source_uri": "dup.mp4",
            },
        )
        assert dup.status_code == 409
        _validate("ErrorResponse", dup.json())
        assert dup.json()["error_code"] == "DUPLICATE_NAME"

        listed_enabled = client.get("/api/v1/cameras", params={"enabled": True})
        assert listed_enabled.status_code == 200
        _validate("CameraListResponse", listed_enabled.json())
        assert len(listed_enabled.json()["items"]) == 3

        empty_patch = client.patch(
            f"/api/v1/cameras/{cam['camera_id']}",
            headers=ORIGIN_HEADER,
            json={},
        )
        assert empty_patch.status_code == 422
        _validate("ErrorResponse", empty_patch.json())
        assert empty_patch.json()["error_code"] == "VALIDATION_ERROR"

        patched = client.patch(
            f"/api/v1/cameras/{cam['camera_id']}",
            headers=ORIGIN_HEADER,
            json={"enabled": False, "name": "Gate RTSP Renamed"},
        )
        assert patched.status_code == 200
        _validate("CameraResponse", patched.json())
        assert patched.json()["enabled"] is False
        assert patched.json()["connectivity"] == "OFFLINE"
        assert patched.json()["name"] == "Gate RTSP Renamed"

        zone_resp = client.post(
            f"/api/v1/cameras/{cam['camera_id']}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "NoPark-1",
                "zone_type": "NO_PARKING",
                "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]],
                "violation_threshold_sec": 60,
            },
        )
        assert zone_resp.status_code == 201
        zone_id = zone_resp.json()["zone_id"]

        now = utc_now_iso()
        with app.state.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO violations (
                    violation_id, camera_id, zone_id, camera_name_snapshot,
                    zone_label_snapshot, started_at, detected_at, duration_sec,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'OPEN', ?, ?)
                """,
                (
                    "vio-1",
                    cam["camera_id"],
                    zone_id,
                    "Gate RTSP Renamed",
                    "NoPark-1",
                    now,
                    now,
                    now,
                    now,
                ),
            )

        deleted = client.delete(
            f"/api/v1/cameras/{cam['camera_id']}",
            headers=ORIGIN_HEADER,
        )
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/cameras/{cam['camera_id']}").status_code == 404
        assert client.get(f"/api/v1/zones/{zone_id}").status_code == 404

        with app.state.db.connection() as conn:
            vio = conn.execute(
                """
                SELECT camera_name_snapshot, zone_label_snapshot
                FROM violations
                WHERE violation_id = 'vio-1'
                """
            ).fetchone()
        assert vio is not None
        assert vio["camera_name_snapshot"] == "Gate RTSP Renamed"
        assert vio["zone_label_snapshot"] == "NoPark-1"

        recreated = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Gate RTSP Renamed",
                "source_type": "VIDEO_FILE",
                "source_uri": "new.mp4",
            },
        )
        assert recreated.status_code == 201


@pytest.mark.parametrize(
    ("source_type", "source_uri"),
    [
        ("RTSP", "http://10.0.0.5/live"),
        ("RTSP", "file:///etc/passwd"),
        ("RTSP", "rtsp://"),
        ("RTSP", "rtsp://10.0.0.5:99999/live"),
        ("RTSP", "rtsp://10.0.0.5:0/live"),
        ("RTSP", "rtsp://10.0.0.5/live#frag"),
        ("VIDEO_FILE", "file:///tmp/video.mp4"),
        ("VIDEO_FILE", "C:/tools/app.exe"),
        ("VIDEO_FILE", "data/parking.db"),
        ("VIDEO_FILE", ".mp4"),
    ],
)
def test_camera_rejects_disallowed_source_uri(
    tmp_path: Path,
    source_type: str,
    source_uri: str,
) -> None:
    app, raw_client = _authenticated_client(tmp_path)
    with raw_client as client:
        _login(client, app)
        resp = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Bad Cam",
                "source_type": source_type,
                "source_uri": source_uri,
            },
        )
        assert resp.status_code == 422
        _validate("ErrorResponse", resp.json())
        assert resp.json()["error_code"] == "VALIDATION_ERROR"


def test_zone_crud_geometry_thresholds_and_violation_preservation(tmp_path: Path) -> None:
    app, raw_client = _authenticated_client(tmp_path)
    with raw_client as client:
        _login(client, app)
        cam_id = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Zone Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "lot.mp4",
            },
        ).json()["camera_id"]

        v0 = _config_version(client)
        slot_resp = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "A-01",
                "zone_type": "PARKING_SLOT",
                "polygon": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]],
                "violation_threshold_sec": None,
            },
        )
        assert slot_resp.status_code == 201
        slot = slot_resp.json()
        _validate("ZoneResponse", slot)
        assert slot_resp.headers["location"] == f"/api/v1/zones/{slot['zone_id']}"
        assert _config_version(client) == v0 + 1

        got_slot = client.get(slot_resp.headers["location"])
        assert got_slot.status_code == 200
        _validate("ZoneResponse", got_slot.json())

        np_resp = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "NP-01",
                "zone_type": "NO_PARKING",
                "polygon": [[0.5, 0.5], [0.8, 0.5], [0.8, 0.8], [0.5, 0.8]],
                "violation_threshold_sec": 60,
            },
        )
        assert np_resp.status_code == 201
        np_zone = np_resp.json()
        _validate("ZoneResponse", np_zone)

        bad_polygons = [
            [[0.1, 0.1], [0.2, 0.2]],
            [[0.1, 0.1], [1.2, 0.1], [0.5, 0.5]],
            [[0.1, 0.1], [0.5, 0.5], [0.9, 0.9]],
            [[0.1, 0.1], [0.5, 0.5], [0.5, 0.1], [0.1, 0.5]],
            [[0.1, 0.1], [0.1, 0.1], [0.5, 0.1], [0.5, 0.5]],
            [[True, 0.1], [0.5, 0.1], [0.5, 0.5]],
        ]
        for bad_poly in bad_polygons:
            bad = client.post(
                f"/api/v1/cameras/{cam_id}/zones",
                headers=ORIGIN_HEADER,
                json={
                    "label": "BadPoly",
                    "zone_type": "PARKING_SLOT",
                    "polygon": bad_poly,
                    "violation_threshold_sec": None,
                },
            )
            assert bad.status_code == 422
            _validate("ErrorResponse", bad.json())
            assert bad.json()["error_code"] == "INVALID_POLYGON"

        for ztype, threshold in [
            ("NO_PARKING", None),
            ("NO_PARKING", 3),
            ("NO_PARKING", True),
            ("PARKING_SLOT", 60),
        ]:
            bad_thr = client.post(
                f"/api/v1/cameras/{cam_id}/zones",
                headers=ORIGIN_HEADER,
                json={
                    "label": "BadThr",
                    "zone_type": ztype,
                    "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]],
                    "violation_threshold_sec": threshold,
                },
            )
            assert bad_thr.status_code == 422
            _validate("ErrorResponse", bad_thr.json())
            assert bad_thr.json()["error_code"] == "VALIDATION_ERROR"

        change_type = client.patch(
            f"/api/v1/zones/{slot['zone_id']}",
            headers=ORIGIN_HEADER,
            json={"zone_type": "NO_PARKING"},
        )
        assert change_type.status_code == 422
        _validate("ErrorResponse", change_type.json())

        dup_label = client.patch(
            f"/api/v1/zones/{slot['zone_id']}",
            headers=ORIGIN_HEADER,
            json={"label": "NP-01"},
        )
        assert dup_label.status_code == 409
        _validate("ErrorResponse", dup_label.json())
        assert dup_label.json()["error_code"] == "DUPLICATE_NAME"

        listed = client.get(f"/api/v1/cameras/{cam_id}/zones", params={"zone_type": "NO_PARKING"})
        assert listed.status_code == 200
        _validate("ZoneListResponse", listed.json())
        assert len(listed.json()["items"]) == 1

        now = utc_now_iso()
        with app.state.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO violations (
                    violation_id, camera_id, zone_id, camera_name_snapshot,
                    zone_label_snapshot, started_at, detected_at, duration_sec,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'OPEN', ?, ?)
                """,
                ("vio-z", cam_id, np_zone["zone_id"], "Zone Cam", "NP-01", now, now, now, now),
            )

        deleted = client.delete(f"/api/v1/zones/{np_zone['zone_id']}", headers=ORIGIN_HEADER)
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/zones/{np_zone['zone_id']}").status_code == 404

        with app.state.db.connection() as conn:
            vio = conn.execute(
                "SELECT zone_label_snapshot, ended_at, termination_reason "
                "FROM violations WHERE violation_id = 'vio-z'"
            ).fetchone()
        assert vio is not None
        assert vio["zone_label_snapshot"] == "NP-01"
        assert vio["ended_at"] is not None
        assert vio["termination_reason"] == "CAMERA_OFFLINE"


def test_camera_disable_closes_open_violations_and_allows_reenable(tmp_path: Path) -> None:
    app, raw_client = _authenticated_client(tmp_path)
    with raw_client as client:
        _login(client, app)
        cam_id = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Disable Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "disable.mp4",
            },
        ).json()["camera_id"]
        slot_id = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "S-1",
                "zone_type": "PARKING_SLOT",
                "polygon": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3]],
                "violation_threshold_sec": None,
            },
        ).json()["zone_id"]
        np_id = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "NP-Disable",
                "zone_type": "NO_PARKING",
                "polygon": [[0.5, 0.5], [0.8, 0.5], [0.8, 0.8]],
                "violation_threshold_sec": 60,
            },
        ).json()["zone_id"]

        now = utc_now_iso()
        with app.state.db.write_transaction() as conn:
            conn.execute(
                "UPDATE cameras SET connectivity = 'ONLINE', last_frame_at = ? WHERE camera_id = ?",
                (now, cam_id),
            )
            conn.execute(
                "UPDATE slot_states SET status = 'OCCUPIED', confidence = 0.9 WHERE zone_id = ?",
                (slot_id,),
            )
            conn.execute(
                """
                INSERT INTO violations (
                    violation_id, camera_id, zone_id, camera_name_snapshot,
                    zone_label_snapshot, started_at, detected_at, duration_sec,
                    status, created_at, updated_at
                ) VALUES ('vio-dis-1', ?, ?, 'Disable Cam', 'NP-Disable', ?, ?, 60, 'OPEN', ?, ?)
                """,
                (cam_id, np_id, now, now, now, now),
            )

        disabled = client.patch(
            f"/api/v1/cameras/{cam_id}",
            headers=ORIGIN_HEADER,
            json={"enabled": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert disabled.json()["connectivity"] == "OFFLINE"

        with app.state.db.connection() as conn:
            slot_status = conn.execute(
                "SELECT status FROM slot_states WHERE zone_id = ?",
                (slot_id,),
            ).fetchone()[0]
            vio_row = conn.execute(
                "SELECT ended_at, termination_reason "
                "FROM violations WHERE violation_id = 'vio-dis-1'"
            ).fetchone()
        assert slot_status == "UNKNOWN"
        assert vio_row["ended_at"] == now
        assert vio_row["termination_reason"] == "CAMERA_OFFLINE"

        # Re-enabling allows a new open violation without hitting uq_violations_active_zone.
        reenabled = client.patch(
            f"/api/v1/cameras/{cam_id}",
            headers=ORIGIN_HEADER,
            json={"enabled": True},
        )
        assert reenabled.status_code == 200
        with app.state.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO violations (
                    violation_id, camera_id, zone_id, camera_name_snapshot,
                    zone_label_snapshot, started_at, detected_at, duration_sec,
                    status, created_at, updated_at
                ) VALUES ('vio-dis-2', ?, ?, 'Disable Cam', 'NP-Disable', ?, ?, 60, 'OPEN', ?, ?)
                """,
                (cam_id, np_id, now, now, now, now),
            )


def test_read_your_writes_on_source_change_polygon_edit_and_quota_reduction(
    tmp_path: Path,
) -> None:
    app, raw_client = _authenticated_client(tmp_path)
    fake_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
    with raw_client as client:
        _login(client, app)
        cam_id = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "RYW Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "old_source.mp4",
            },
        ).json()["camera_id"]
        slot_id = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "S-RYW",
                "zone_type": "PARKING_SLOT",
                "polygon": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]],
                "violation_threshold_sec": None,
            },
        ).json()["zone_id"]
        np_id = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "NP-RYW",
                "zone_type": "NO_PARKING",
                "polygon": [[0.5, 0.5], [0.8, 0.5], [0.8, 0.8], [0.5, 0.8]],
                "violation_threshold_sec": 60,
            },
        ).json()["zone_id"]

        now = utc_now_iso()
        app.state.frame_buffer.put_frame(cam_id, fake_jpeg)
        with app.state.db.write_transaction() as conn:
            conn.execute(
                """
                UPDATE cameras
                SET connectivity = 'ONLINE',
                    last_frame_at = ?,
                    last_error_message = 'old error'
                WHERE camera_id = ?
                """,
                (now, cam_id),
            )
            conn.execute(
                "UPDATE slot_states SET status = 'OCCUPIED', confidence = 0.91 WHERE zone_id = ?",
                (slot_id,),
            )
            conn.execute(
                """
                INSERT INTO violations (
                    violation_id, camera_id, zone_id, camera_name_snapshot,
                    zone_label_snapshot, started_at, detected_at, duration_sec,
                    status, created_at, updated_at
                ) VALUES ('vio-src-1', ?, ?, 'RYW Cam', 'NP-RYW', ?, ?, 60, 'OPEN', ?, ?)
                """,
                (cam_id, np_id, now, now, now, now),
            )

        # 1) Changing source_uri clears frame_buffer, resets ONLINE -> OFFLINE,
        # resets slot -> UNKNOWN, and closes open violation as CAMERA_OFFLINE.
        src_patch = client.patch(
            f"/api/v1/cameras/{cam_id}",
            headers=ORIGIN_HEADER,
            json={"source_uri": "new_source.mp4"},
        )
        assert src_patch.status_code == 200
        patched_cam = src_patch.json()
        assert patched_cam["connectivity"] == "OFFLINE"
        assert patched_cam["last_frame_at"] is None
        assert patched_cam["last_error_message"] is None
        assert app.state.frame_buffer.get_latest_frame(cam_id) is None

        with app.state.db.connection() as conn:
            assert (
                conn.execute(
                    "SELECT status FROM slot_states WHERE zone_id = ?", (slot_id,)
                ).fetchone()[0]
                == "UNKNOWN"
            )
            vio1 = conn.execute(
                "SELECT ended_at, termination_reason FROM violations "
                "WHERE violation_id = 'vio-src-1'"
            ).fetchone()
            assert vio1["ended_at"] is not None
            assert vio1["termination_reason"] == "CAMERA_OFFLINE"

        # 2) Changing polygon resets PARKING_SLOT to UNKNOWN and closes NO_PARKING violation.
        with app.state.db.write_transaction() as conn:
            conn.execute(
                "UPDATE slot_states SET status = 'OCCUPIED', confidence = 0.85 WHERE zone_id = ?",
                (slot_id,),
            )
            conn.execute(
                """
                INSERT INTO violations (
                    violation_id, camera_id, zone_id, camera_name_snapshot,
                    zone_label_snapshot, started_at, detected_at, duration_sec,
                    status, created_at, updated_at
                ) VALUES ('vio-poly-1', ?, ?, 'RYW Cam', 'NP-RYW', ?, ?, 65, 'OPEN', ?, ?)
                """,
                (cam_id, np_id, now, now, now, now),
            )

        published: list[tuple[str, dict[str, Any]]] = []
        orig_pub = app.state.event_bus.publish

        def _rec_pub(
            name: str,
            data: dict[str, Any],
            *,
            lot_id: str | None = None,
            camera_id: str | None = None,
        ) -> None:
            published.append((name, data))
            orig_pub(name, data, lot_id=lot_id, camera_id=camera_id)

        app.state.event_bus.publish = _rec_pub

        assert (
            client.patch(
                f"/api/v1/zones/{slot_id}",
                headers=ORIGIN_HEADER,
                json={"polygon": [[0.12, 0.12], [0.32, 0.12], [0.32, 0.32], [0.12, 0.32]]},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/zones/{np_id}",
                headers=ORIGIN_HEADER,
                json={"polygon": [[0.52, 0.52], [0.82, 0.52], [0.82, 0.82], [0.52, 0.82]]},
            ).status_code
            == 200
        )

        with app.state.db.connection() as conn:
            assert (
                conn.execute(
                    "SELECT status FROM slot_states WHERE zone_id = ?", (slot_id,)
                ).fetchone()[0]
                == "UNKNOWN"
            )
            vio2 = conn.execute(
                "SELECT ended_at, termination_reason FROM violations "
                "WHERE violation_id = 'vio-poly-1'"
            ).fetchone()
            assert vio2["ended_at"] is not None
            assert vio2["termination_reason"] == "VEHICLE_LEFT"
        event_names = [name for name, _ in published]
        assert "slot_states_updated" in event_names
        assert "violation_ended" in event_names

        # 3) Lowering snapshot_quota_mb immediately schedules FIFO eviction via BackgroundTasks.
        p1, _ = app.state.snapshot_storage.save_anonymized_snapshot("snap-q-1", fake_jpeg)
        p2, _ = app.state.snapshot_storage.save_anonymized_snapshot("snap-q-2", fake_jpeg)
        with app.state.db.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO snapshots (
                    snapshot_id, violation_id, captured_at, anonymized,
                    expires_at, storage_status, file_path, file_size_bytes, deleted_at
                ) VALUES
                    ('snap-q-1', 'vio-src-1', '2026-12-01T00:00:00Z', 1,
                     '2027-01-01T00:00:00Z', 'ACTIVE', ?, ?, NULL),
                    ('snap-q-2', 'vio-poly-1', '2026-12-02T00:00:00Z', 1,
                     '2027-01-01T00:00:00Z', 'ACTIVE', ?, ?, NULL)
                """,
                (p1, 80 * 1024 * 1024, p2, 80 * 1024 * 1024),
            )

        quota_patch = client.patch(
            "/api/v1/system/settings",
            headers=ORIGIN_HEADER,
            json={"snapshot_quota_mb": 100},
        )
        assert quota_patch.status_code == 200
        assert not Path(p1).exists()
        assert Path(p2).exists()
        assert client.get("/api/v1/snapshots/snap-q-1/image").status_code == 410
        assert client.get("/api/v1/snapshots/snap-q-2/image").status_code == 200


def test_camera_and_zone_input_length_and_polygon_vertex_bounds(tmp_path: Path) -> None:
    import math

    app, raw_client = _authenticated_client(tmp_path)
    with raw_client as client:
        _login(client, app)

        too_long_name = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "C" * 129,
                "source_type": "VIDEO_FILE",
                "source_uri": "ok.mp4",
            },
        )
        assert too_long_name.status_code == 422
        _validate("ErrorResponse", too_long_name.json())
        assert too_long_name.json()["error_code"] == "VALIDATION_ERROR"

        too_long_lot = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "lot_id": "L" * 65,
                "name": "Valid Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "ok.mp4",
            },
        )
        assert too_long_lot.status_code == 422
        _validate("ErrorResponse", too_long_lot.json())
        assert too_long_lot.json()["error_code"] == "VALIDATION_ERROR"

        too_long_uri = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Valid Cam 2",
                "source_type": "VIDEO_FILE",
                "source_uri": ("a" * 1021) + ".mp4",
            },
        )
        assert too_long_uri.status_code == 422
        _validate("ErrorResponse", too_long_uri.json())
        assert too_long_uri.json()["error_code"] == "VALIDATION_ERROR"

        cam_id = client.post(
            "/api/v1/cameras",
            headers=ORIGIN_HEADER,
            json={
                "name": "Bounds Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "bounds.mp4",
            },
        ).json()["camera_id"]

        too_long_label = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "Z" * 65,
                "zone_type": "PARKING_SLOT",
                "polygon": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3]],
                "violation_threshold_sec": None,
            },
        )
        assert too_long_label.status_code == 422
        _validate("ErrorResponse", too_long_label.json())
        assert too_long_label.json()["error_code"] == "VALIDATION_ERROR"

        poly_65 = [
            [
                round(0.5 + 0.35 * math.cos(2.0 * math.pi * i / 65), 6),
                round(0.5 + 0.35 * math.sin(2.0 * math.pi * i / 65), 6),
            ]
            for i in range(65)
        ]
        too_many_vertices = client.post(
            f"/api/v1/cameras/{cam_id}/zones",
            headers=ORIGIN_HEADER,
            json={
                "label": "Poly65",
                "zone_type": "PARKING_SLOT",
                "polygon": poly_65,
                "violation_threshold_sec": None,
            },
        )
        assert too_many_vertices.status_code == 422
        _validate("ErrorResponse", too_many_vertices.json())
        assert too_many_vertices.json()["error_code"] == "INVALID_POLYGON"
