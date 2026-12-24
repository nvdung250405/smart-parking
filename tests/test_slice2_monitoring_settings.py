"""Contract and BR-05 tests for Monitoring (FR-05) and System Settings (FR-06)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.core.time_utils import utc_now_iso
from apps.backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_SPEC: dict[str, Any] = yaml.safe_load(
    (REPO_ROOT / "docs" / "contracts" / "openapi.yaml").read_text(encoding="utf-8")
)
ORIGIN_HEADER = {"Origin": "http://127.0.0.1:8000"}


def _validate(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": OPENAPI_SPEC["components"],
    }
    Draft202012Validator(schema).validate(payload)


def _setup_app(tmp_path: Path) -> tuple[Any, TestClient]:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="slice2-mon-launch",
        shutdown_token="slice2-mon-shutdown",
        db_path=tmp_path / "slice2_mon.db",
    )
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    return app, TestClient(app, base_url="http://127.0.0.1:8000")


def test_br05_offline_camera_maps_slots_to_unknown_across_fr05_endpoints(tmp_path: Path) -> None:
    app, raw_client = _setup_app(tmp_path)
    with raw_client as client:
        now = utc_now_iso()
        with app.state.db.write_transaction() as conn:
            conn.executemany(
                """
                INSERT INTO cameras (
                    camera_id, lot_id, name, source_type, source_uri,
                    enabled, connectivity, last_frame_at, created_at, updated_at
                ) VALUES (?, 'default-lot', ?, 'VIDEO_FILE', ?, 1, ?, ?, ?, ?)
                """,
                [
                    ("cam-on", "Online Cam", "on.mp4", "ONLINE", now, now, now),
                    ("cam-off", "Offline Cam", "off.mp4", "OFFLINE", now, now, now),
                ],
            )
            conn.executemany(
                """
                INSERT INTO zones (
                    zone_id, camera_id, label, zone_type, polygon_json,
                    violation_threshold_sec, created_at, updated_at
                ) VALUES (?, ?, ?, 'PARKING_SLOT', '[[0.1,0.1],[0.3,0.1],[0.3,0.3]]', NULL, ?, ?)
                """,
                [
                    ("z-on-empty", "cam-on", "A-1", now, now),
                    ("z-on-occ", "cam-on", "A-2", now, now),
                    ("z-off-stale", "cam-off", "B-1", now, now),
                ],
            )
            conn.executemany(
                """
                INSERT INTO slot_states (zone_id, status, confidence, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                [
                    ("z-on-empty", "EMPTY", 0.91, now),
                    ("z-on-occ", "OCCUPIED", 0.88, now),
                    ("z-off-stale", "EMPTY", 0.95, now),
                ],
            )

        summary_resp = client.get("/api/v1/lots/default-lot/summary")
        assert summary_resp.status_code == 200
        summary = summary_resp.json()
        _validate("LotOccupancySummary", summary)
        assert summary["active_cameras"] == 2
        assert summary["online_cameras"] == 1
        assert summary["total_slots"] == 3
        assert summary["empty_slots"] == 1
        assert summary["occupied_slots"] == 1
        assert summary["unknown_slots"] == 1

        empty_resp = client.get("/api/v1/lots/default-lot/slots", params={"status": "EMPTY"})
        assert empty_resp.status_code == 200
        empty_body = empty_resp.json()
        _validate("LotSlotsResponse", empty_body)
        assert [item["zone_id"] for item in empty_body["items"]] == ["z-on-empty"]

        unknown_resp = client.get("/api/v1/lots/default-lot/slots", params={"status": "UNKNOWN"})
        assert unknown_resp.status_code == 200
        unknown_body = unknown_resp.json()
        _validate("LotSlotsResponse", unknown_body)
        assert len(unknown_body["items"]) == 1
        assert unknown_body["items"][0]["zone_id"] == "z-off-stale"
        assert unknown_body["items"][0]["status"] == "UNKNOWN"
        assert unknown_body["items"][0]["confidence"] is None

        cam_off_resp = client.get("/api/v1/cameras/cam-off/slots")
        assert cam_off_resp.status_code == 200
        cam_off = cam_off_resp.json()
        _validate("CameraSlotsResponse", cam_off)
        assert cam_off["summary"]["unknown_slots"] == 1
        assert cam_off["summary"]["empty_slots"] == 0
        assert cam_off["items"][0]["status"] == "UNKNOWN"
        assert cam_off["items"][0]["confidence"] is None

        assert client.get("/api/v1/lots/missing-lot/summary").status_code == 404
        assert client.get("/api/v1/lots/missing-lot/slots").status_code == 404
        assert client.get("/api/v1/cameras/missing-cam/slots").status_code == 404


def test_system_settings_get_and_patch_validation(tmp_path: Path) -> None:
    app, raw_client = _setup_app(tmp_path)
    with raw_client as client:
        login = client.get(
            "/__launch",
            params={"t": app.state.settings.launch_token},
            follow_redirects=False,
        )
        assert login.status_code == 302

        get_resp = client.get("/api/v1/system/settings")
        assert get_resp.status_code == 200
        initial = get_resp.json()
        _validate("SystemSettingsResponse", initial)
        assert initial["ttl_days"] == 14
        assert initial["snapshot_quota_mb"] == 500
        assert initial["lan_readonly_enabled"] is False
        assert initial["config_version"] == 1

        patch_resp = client.patch(
            "/api/v1/system/settings",
            headers=ORIGIN_HEADER,
            json={"ttl_days": 21, "bottom_band_ratio": 0.35, "lan_readonly_enabled": True},
        )
        assert patch_resp.status_code == 200
        updated = patch_resp.json()
        _validate("SystemSettingsResponse", updated)
        assert updated["ttl_days"] == 21
        assert updated["bottom_band_ratio"] == 0.35
        assert updated["lan_readonly_enabled"] is True
        assert updated["config_version"] == 2


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"ttl_days": 3},
        {"ttl_days": True},
        {"bottom_band_ratio": 0.0},
        {"bottom_band_ratio": True},
        {"config_version": 99},
    ],
)
def test_system_settings_rejects_invalid_updates(
    tmp_path: Path,
    bad_payload: dict[str, Any],
) -> None:
    app, raw_client = _setup_app(tmp_path)
    with raw_client as client:
        login = client.get(
            "/__launch",
            params={"t": app.state.settings.launch_token},
            follow_redirects=False,
        )
        assert login.status_code == 302

        resp = client.patch(
            "/api/v1/system/settings",
            headers=ORIGIN_HEADER,
            json=bad_payload,
        )
        assert resp.status_code == 422
        _validate("ErrorResponse", resp.json())
        assert resp.json()["error_code"] == "VALIDATION_ERROR"
