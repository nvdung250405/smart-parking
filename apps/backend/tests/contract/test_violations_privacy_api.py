"""Contract and privacy tests for Violations, Snapshots, TTL, and FIFO quota (Slice 4B)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.main import create_app
from tests._helpers import load_openapi_spec

OPENAPI_SPEC: dict[str, Any] = load_openapi_spec()
FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
ORIGIN = {"Origin": "http://127.0.0.1:8000"}


def _validate(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": OPENAPI_SPEC["components"],
    }
    Draft202012Validator(schema).validate(payload)


def _utc(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_app(tmp_path: Path) -> Any:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="s4b-vio-launch",
        shutdown_token="s4b-vio-shutdown",
        worker_spawn_enabled=False,
        db_path=tmp_path / "slice4b_vio.db",
    )
    return create_app(settings=settings, on_shutdown_request=lambda: None)


def _seed_violation_with_snapshot(
    app: Any,
    *,
    vio_id: str,
    snap_id: str,
    started_at: str,
    expires_at: str,
    file_size_override: int | None = None,
    status: str = "OPEN",
) -> None:
    file_path, actual_size = app.state.snapshot_storage.save_anonymized_snapshot(snap_id, FAKE_JPEG)
    size = file_size_override if file_size_override is not None else actual_size
    with app.state.db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO violations (
                violation_id, camera_id, zone_id, camera_name_snapshot,
                zone_label_snapshot, started_at, detected_at, duration_sec,
                status, created_at, updated_at
            ) VALUES (?, NULL, NULL, 'Cam A', 'NoPark', ?, ?, 60, ?, ?, ?)
            """,
            (vio_id, started_at, started_at, status, started_at, started_at),
        )
        conn.execute(
            """
            INSERT INTO snapshots (
                snapshot_id, violation_id, captured_at, anonymized,
                expires_at, storage_status, file_path, file_size_bytes, deleted_at
            ) VALUES (?, ?, ?, 1, ?, 'ACTIVE', ?, ?, NULL)
            """,
            (snap_id, vio_id, started_at, expires_at, file_path, size),
        )


def test_violations_pagination_filters_and_status_transitions(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    base = datetime(2026, 12, 24, 1, 0, 0, tzinfo=UTC)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        for i in range(5):
            ts = _utc(base + timedelta(minutes=i))
            _seed_violation_with_snapshot(
                app,
                vio_id=f"vio-{i}",
                snap_id=f"snap-{i}",
                started_at=ts,
                expires_at=_utc(base + timedelta(days=14)),
            )

        page1 = client.get("/api/v1/violations", params={"limit": 2})
        assert page1.status_code == 200
        body1 = page1.json()
        _validate("ViolationListResponse", body1)
        assert [v["violation_id"] for v in body1["items"]] == ["vio-4", "vio-3"]
        assert body1["pagination"]["has_more"] is True

        page2 = client.get(
            "/api/v1/violations",
            params={"limit": 2, "cursor": body1["pagination"]["next_cursor"]},
        )
        assert page2.status_code == 200
        body2 = page2.json()
        _validate("ViolationListResponse", body2)
        assert [v["violation_id"] for v in body2["items"]] == ["vio-2", "vio-1"]

        page3 = client.get(
            "/api/v1/violations",
            params={"limit": 2, "cursor": body2["pagination"]["next_cursor"]},
        )
        assert page3.status_code == 200
        body3 = page3.json()
        assert [v["violation_id"] for v in body3["items"]] == ["vio-0"]
        assert body3["pagination"]["has_more"] is False

        assert client.get("/api/v1/violations", params={"cursor": "bad!!!"}).status_code == 400

        # Mutating requires session cookie and Origin.
        assert (
            client.patch(
                "/api/v1/violations/vio-4",
                headers=ORIGIN,
                json={"status": "ACKNOWLEDGED"},
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/__launch",
                params={"t": app.state.settings.launch_token},
                follow_redirects=False,
            ).status_code
            == 302
        )
        assert (
            client.patch(
                "/api/v1/violations/vio-4",
                json={"status": "ACKNOWLEDGED"},
            ).status_code
            == 403
        )

        ack = client.patch(
            "/api/v1/violations/vio-4",
            headers=ORIGIN,
            json={"status": "ACKNOWLEDGED"},
        )
        assert ack.status_code == 200
        _validate("ViolationResponse", ack.json())
        assert ack.json()["status"] == "ACKNOWLEDGED"

        res = client.patch(
            "/api/v1/violations/vio-4",
            headers=ORIGIN,
            json={"status": "RESOLVED"},
        )
        assert res.status_code == 200
        _validate("ViolationResponse", res.json())
        assert res.json()["status"] == "RESOLVED"

        back = client.patch(
            "/api/v1/violations/vio-4",
            headers=ORIGIN,
            json={"status": "ACKNOWLEDGED"},
        )
        assert back.status_code == 409
        _validate("ErrorResponse", back.json())
        assert back.json()["error_code"] == "INVALID_STATUS_TRANSITION"

        direct_resolve = client.patch(
            "/api/v1/violations/vio-3",
            headers=ORIGIN,
            json={"status": "RESOLVED"},
        )
        assert direct_resolve.status_code == 200
        assert direct_resolve.json()["status"] == "RESOLVED"


def test_snapshot_image_ttl_expiration_and_fifo_quota(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Expired snapshot for TTL check.
        _seed_violation_with_snapshot(
            app,
            vio_id="vio-ttl",
            snap_id="snap-ttl",
            started_at=_utc(base),
            expires_at=_utc(base + timedelta(days=7)),
        )
        # Active snapshots for FIFO quota check (60 MB each vs 100 MB quota).
        _seed_violation_with_snapshot(
            app,
            vio_id="vio-old",
            snap_id="snap-old",
            started_at=_utc(base + timedelta(days=10)),
            expires_at=_utc(base + timedelta(days=40)),
            file_size_override=60 * 1024 * 1024,
        )
        _seed_violation_with_snapshot(
            app,
            vio_id="vio-new",
            snap_id="snap-new",
            started_at=_utc(base + timedelta(days=11)),
            expires_at=_utc(base + timedelta(days=41)),
            file_size_override=60 * 1024 * 1024,
        )

        active = client.get("/api/v1/snapshots/snap-ttl/image")
        assert active.status_code == 200
        assert active.headers["content-type"] == "image/jpeg"
        assert active.headers["cache-control"] == "private, max-age=3600"
        assert active.content == FAKE_JPEG

        leftover_tmp = app.state.settings.snapshot_dir / "orphan.jpg.tmp"
        leftover_tmp.write_bytes(b"partial")

        removed_ttl = app.state.snapshot_storage.enforce_ttl(
            app.state.db,
            _utc(base + timedelta(days=8)),
        )
        assert removed_ttl == 1
        assert not (app.state.settings.snapshot_dir / "snap-ttl.jpg").exists()
        assert not leftover_tmp.exists()

        ttl_gone = client.get("/api/v1/snapshots/snap-ttl/image")
        assert ttl_gone.status_code == 410
        _validate("ErrorResponse", ttl_gone.json())
        assert ttl_gone.json()["error_code"] == "SNAPSHOT_EXPIRED_TTL"

        vio_after_ttl = client.get("/api/v1/violations/vio-ttl")
        assert vio_after_ttl.status_code == 200
        _validate("ViolationResponse", vio_after_ttl.json())
        assert vio_after_ttl.json()["snapshot"]["image_url"] is None

        evicted = app.state.snapshot_storage.enforce_quota(
            app.state.db,
            quota_mb=100,
            now_utc=_utc(base + timedelta(days=12)),
            logger=app.state.logger,
        )
        assert evicted == 1
        assert not (app.state.settings.snapshot_dir / "snap-old.jpg").exists()

        quota_gone = client.get("/api/v1/snapshots/snap-old/image")
        assert quota_gone.status_code == 410
        _validate("ErrorResponse", quota_gone.json())
        assert quota_gone.json()["error_code"] == "SNAPSHOT_EVICTED_QUOTA"

        kept = client.get("/api/v1/snapshots/snap-new/image")
        assert kept.status_code == 200
        assert kept.content == FAKE_JPEG
