"""Unit and contract tests for Sub-slice 4A ingestion and reporter modules."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from apps.backend.core.config import AppSettings
from apps.backend.core.logging import close_logging_handlers
from apps.backend.core.time_utils import utc_now_iso
from apps.backend.main import create_app
from apps.cv_worker.ingestion import (
    CameraStreamReader,
    CapturedFrame,
    LatestFrameBuffer,
    ReaderSignal,
    mask_rtsp_uri,
)
from apps.cv_worker.reporter import WorkerReporter
from tests._helpers import load_cv_schema

CV_SCHEMA: dict[str, Any] = load_cv_schema()
ORIGIN = {"Origin": "http://127.0.0.1:8000"}
WORKER_TOKEN = "slice4a-worker-token"


def _validate_cv(def_name: str, payload: dict[str, Any]) -> None:
    schema = {"$ref": f"#/$defs/{def_name}", "$defs": CV_SCHEMA["$defs"]}
    Draft202012Validator(schema).validate(payload)


def _write_sample_avi(video_path: Path, frame_count: int = 6) -> Path:
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(video_path), fourcc, 15.0, (64, 48))
    assert writer.isOpened(), "Failed to open cv2.VideoWriter for MJPG test clip"
    try:
        for idx in range(frame_count):
            frame = np.full((48, 64, 3), fill_value=idx * 35, dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()
    return video_path


def _wait_until(predicate: Any, timeout_sec: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _encode_test_jpeg() -> bytes:
    image = np.full((48, 64, 3), fill_value=120, dtype=np.uint8)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    return bytes(encoded)


class _SyncASGITransport(httpx.BaseTransport):
    """Sync adapter around httpx.ASGITransport that also records outgoing requests."""

    def __init__(self, app: Any) -> None:
        self._asgi = httpx.ASGITransport(app=app)
        self.recorded_requests: list[tuple[str, str, bytes]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        self.recorded_requests.append((request.method, request.url.path, body))

        async def _dispatch() -> httpx.Response:
            async_req = httpx.Request(
                method=request.method,
                url=request.url,
                headers=request.headers,
                content=body,
            )
            resp = await self._asgi.handle_async_request(async_req)
            content = await resp.aread()
            return httpx.Response(
                status_code=resp.status_code,
                headers=resp.headers,
                content=content,
                request=request,
            )

        return asyncio.run(_dispatch())


def test_mask_rtsp_uri_hides_passwords_and_preserves_other_text() -> None:
    raw = (
        "Failed rtsp://admin:p@ss:word!1$%20@10.0.0.10:554/stream "
        "and RTSPS://ops:Secret#Key@cam.local/live"
    )
    masked = mask_rtsp_uri(raw)
    assert "p@ss:word!1$%20" not in masked
    assert "rtsp://admin:***@10.0.0.10:554/stream" in masked
    assert "Secret" not in masked
    assert "RTSPS://ops:***@cam.local/live" in masked
    assert mask_rtsp_uri("http://example.com/path with spaces") == (
        "http://example.com/path with spaces"
    )
    assert mask_rtsp_uri("plain message without uri") == "plain message without uri"


def test_latest_frame_buffer_drops_oldest_and_keeps_latest() -> None:
    buf = LatestFrameBuffer()
    for seq in range(1, 6):
        buf.put(
            CapturedFrame(
                camera_id="cam-1",
                frame_bgr=np.full((8, 8, 3), fill_value=seq, dtype=np.uint8),
                captured_mono=float(seq),
                captured_utc="2026-12-24T00:00:00Z",
                frame_seq=seq,
            )
        )

    assert buf.dropped_count == 4
    latest = buf.pop_latest()
    assert latest is not None
    assert latest.frame_seq == 5
    assert int(latest.frame_bgr[0, 0, 0]) == 5
    assert buf.pop_latest() is None


def test_camera_stream_reader_loops_video_file_and_emits_eof_signal(tmp_path: Path) -> None:
    video_path = _write_sample_avi(tmp_path / "sample.avi", frame_count=6)
    reader = CameraStreamReader(
        camera_id="cam-loop",
        source_type="VIDEO_FILE",
        source_uri=str(video_path),
        loop_enabled=True,
    )
    reader.start()
    try:
        assert _wait_until(lambda: reader.loop_count >= 1, timeout_sec=5.0)
        signals = reader.buffer.drain_signals()
        eof_signals = [sig for sig in signals if sig.kind == "EOF_LOOP_RESET"]
        assert eof_signals
        assert eof_signals[0].loop_count == 1
        assert _wait_until(lambda: reader.buffer.pop_latest() is not None, timeout_sec=2.0)
    finally:
        reader.stop()
    assert not reader.is_alive()


def test_camera_stream_reader_non_loop_reads_all_frames_and_stops(tmp_path: Path) -> None:
    video_path = _write_sample_avi(tmp_path / "sample.avi", frame_count=6)
    reads_ok = 0

    class _CountingCapture:
        def __init__(self, uri: str) -> None:
            self._inner = cv2.VideoCapture(uri)

        def isOpened(self) -> bool:
            return bool(self._inner.isOpened())

        def read(self) -> tuple[bool, Any]:
            nonlocal reads_ok
            ok, frame = self._inner.read()
            if ok and frame is not None:
                reads_ok += 1
            return ok, frame

        def set(self, prop_id: int, value: float) -> bool:
            return bool(self._inner.set(prop_id, value))

        def release(self) -> None:
            self._inner.release()

    reader = CameraStreamReader(
        camera_id="cam-once",
        source_type="VIDEO_FILE",
        source_uri=str(video_path),
        loop_enabled=False,
        capture_factory=_CountingCapture,
    )
    reader.start()
    try:
        assert _wait_until(lambda: not reader.is_alive(), timeout_sec=5.0)
        assert reads_ok == 6
        assert reader.loop_count == 0
        signals = reader.buffer.drain_signals()
        assert all(sig.kind != "EOF_LOOP_RESET" for sig in signals)
        assert reader.buffer.pop_latest() is not None
    finally:
        reader.stop()


def test_camera_stream_reader_masks_rtsp_password_on_failure() -> None:
    secret_pw = "UltraS3cr3t!"
    rtsp_uri = f"rtsp://admin:{secret_pw}@192.0.2.10:554/main"

    def _failing_factory(uri: str) -> Any:
        raise RuntimeError(f"cannot open {uri}")

    reader = CameraStreamReader(
        camera_id="cam-bad-rtsp",
        source_type="RTSP",
        source_uri=rtsp_uri,
        loop_enabled=False,
        capture_factory=_failing_factory,
        backoff_schedule_sec=(0.05, 0.1),
    )
    reader.start()
    try:
        assert _wait_until(lambda: reader.last_error is not None, timeout_sec=3.0)
        signals = reader.buffer.drain_signals()
        error_signals = [sig for sig in signals if sig.kind == "STREAM_ERROR"]
        assert error_signals
        for msg in (error_signals[0].message, reader.last_error or ""):
            assert secret_pw not in msg
            assert "***" in msg
    finally:
        reader.stop()
    assert not reader.is_alive()


def test_worker_reporter_contract_against_backend_asgi(tmp_path: Path) -> None:
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="s4a-launch",
        shutdown_token="s4a-shutdown",
        worker_token=WORKER_TOKEN,
        worker_spawn_enabled=False,
        db_path=tmp_path / "slice4a.db",
    )
    app = create_app(settings=settings, on_shutdown_request=lambda: None)
    transport = _SyncASGITransport(app)
    reporter = WorkerReporter(
        backend_url="http://127.0.0.1:8000",
        worker_token=WORKER_TOKEN,
        worker_id="wrk-s4a-test",
        transport=transport,
    )
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            launch_resp = client.get(
                "/__launch",
                params={"t": settings.launch_token},
                follow_redirects=False,
            )
            assert launch_resp.status_code == 302
            cam_resp = client.post(
                "/api/v1/cameras",
                headers=ORIGIN,
                json={
                    "name": "Reporter Cam",
                    "source_type": "RTSP",
                    "source_uri": "rtsp://admin:pass123@10.0.0.30/stream",
                },
            )
            assert cam_resp.status_code == 201
            camera_id = cam_resp.json()["camera_id"]

            config = reporter.fetch_config()
            _validate_cv("WorkerConfigResponse", config)
            assert any(cam["camera_id"] == camera_id for cam in config["cameras"])

            now = utc_now_iso()
            batch_resp = reporter.send_event_batch(
                camera_id=camera_id,
                sequence_no=1,
                sent_at=now,
                metrics={
                    "fps": 5.0,
                    "inference_ms": 18.5,
                    "provider": "CPU",
                    "worker_rss_mb": 96.2,
                    "last_frame_at": now,
                },
                events=[],
            )
            _validate_cv("WorkerEventBatchResponse", batch_resp)
            assert batch_resp["accepted"] is True

            post_bodies = [
                body
                for method, path, body in transport.recorded_requests
                if method == "POST" and path == "/__internal/worker/events"
            ]
            assert len(post_bodies) == 1
            _validate_cv("WorkerEventBatchRequest", json.loads(post_bodies[0].decode("utf-8")))

            jpeg_bytes = _encode_test_jpeg()
            assert reporter.upload_frame(camera_id, jpeg_bytes) is True
            assert app.state.frame_buffer.get_latest_frame(camera_id) == jpeg_bytes
    finally:
        reporter.close()
        close_logging_handlers(app.state.logger)


def test_camera_stream_reader_rtsp_unreachable_fails_fast_without_30s_hang() -> None:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        unused_port = int(sock.getsockname()[1])

    reader = CameraStreamReader(
        camera_id="cam-rtsp-fast-fail",
        source_type="RTSP",
        source_uri=f"rtsp://testuser:secretpw@127.0.0.1:{unused_port}/cam1",
        loop_enabled=False,
        backoff_schedule_sec=(1.0,),
    )
    start = time.monotonic()
    reader.start()
    try:
        assert _wait_until(lambda: reader.last_error is not None, timeout_sec=10.0)
        elapsed = time.monotonic() - start
        assert elapsed < 10.0
        signals = reader.buffer.drain_signals()
        errors = [sig for sig in signals if sig.kind == "STREAM_ERROR"]
        assert errors
        assert errors[0].error_code == "STREAM_OPEN_FAILED"
        assert "secretpw" not in errors[0].message
        assert "***" in errors[0].message
    finally:
        reader.stop(timeout_sec=6.0)
    assert not reader.is_alive()


def test_eof_loop_reset_clears_unread_pre_eof_frame_atomically() -> None:
    buf = LatestFrameBuffer()
    buf.put(
        CapturedFrame(
            camera_id="cam-1",
            frame_bgr=np.full((8, 8, 3), fill_value=99, dtype=np.uint8),
            captured_mono=10.0,
            captured_utc="2026-12-24T00:00:10Z",
            frame_seq=1,
        )
    )
    buf.push_signal_and_clear_frame(
        ReaderSignal(
            kind="EOF_LOOP_RESET",
            occurred_at="2026-12-24T00:00:11Z",
            message="Reached EOF",
            loop_count=1,
        )
    )

    assert buf.pop_latest() is None
    signals = buf.drain_signals()
    assert len(signals) == 1
    assert signals[0].kind == "EOF_LOOP_RESET"
    assert signals[0].loop_count == 1


def test_worker_reporter_disables_system_proxy_trust_env() -> None:
    reporter = WorkerReporter(
        backend_url="http://127.0.0.1:8000",
        worker_token=WORKER_TOKEN,
        worker_id="wrk-no-proxy",
    )
    try:
        assert reporter._client._trust_env is False
    finally:
        reporter.close()
