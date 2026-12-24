"""STRIDE security matrix tests for Slice 2 (CSRF and Loopback vs LAN FR-05)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_SPEC: dict[str, Any] = yaml.safe_load(
    (REPO_ROOT / "docs" / "contracts" / "openapi.yaml").read_text(encoding="utf-8")
)
LOCAL_ORIGIN = {"Origin": "http://127.0.0.1:8000"}
LAN_HOST = "192.168.1.50:8000"
LAN_API_KEY = "ext-lan-secret-key"


def _validate(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": OPENAPI_SPEC["components"],
    }
    Draft202012Validator(schema).validate(payload)


def _make_app(tmp_path: Path) -> Any:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="slice2-sec-launch",
        shutdown_token="slice2-sec-shutdown",
        db_path=tmp_path / "slice2_sec.db",
        external_api_key=LAN_API_KEY,
        extra_allowed_hosts=frozenset({LAN_HOST}),
    )
    return create_app(settings=settings, on_shutdown_request=lambda: None)


def test_mutating_routes_require_session_and_same_origin(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        for method, path, body in [
            (
                "POST",
                "/api/v1/cameras",
                {"name": "C1", "source_type": "VIDEO_FILE", "source_uri": "a.mp4"},
            ),
            ("PATCH", "/api/v1/system/settings", {"ttl_days": 20}),
        ]:
            no_cookie = client.request(method, path, headers=LOCAL_ORIGIN, json=body)
            assert no_cookie.status_code == 401
            _validate("ErrorResponse", no_cookie.json())

        assert (
            client.get(
                "/__launch",
                params={"t": app.state.settings.launch_token},
                follow_redirects=False,
            ).status_code
            == 302
        )

        no_origin = client.patch("/api/v1/system/settings", json={"ttl_days": 20})
        assert no_origin.status_code == 403
        _validate("ErrorResponse", no_origin.json())

        bad_origin = client.patch(
            "/api/v1/system/settings",
            headers={"Origin": "http://evil.example.com"},
            json={"ttl_days": 20},
        )
        assert bad_origin.status_code == 403
        _validate("ErrorResponse", bad_origin.json())


def test_loopback_vs_lan_readonly_matrix(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as local_client:
        assert (
            local_client.get(
                "/__launch",
                params={"t": app.state.settings.launch_token},
                follow_redirects=False,
            ).status_code
            == 302
        )
        cam_id = local_client.post(
            "/api/v1/cameras",
            headers=LOCAL_ORIGIN,
            json={"name": "LAN Cam", "source_type": "VIDEO_FILE", "source_uri": "lan.mp4"},
        ).json()["camera_id"]

        async def _lan_checks(enabled: bool) -> None:
            transport = httpx.ASGITransport(app=app, client=("192.168.1.99", 54321))
            async with httpx.AsyncClient(
                transport=transport,
                base_url=f"http://{LAN_HOST}",
            ) as lan:
                if not enabled:
                    blocked = await lan.get(
                        "/api/v1/lots/default-lot/summary",
                        headers={"X-API-Key": LAN_API_KEY},
                    )
                    assert blocked.status_code == 403
                    _validate("ErrorResponse", blocked.json())
                    assert blocked.json()["error_code"] == "FORBIDDEN_ORIGIN"
                    return

                for method, path in [
                    ("GET", "/api/v1/cameras"),
                    ("GET", "/api/v1/system/settings"),
                    ("POST", "/api/v1/cameras"),
                ]:
                    denied = await lan.request(
                        method,
                        path,
                        headers={"X-API-Key": LAN_API_KEY},
                    )
                    assert denied.status_code == 403
                    _validate("ErrorResponse", denied.json())
                    assert denied.json()["error_code"] == "FORBIDDEN_ORIGIN"

                evil_host = await lan.get(
                    "/api/v1/lots/default-lot/summary",
                    headers={"Host": "evil.example.com", "X-API-Key": LAN_API_KEY},
                )
                assert evil_host.status_code == 403
                _validate("ErrorResponse", evil_host.json())

                for path, schema_name in [
                    ("/api/v1/lots/default-lot/summary", "LotOccupancySummary"),
                    ("/api/v1/lots/default-lot/slots", "LotSlotsResponse"),
                    (f"/api/v1/cameras/{cam_id}/slots", "CameraSlotsResponse"),
                ]:
                    no_key = await lan.get(path)
                    assert no_key.status_code == 401
                    _validate("ErrorResponse", no_key.json())

                    bad_key = await lan.get(path, headers={"X-API-Key": "wrong-key"})
                    assert bad_key.status_code == 401
                    _validate("ErrorResponse", bad_key.json())

                    ok = await lan.get(path, headers={"X-API-Key": LAN_API_KEY})
                    assert ok.status_code == 200
                    _validate(schema_name, ok.json())

        asyncio.run(_lan_checks(enabled=False))

        enable_resp = local_client.patch(
            "/api/v1/system/settings",
            headers=LOCAL_ORIGIN,
            json={"lan_readonly_enabled": True},
        )
        assert enable_resp.status_code == 200

        asyncio.run(_lan_checks(enabled=True))

        assert local_client.get("/api/v1/lots/default-lot/summary").status_code == 200
        assert local_client.get("/api/v1/lots/default-lot/slots").status_code == 200
        assert local_client.get(f"/api/v1/cameras/{cam_id}/slots").status_code == 200
