"""Contract and integration tests for worker_bridge, MJPEG, and SSE (Slice 4B)."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.core.snapshot_storage import MAX_JPEG_BYTES
from apps.backend.core.time_utils import utc_now_iso
from apps.backend.main import create_app
from tests._helpers import load_cv_schema, load_openapi_spec

OPENAPI_SPEC: dict[str, Any] = load_openapi_spec()
CV_SCHEMA: dict[str, Any] = load_cv_schema()
FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
FAKE_JPEG_B64 = base64.b64encode(FAKE_JPEG).decode("ascii")
ORIGIN = {"Origin": "http://127.0.0.1:8000"}
WORKER_TOKEN = "slice4b-worker-token"


def _validate_openapi(schema_name: str, payload: dict[str, Any]) -> None:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": OPENAPI_SPEC["components"],
    }
    Draft202012Validator(schema).validate(payload)


def _validate_cv(def_name: str, payload: dict[str, Any]) -> None:
    schema = {"$ref": f"#/$defs/{def_name}", "$defs": CV_SCHEMA["$defs"]}
    Draft202012Validator(schema).validate(payload)


def _make_app(tmp_path: Path) -> Any:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="s4b-launch",
        shutdown_token="s4b-shutdown",
        worker_token=WORKER_TOKEN,
        worker_spawn_enabled=False,
        db_path=tmp_path / "slice4b_wb.db",
    )
    return create_app(settings=settings, on_shutdown_request=lambda: None)


def _worker_headers() -> dict[str, str]:
    return {"X-Worker-Token": WORKER_TOKEN}


def _login_and_seed(client: TestClient, app: Any) -> tuple[str, str, str]:
    assert (
        client.get(
            "/__launch",
            params={"t": app.state.settings.launch_token},
            follow_redirects=False,
        ).status_code
        == 302
    )
    cam_resp = client.post(
        "/api/v1/cameras",
        headers=ORIGIN,
        json={
            "name": "Bridge Cam",
            "source_type": "RTSP",
            "source_uri": "rtsp://admin:supersecret@10.0.0.20/main",
        },
    )
    assert cam_resp.status_code == 201
    cam_id = cam_resp.json()["camera_id"]

    slot_id = client.post(
        f"/api/v1/cameras/{cam_id}/zones",
        headers=ORIGIN,
        json={
            "label": "S-1",
            "zone_type": "PARKING_SLOT",
            "polygon": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3]],
            "violation_threshold_sec": None,
        },
    ).json()["zone_id"]

    np_id = client.post(
        f"/api/v1/cameras/{cam_id}/zones",
        headers=ORIGIN,
        json={
            "label": "NP-1",
            "zone_type": "NO_PARKING",
            "polygon": [[0.5, 0.5], [0.8, 0.5], [0.8, 0.8]],
            "violation_threshold_sec": 60,
        },
    ).json()["zone_id"]
    return cam_id, slot_id, np_id


def _batch_payload(
    cam_id: str,
    batch_id: str,
    seq: int,
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    now = utc_now_iso()
    return {
        "schema_version": 1,
        "message_type": "WORKER_EVENT_BATCH_REQUEST",
        "batch_id": batch_id,
        "worker_id": "wrk-test-1",
        "camera_id": cam_id,
        "sequence_no": seq,
        "sent_at": now,
        "metrics": {
            "fps": 4.5,
            "inference_ms": 22.0,
            "provider": "CPU",
            "worker_rss_mb": 120.5,
            "last_frame_at": now,
        },
        "events": events,
    }


def test_worker_auth_required_on_all_internal_endpoints(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/__internal/worker/config").status_code == 401
        assert (
            client.get(
                "/__internal/worker/config",
                headers={"X-Worker-Token": "wrong"},
            ).status_code
            == 401
        )
        assert client.post("/__internal/worker/events", json={}).status_code == 401
        assert (
            client.put(
                "/__internal/worker/cameras/cam-1/frame",
                content=FAKE_JPEG,
                headers={"Content-Type": "image/jpeg"},
            ).status_code
            == 401
        )


def test_worker_config_returns_raw_uri_without_logging_secret(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        _login_and_seed(client, app)
        resp = client.get("/__internal/worker/config", headers=_worker_headers())
        assert resp.status_code == 200
        body = resp.json()
        _validate_cv("WorkerConfigResponse", body)
        assert body["settings"]["worker_max_fps"] is None
        assert body["cameras"][0]["source_uri"] == "rtsp://admin:supersecret@10.0.0.20/main"
        assert len(body["cameras"][0]["zones"]) == 2

        patch_resp = client.patch(
            "/api/v1/system/settings",
            headers=ORIGIN,
            json={"worker_max_fps": 2.5},
        )
        assert patch_resp.status_code == 200
        updated_cfg = client.get("/__internal/worker/config", headers=_worker_headers())
        assert updated_cfg.status_code == 200
        updated_body = updated_cfg.json()
        _validate_cv("WorkerConfigResponse", updated_body)
        assert updated_body["settings"]["worker_max_fps"] == 2.5

    log_file = app.state.settings.log_dir / "backend.log"
    assert "supersecret" not in log_file.read_text(encoding="utf-8")


def test_worker_events_all_seven_types_and_idempotency(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, slot_id, np_id = _login_and_seed(client, app)
        now = utc_now_iso()

        bad_anon = _batch_payload(
            cam_id,
            "batch-bad-anon",
            1,
            [
                {
                    "event_id": "e-bad",
                    "event_type": "VIOLATION_OPENED",
                    "occurred_at": now,
                    "violation_id": "vio-bad",
                    "zone_id": np_id,
                    "started_at": now,
                    "detected_at": now,
                    "duration_sec": 60,
                    "snapshot": {
                        "snapshot_id": "snap-bad",
                        "captured_at": now,
                        "anonymized": False,
                        "mime_type": "image/jpeg",
                        "image_base64": FAKE_JPEG_B64,
                    },
                }
            ],
        )
        assert (
            client.post(
                "/__internal/worker/events",
                headers=_worker_headers(),
                json=bad_anon,
            ).status_code
            == 422
        )

        events = [
            {
                "event_id": "e1",
                "event_type": "CONNECTIVITY_CHANGE",
                "occurred_at": now,
                "previous_connectivity": "OFFLINE",
                "new_connectivity": "ONLINE",
                "message": "connected",
            },
            {
                "event_id": "e2",
                "event_type": "SLOT_STATES_SYNC",
                "occurred_at": now,
                "slots": [
                    {
                        "zone_id": slot_id,
                        "status": "OCCUPIED",
                        "confidence": 0.91,
                        "updated_at": now,
                    }
                ],
            },
            {
                "event_id": "e3",
                "event_type": "VIOLATION_OPENED",
                "occurred_at": now,
                "violation_id": "vio-wb-1",
                "zone_id": np_id,
                "started_at": now,
                "detected_at": now,
                "duration_sec": 60,
                "snapshot": {
                    "snapshot_id": "snap-wb-1",
                    "captured_at": now,
                    "anonymized": True,
                    "mime_type": "image/jpeg",
                    "image_base64": FAKE_JPEG_B64,
                },
            },
            {
                "event_id": "e4",
                "event_type": "VIOLATION_UPDATED",
                "occurred_at": now,
                "violation_id": "vio-wb-1",
                "zone_id": np_id,
                "duration_sec": 75,
            },
            {
                "event_id": "e5",
                "event_type": "VIOLATION_ENDED",
                "occurred_at": now,
                "violation_id": "vio-wb-1",
                "zone_id": np_id,
                "ended_at": now,
                "termination_reason": "VEHICLE_LEFT",
                "duration_sec": 75,
            },
            {
                "event_id": "e6",
                "event_type": "STREAM_ERROR",
                "occurred_at": now,
                "error_code": "RTSP_DROP",
                "message": "Failed rtsp://admin:pw999@10.0.0.20/main",
            },
            {
                "event_id": "e7",
                "event_type": "EOF_LOOP_RESET",
                "occurred_at": now,
                "loop_count": 1,
                "message": "loop reset",
            },
        ]
        batch = _batch_payload(cam_id, "batch-all-7", 2, events)
        _validate_cv("WorkerEventBatchRequest", batch)

        first = client.post("/__internal/worker/events", headers=_worker_headers(), json=batch)
        assert first.status_code == 200
        _validate_cv("WorkerEventBatchResponse", first.json())

        # Replaying same batch_id is idempotent and must not duplicate DB rows.
        replay = client.post("/__internal/worker/events", headers=_worker_headers(), json=batch)
        assert replay.status_code == 200
        _validate_cv("WorkerEventBatchResponse", replay.json())

        with app.state.db.connection() as conn:
            vio_count = conn.execute("SELECT COUNT(*) FROM violations").fetchone()[0]
            log_count = conn.execute("SELECT COUNT(*) FROM camera_status_logs").fetchone()[0]
            cam_err = conn.execute(
                "SELECT last_error_message FROM cameras WHERE camera_id = ?",
                (cam_id,),
            ).fetchone()[0]
        assert vio_count == 1
        assert log_count == 3
        assert "pw999" not in str(cam_err)
        assert "***" in str(cam_err)


def test_frame_upload_snapshot_mjpeg_and_sse_streaming(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, slot_id, _ = _login_and_seed(client, app)

        offline_snap = client.get(f"/api/v1/cameras/{cam_id}/snapshot")
        assert offline_snap.status_code == 503
        _validate_openapi("ErrorResponse", offline_snap.json())
        assert offline_snap.json()["error_code"] == "CAMERA_OFFLINE_NO_FRAME"

        assert (
            client.put(
                f"/__internal/worker/cameras/{cam_id}/frame",
                content=b"\x89PNG\r\n\x1a\n",
                headers={**_worker_headers(), "Content-Type": "image/png"},
            ).status_code
            == 415
        )
        assert (
            client.put(
                f"/__internal/worker/cameras/{cam_id}/frame",
                content=FAKE_JPEG + (b"\x00" * MAX_JPEG_BYTES),
                headers={**_worker_headers(), "Content-Type": "image/jpeg"},
            ).status_code
            == 413
        )
        assert (
            client.put(
                f"/__internal/worker/cameras/{cam_id}/frame",
                content=FAKE_JPEG,
                headers={**_worker_headers(), "Content-Type": "image/jpeg"},
            ).status_code
            == 204
        )

        # Mark camera ONLINE via heartbeat batch.
        now = utc_now_iso()
        client.post(
            "/__internal/worker/events",
            headers=_worker_headers(),
            json=_batch_payload(
                cam_id,
                "batch-online",
                1,
                [
                    {
                        "event_id": "eo",
                        "event_type": "CONNECTIVITY_CHANGE",
                        "occurred_at": now,
                        "previous_connectivity": "OFFLINE",
                        "new_connectivity": "ONLINE",
                        "message": "up",
                    }
                ],
            ),
        )

        snap = client.get(f"/api/v1/cameras/{cam_id}/snapshot")
        assert snap.status_code == 200
        assert snap.headers["content-type"] == "image/jpeg"
        assert snap.headers["cache-control"] == "no-store"
        assert snap.content == FAKE_JPEG

        # Verify MJPEG stream yields multipart frame and releases viewer count cleanly.
        app.state.shutdown_event.clear()
        with client.stream("GET", f"/api/v1/cameras/{cam_id}/stream") as stream_resp:
            assert stream_resp.status_code == 200
            assert "multipart/x-mixed-replace" in stream_resp.headers["content-type"]
            chunk = next(stream_resp.iter_bytes())
            assert b"--frame" in chunk
            assert FAKE_JPEG in chunk
            app.state.shutdown_event.set()
        assert app.state.frame_buffer.get_viewer_count(cam_id) == 0

        # Verify SSE emits valid heartbeat and cleans up subscriber.
        app.state.shutdown_event.clear()
        with client.stream("GET", "/api/v1/events/stream") as sse_resp:
            assert sse_resp.status_code == 200
            assert "text/event-stream" in sse_resp.headers["content-type"]
            lines: list[str] = []
            for line in sse_resp.iter_lines():
                lines.append(line)
                if line == "":
                    break
            assert lines[0] == "event: heartbeat"
            hb_data = json.loads(lines[1].removeprefix("data: "))
            _validate_openapi("SseHeartbeatData", hb_data)
            app.state.shutdown_event.set()
        assert app.state.event_bus.subscriber_count() == 0

        # Verify EventBus broadcasts typed SSE payloads matching OpenAPI schemas.
        async def _verify_bus() -> None:
            async with app.state.event_bus.subscribe(
                lot_id="default-lot",
                camera_id=cam_id,
            ) as queue:
                app.state.event_bus.publish(
                    "slot_states_updated",
                    {
                        "camera_id": cam_id,
                        "updated_at": now,
                        "slots": [
                            {
                                "zone_id": slot_id,
                                "status": "EMPTY",
                                "confidence": 0.9,
                                "updated_at": now,
                            }
                        ],
                    },
                    lot_id="default-lot",
                    camera_id=cam_id,
                )
                app.state.event_bus.publish(
                    "camera_connectivity_changed",
                    {
                        "camera_id": cam_id,
                        "previous_connectivity": "ONLINE",
                        "new_connectivity": "OFFLINE",
                        "occurred_at": now,
                    },
                    lot_id="default-lot",
                    camera_id=cam_id,
                )
                ev1_name, ev1_data = await asyncio.wait_for(queue.get(), timeout=1.0)
                ev2_name, ev2_data = await asyncio.wait_for(queue.get(), timeout=1.0)
                assert ev1_name == "slot_states_updated"
                _validate_openapi("SseSlotStatesUpdatedData", ev1_data)
                assert ev2_name == "camera_connectivity_changed"
                _validate_openapi("SseCameraConnectivityChangedData", ev2_data)
            assert app.state.event_bus.subscriber_count() == 0

        asyncio.run(_verify_bus())


def test_duplicate_violation_opened_preserves_active_snapshot_and_validates_timestamps(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, _, np_id = _login_and_seed(client, app)
        started_at = "2026-12-25T10:00:00Z"
        detected_at = "2026-12-25T10:01:00Z"

        bad_ts = _batch_payload(
            cam_id,
            "batch-bad-ts",
            1,
            [
                {
                    "event_id": "e-bad-ts",
                    "event_type": "VIOLATION_OPENED",
                    "occurred_at": detected_at,
                    "violation_id": "vio-bad-ts",
                    "zone_id": np_id,
                    "started_at": detected_at,
                    "detected_at": started_at,
                    "duration_sec": 60,
                    "snapshot": {
                        "snapshot_id": "snap-bad-ts",
                        "captured_at": detected_at,
                        "anonymized": True,
                        "mime_type": "image/jpeg",
                        "image_base64": FAKE_JPEG_B64,
                    },
                }
            ],
        )
        assert (
            client.post(
                "/__internal/worker/events",
                headers=_worker_headers(),
                json=bad_ts,
            ).status_code
            == 422
        )

        open_event = {
            "event_id": "e-open-1",
            "event_type": "VIOLATION_OPENED",
            "occurred_at": detected_at,
            "violation_id": "vio-dup-1",
            "zone_id": np_id,
            "started_at": started_at,
            "detected_at": detected_at,
            "duration_sec": 60,
            "snapshot": {
                "snapshot_id": "snap-dup-1",
                "captured_at": detected_at,
                "anonymized": True,
                "mime_type": "image/jpeg",
                "image_base64": FAKE_JPEG_B64,
            },
        }
        first = client.post(
            "/__internal/worker/events",
            headers=_worker_headers(),
            json=_batch_payload(cam_id, "batch-open-1", 2, [open_event]),
        )
        assert first.status_code == 200
        snap_file = app.state.settings.snapshot_dir / "snap-dup-1.jpg"
        assert snap_file.is_file()

        # Re-sending with a new batch_id and same IDs must not delete the disk file.
        dup = client.post(
            "/__internal/worker/events",
            headers=_worker_headers(),
            json=_batch_payload(cam_id, "batch-open-2", 3, [open_event]),
        )
        assert dup.status_code == 200
        assert snap_file.is_file()
        assert snap_file.read_bytes() == FAKE_JPEG
        img = client.get("/api/v1/snapshots/snap-dup-1/image")
        assert img.status_code == 200
        assert img.content == FAKE_JPEG


def test_disabled_camera_ignores_late_worker_events_and_frames(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, slot_id, np_id = _login_and_seed(client, app)
        now = utc_now_iso()

        # Bring camera ONLINE with occupied slot & open violation, then verify OFFLINE closes them.
        assert (
            client.post(
                "/__internal/worker/events",
                headers=_worker_headers(),
                json=_batch_payload(
                    cam_id,
                    "batch-up-1",
                    1,
                    [
                        {
                            "event_id": "e-up",
                            "event_type": "CONNECTIVITY_CHANGE",
                            "occurred_at": now,
                            "previous_connectivity": "OFFLINE",
                            "new_connectivity": "ONLINE",
                            "message": "connected",
                        },
                        {
                            "event_id": "e-slot",
                            "event_type": "SLOT_STATES_SYNC",
                            "occurred_at": now,
                            "slots": [
                                {
                                    "zone_id": slot_id,
                                    "status": "OCCUPIED",
                                    "confidence": 0.9,
                                    "updated_at": now,
                                }
                            ],
                        },
                        {
                            "event_id": "e-vio",
                            "event_type": "VIOLATION_OPENED",
                            "occurred_at": now,
                            "violation_id": "vio-off-1",
                            "zone_id": np_id,
                            "started_at": now,
                            "detected_at": now,
                            "duration_sec": 60,
                            "snapshot": {
                                "snapshot_id": "snap-off-1",
                                "captured_at": now,
                                "anonymized": True,
                                "mime_type": "image/jpeg",
                                "image_base64": FAKE_JPEG_B64,
                            },
                        },
                    ],
                ),
            ).status_code
            == 200
        )

        assert (
            client.post(
                "/__internal/worker/events",
                headers=_worker_headers(),
                json=_batch_payload(
                    cam_id,
                    "batch-off-1",
                    2,
                    [
                        {
                            "event_id": "e-off",
                            "event_type": "CONNECTIVITY_CHANGE",
                            "occurred_at": now,
                            "previous_connectivity": "ONLINE",
                            "new_connectivity": "OFFLINE",
                            "message": "disconnected",
                        }
                    ],
                ),
            ).status_code
            == 200
        )
        with app.state.db.connection() as conn:
            slot_status = conn.execute(
                "SELECT status FROM slot_states WHERE zone_id = ?",
                (slot_id,),
            ).fetchone()[0]
            vio_row = conn.execute(
                "SELECT ended_at, termination_reason "
                "FROM violations WHERE violation_id = 'vio-off-1'"
            ).fetchone()
        assert slot_status == "UNKNOWN"
        assert vio_row["ended_at"] is not None
        assert vio_row["termination_reason"] == "CAMERA_OFFLINE"

        # Disable camera and verify late ONLINE batch and frame upload are ignored.
        disable_resp = client.patch(
            f"/api/v1/cameras/{cam_id}",
            headers=ORIGIN,
            json={"enabled": False},
        )
        assert disable_resp.status_code == 200

        late_batch = client.post(
            "/__internal/worker/events",
            headers=_worker_headers(),
            json=_batch_payload(
                cam_id,
                "batch-late-disabled",
                3,
                [
                    {
                        "event_id": "e-late-online",
                        "event_type": "CONNECTIVITY_CHANGE",
                        "occurred_at": now,
                        "previous_connectivity": "OFFLINE",
                        "new_connectivity": "ONLINE",
                        "message": "late online",
                    }
                ],
            ),
        )
        assert late_batch.status_code == 200
        assert late_batch.json()["stream_needed"] is False
        assert client.get(f"/api/v1/cameras/{cam_id}").json()["connectivity"] == "OFFLINE"

        late_frame = client.put(
            f"/__internal/worker/cameras/{cam_id}/frame",
            content=FAKE_JPEG,
            headers={**_worker_headers(), "Content-Type": "image/jpeg"},
        )
        assert late_frame.status_code == 204
        assert app.state.frame_buffer.get_latest_frame(cam_id) is None


def test_worker_bridge_rejects_invalid_calendar_timestamps_and_clamps_out_of_order_events(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, _, np_id = _login_and_seed(client, app)

        # Invalid calendar timestamp in worker batch must return 422, not 500.
        bad_cal = _batch_payload(
            cam_id,
            "batch-bad-cal",
            1,
            [
                {
                    "event_id": "e-bad-cal",
                    "event_type": "VIOLATION_OPENED",
                    "occurred_at": "2026-02-31T10:00:00Z",
                    "violation_id": "vio-bad-cal",
                    "zone_id": np_id,
                    "started_at": "2026-02-31T10:00:00Z",
                    "detected_at": "2026-02-31T10:00:00Z",
                    "duration_sec": 60,
                    "snapshot": {
                        "snapshot_id": "snap-bad-cal",
                        "captured_at": "2026-02-31T10:00:00Z",
                        "anonymized": True,
                        "mime_type": "image/jpeg",
                        "image_base64": FAKE_JPEG_B64,
                    },
                }
            ],
        )
        bad_cal_resp = client.post(
            "/__internal/worker/events",
            headers=_worker_headers(),
            json=bad_cal,
        )
        assert bad_cal_resp.status_code == 422
        _validate_openapi("ErrorResponse", bad_cal_resp.json())

        # Invalid calendar timestamp on violations list query must return 422.
        bad_query = client.get(
            "/api/v1/violations",
            params={"from": "2026-02-31T10:00:00Z"},
        )
        assert bad_query.status_code == 422
        _validate_openapi("ErrorResponse", bad_query.json())

        # Open violation at 10:05:00Z with duration_sec=80, then send regressive update
        # and out-of-order end with ended_at < started_at and smaller duration_sec.
        started_at = "2026-12-25T10:05:00Z"
        detected_at = "2026-12-25T10:06:00Z"
        assert (
            client.post(
                "/__internal/worker/events",
                headers=_worker_headers(),
                json=_batch_payload(
                    cam_id,
                    "batch-clamp-open",
                    2,
                    [
                        {
                            "event_id": "e-open",
                            "event_type": "VIOLATION_OPENED",
                            "occurred_at": detected_at,
                            "violation_id": "vio-clamp-1",
                            "zone_id": np_id,
                            "started_at": started_at,
                            "detected_at": detected_at,
                            "duration_sec": 80,
                            "snapshot": {
                                "snapshot_id": "snap-clamp-1",
                                "captured_at": detected_at,
                                "anonymized": True,
                                "mime_type": "image/jpeg",
                                "image_base64": FAKE_JPEG_B64,
                            },
                        }
                    ],
                ),
            ).status_code
            == 200
        )

        # Late ViolationUpdatedEvent with smaller duration must not regress duration_sec.
        assert (
            client.post(
                "/__internal/worker/events",
                headers=_worker_headers(),
                json=_batch_payload(
                    cam_id,
                    "batch-clamp-upd",
                    3,
                    [
                        {
                            "event_id": "e-upd",
                            "event_type": "VIOLATION_UPDATED",
                            "occurred_at": "2026-12-25T10:06:10Z",
                            "violation_id": "vio-clamp-1",
                            "zone_id": np_id,
                            "duration_sec": 65,
                        }
                    ],
                ),
            ).status_code
            == 200
        )
        assert client.get("/api/v1/violations/vio-clamp-1").json()["duration_sec"] == 80

        # Out-of-order ViolationEndedEvent with ended_at < started_at must clamp without 500.
        end_resp = client.post(
            "/__internal/worker/events",
            headers=_worker_headers(),
            json=_batch_payload(
                cam_id,
                "batch-clamp-end",
                4,
                [
                    {
                        "event_id": "e-end",
                        "event_type": "VIOLATION_ENDED",
                        "occurred_at": "2026-12-25T10:06:20Z",
                        "violation_id": "vio-clamp-1",
                        "zone_id": np_id,
                        "ended_at": "2026-12-25T10:04:00Z",
                        "termination_reason": "VEHICLE_LEFT",
                        "duration_sec": 50,
                    }
                ],
            ),
        )
        assert end_resp.status_code == 200
        ended_vio = client.get("/api/v1/violations/vio-clamp-1").json()
        assert ended_vio["ended_at"] == started_at
        assert ended_vio["duration_sec"] == 80
        assert ended_vio["termination_reason"] == "VEHICLE_LEFT"


def test_concurrent_same_batch_id_ingests_once_and_streaming_caps_return_503(
    tmp_path: Path,
) -> None:
    import threading

    from apps.backend.domains.worker_bridge.schemas import WorkerEventBatchRequest

    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cam_id, _, _ = _login_and_seed(client, app)
        now = utc_now_iso()
        batch_model = WorkerEventBatchRequest.model_validate(
            _batch_payload(
                cam_id,
                "batch-concurrent-1",
                1,
                [
                    {
                        "event_id": "e-conc-1",
                        "event_type": "EOF_LOOP_RESET",
                        "occurred_at": now,
                        "loop_count": 1,
                        "message": "concurrent loop reset",
                    }
                ],
            )
        )

        # Force two threads to call ingest_batch simultaneously with identical batch_id.
        entered = threading.Event()
        release = threading.Event()
        original_process = app.state.worker_bridge._process_new_batch
        process_calls = 0

        def _slow_process(b: WorkerEventBatchRequest) -> dict[str, Any]:
            nonlocal process_calls
            process_calls += 1
            entered.set()
            release.wait(timeout=3.0)
            return original_process(b)

        app.state.worker_bridge._process_new_batch = _slow_process
        results: list[dict[str, Any]] = []
        errors: list[Exception] = []

        def _worker_call() -> None:
            try:
                results.append(app.state.worker_bridge.ingest_batch(batch_model))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_worker_call)
        t2 = threading.Thread(target=_worker_call)
        t1.start()
        assert entered.wait(timeout=2.0)
        t2.start()
        release.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        assert not errors
        assert len(results) == 2
        assert process_calls == 1
        with app.state.db.connection() as conn:
            log_cnt = conn.execute(
                "SELECT COUNT(*) FROM camera_status_logs WHERE event_type = 'EOF_LOOP_RESET'"
            ).fetchone()[0]
        assert log_cnt == 1

        # Streaming body > MAX_JPEG_BYTES without Content-Length returns 413 early.
        def _oversized_chunks() -> Any:
            yield FAKE_JPEG
            for _ in range(10):
                yield b"\x00" * (64 * 1024)

        chunked_413 = client.put(
            f"/__internal/worker/cameras/{cam_id}/frame",
            content=_oversized_chunks(),
            headers={**_worker_headers(), "Content-Type": "image/jpeg"},
        )
        assert chunked_413.status_code == 413
        _validate_openapi("ErrorResponse", chunked_413.json())

        # Exhaust EventBus and FrameBuffer caps and verify endpoints return HTTP 503 JSON.
        app.state.event_bus._max_subscribers = 1
        app.state.frame_buffer._max_viewers_per_camera = 1
        with app.state.frame_buffer.acquire_viewer(cam_id):
            mjpeg_503 = client.get(f"/api/v1/cameras/{cam_id}/stream")
            assert mjpeg_503.status_code == 503
            _validate_openapi("ErrorResponse", mjpeg_503.json())
            assert mjpeg_503.json()["error_code"] == "SERVICE_UNAVAILABLE"

        async def _verify_sse_503() -> None:
            import httpx

            async with app.state.event_bus.subscribe(lot_id="default-lot"):
                transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://127.0.0.1:8000",
                ) as ac:
                    sse_503 = await ac.get("/api/v1/events/stream")
                    assert sse_503.status_code == 503
                    _validate_openapi("ErrorResponse", sse_503.json())
                    assert sse_503.json()["error_code"] == "SERVICE_UNAVAILABLE"

        asyncio.run(_verify_sse_503())
