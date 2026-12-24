"""End-to-end integration tests for Sub-slice 4A CVWorkerApp -> Backend 4B."""

from __future__ import annotations

import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np
import uvicorn

from apps.backend.core.config import AppSettings
from apps.backend.core.logging import close_logging_handlers
from apps.backend.main import create_app
from apps.cv_worker.detector import ExecutionProviderName, FrameDetections
from apps.cv_worker.ingestion import CapturedFrame, LatestFrameBuffer
from apps.cv_worker.reporter import WorkerReporter
from apps.cv_worker.spatial import NormalizedBBox, VehicleDetection
from apps.cv_worker.worker import CVWorkerApp, get_process_rss_mb, is_process_alive


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _write_sample_avi(video_path: Path, frame_count: int = 20, fps: float = 2.0) -> None:
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(video_path), fourcc, fps, (640, 360))
    assert writer.isOpened()
    try:
        for idx in range(frame_count):
            frame = np.full((360, 640, 3), 40 + idx * 10, dtype=np.uint8)
            for row in range(180, 300, 10):
                for col in range(120, 360, 10):
                    if ((row // 10) + (col // 10)) % 2 == 0:
                        frame[row : row + 10, col : col + 10] = (240, 240, 240)
            for row in range(60, 180, 8):
                for col in range(420, 520, 8):
                    if ((row // 8) + (col // 8)) % 2 == 0:
                        frame[row : row + 8, col : col + 8] = (255, 255, 255)
            writer.write(frame)
    finally:
        writer.release()


def _wait_until(predicate: Any, timeout_sec: float = 8.0, interval_sec: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval_sec)
    return False


class _FakeDetector:
    def __init__(self) -> None:
        self._closed = False

    @property
    def provider(self) -> ExecutionProviderName:
        return "CPU"

    def detect(self, frame_bgr: np.ndarray) -> FrameDetections:
        assert frame_bgr.ndim == 3
        vehicle = VehicleDetection(
            label="car",
            confidence=0.92,
            bbox=NormalizedBBox(x1=0.15, y1=0.30, x2=0.60, y2=0.85),
        )
        person = NormalizedBBox(x1=0.65, y1=0.15, x2=0.82, y2=0.85)
        return FrameDetections(vehicles=(vehicle,), persons=(person,), inference_ms=12.5)

    def close(self) -> None:
        self._closed = True


def _seed_session_cookie(client: httpx.Client, launch_token: str) -> dict[str, str]:
    resp = client.get(f"/__launch?t={launch_token}", follow_redirects=False)
    assert resp.status_code == 302
    return {"Origin": str(client.base_url).rstrip("/")}


def test_process_helpers_report_alive_and_rss() -> None:
    assert is_process_alive(os.getpid()) is True
    assert is_process_alive(99999999) is False
    assert is_process_alive(-1) is False
    assert get_process_rss_mb() >= 0.0


def test_worker_e2e_video_to_backend_sqlite_snapshot_and_live_frame(tmp_path: Path) -> None:
    video_path = tmp_path / "lot_sample.avi"
    _write_sample_avi(video_path, frame_count=20, fps=2.0)

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    launch_token = "e2e-launch-token"
    shutdown_token = "e2e-shutdown-token"
    worker_token = "e2e-worker-token"

    settings = AppSettings(
        host="127.0.0.1",
        port=port,
        launch_token=launch_token,
        shutdown_token=shutdown_token,
        db_path=tmp_path / "e2e.db",
        worker_token=worker_token,
        worker_spawn_enabled=False,
    )
    backend_app = create_app(settings=settings, on_shutdown_request=lambda: None)

    config = uvicorn.Config(
        backend_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    worker: CVWorkerApp | None = None
    worker_thread: threading.Thread | None = None

    try:
        assert _wait_until(lambda: server.started, timeout_sec=5.0)

        with httpx.Client(base_url=base_url, timeout=5.0) as client:
            origin_headers = _seed_session_cookie(client, launch_token)

            settings_resp = client.patch(
                "/api/v1/system/settings",
                json={
                    "debounce_occupied_sec": 1,
                    "debounce_empty_sec": 1,
                    "grace_period_sec": 1,
                    "default_violation_threshold_sec": 5,
                },
                headers=origin_headers,
            )
            assert settings_resp.status_code == 200

            cam_resp = client.post(
                "/api/v1/cameras",
                json={
                    "lot_id": "default-lot",
                    "name": "Cam E2E",
                    "source_type": "VIDEO_FILE",
                    "source_uri": str(video_path),
                    "loop_enabled": True,
                    "enabled": True,
                },
                headers=origin_headers,
            )
            assert cam_resp.status_code == 201
            camera_id = cam_resp.json()["camera_id"]

            slot_resp = client.post(
                f"/api/v1/cameras/{camera_id}/zones",
                json={
                    "label": "A1",
                    "zone_type": "PARKING_SLOT",
                    "polygon": [[0.10, 0.70], [0.65, 0.70], [0.65, 0.95], [0.10, 0.95]],
                    "violation_threshold_sec": None,
                },
                headers=origin_headers,
            )
            assert slot_resp.status_code == 201

            np_resp = client.post(
                f"/api/v1/cameras/{camera_id}/zones",
                json={
                    "label": "NP-1",
                    "zone_type": "NO_PARKING",
                    "polygon": [[0.10, 0.70], [0.65, 0.70], [0.65, 0.95], [0.10, 0.95]],
                    "violation_threshold_sec": 5,
                },
                headers=origin_headers,
            )
            assert np_resp.status_code == 201

            reporter = WorkerReporter(
                backend_url=base_url,
                worker_token=worker_token,
                worker_id="wrk-e2e-test",
                timeout_sec=5.0,
            )
            detector = _FakeDetector()
            worker = CVWorkerApp(
                reporter=reporter,
                detector=detector,
                parent_pid=os.getpid(),
                heartbeat_interval_sec=0.3,
                poll_interval_sec=0.05,
            )
            worker_thread = threading.Thread(target=worker.run, daemon=True)
            worker_thread.start()

            def _slot_occupied() -> bool:
                res = client.get("/api/v1/lots/default-lot/summary")
                if res.status_code != 200:
                    return False
                body = res.json()
                return (
                    body["online_cameras"] == 1
                    and body["occupied_slots"] == 1
                    and body["empty_slots"] == 0
                )

            assert _wait_until(_slot_occupied, timeout_sec=6.0)

            def _violation_opened() -> bool:
                res = client.get("/api/v1/violations")
                if res.status_code != 200:
                    return False
                items = res.json()["items"]
                return len(items) == 1 and items[0]["status"] == "OPEN"

            assert _wait_until(_violation_opened, timeout_sec=8.0)

            vio = client.get("/api/v1/violations").json()["items"][0]
            assert vio["snapshot"] is not None
            assert vio["snapshot"]["anonymized"] is True
            snap_id = vio["snapshot"]["snapshot_id"]

            snap_img_resp = client.get(f"/api/v1/snapshots/{snap_id}/image")
            assert snap_img_resp.status_code == 200
            assert snap_img_resp.headers["content-type"].startswith("image/jpeg")
            assert snap_img_resp.content.startswith(b"\xff\xd8\xff")

            backend_app.state.frame_buffer.mark_snapshot_demand(camera_id, ttl_sec=5.0)

            def _live_snapshot_ready() -> bool:
                res = client.get(f"/api/v1/cameras/{camera_id}/snapshot")
                return (
                    res.status_code == 200
                    and res.headers["content-type"].startswith("image/jpeg")
                    and res.content.startswith(b"\xff\xd8\xff")
                )

            assert _wait_until(_live_snapshot_ready, timeout_sec=5.0)
            assert detector._closed is False
    finally:
        if worker is not None:
            worker.stop()
        if worker_thread is not None:
            worker_thread.join(timeout=5.0)
        server.should_exit = True
        server_thread.join(timeout=5.0)
        if hasattr(backend_app.state, "logger"):
            close_logging_handlers(backend_app.state.logger)


class _DummyReader:
    def __init__(self, **_kwargs: Any) -> None:
        self.buffer = LatestFrameBuffer()

    def start(self) -> None:
        pass

    def stop(self, timeout_sec: float = 3.0) -> None:
        pass


class _CaptureReporter:
    def __init__(self, config: dict[str, Any]) -> None:
        self._config = config
        self.batches: list[dict[str, Any]] = []

    def fetch_config(self) -> dict[str, Any]:
        return self._config

    def send_event_batch(self, **kwargs: Any) -> dict[str, Any]:
        self.batches.append(kwargs)
        return {
            "config_version": self._config["config_version"],
            "stream_needed": False,
        }

    def upload_frame(self, camera_id: str, jpeg_bytes: bytes) -> bool:
        return True

    def close(self) -> None:
        pass


def test_worker_generates_unique_violation_ids_across_restarts() -> None:
    config = {
        "config_version": 1,
        "settings": {
            "debounce_occupied_sec": 1,
            "debounce_empty_sec": 1,
            "grace_period_sec": 1,
            "default_violation_threshold_sec": 5,
            "camera_offline_timeout_sec": 10,
            "bottom_band_ratio": 0.25,
            "ttl_days": 14,
        },
        "cameras": [
            {
                "camera_id": "cam-restart",
                "lot_id": "default-lot",
                "name": "Restart Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": "sample.avi",
                "loop_enabled": False,
                "enabled": True,
                "zones": [
                    {
                        "zone_id": "zone-np-1",
                        "label": "NP-1",
                        "zone_type": "NO_PARKING",
                        "polygon": [[0.10, 0.70], [0.65, 0.70], [0.65, 0.95], [0.10, 0.95]],
                        "violation_threshold_sec": 5,
                    }
                ],
            }
        ],
    }

    opened_ids: list[str] = []
    frame = np.full((120, 160, 3), 128, dtype=np.uint8)
    for _ in range(2):
        reporter = _CaptureReporter(config)
        detector = _FakeDetector()
        worker = CVWorkerApp(
            reporter=reporter,  # type: ignore[arg-type]
            detector=detector,
            reader_factory=_DummyReader,  # type: ignore[arg-type]
        )
        worker.sync_config(now_mono=0.0, now_utc="2026-12-24T00:00:00Z")
        reader = worker._pipelines["cam-restart"].reader

        reader.buffer.put(
            CapturedFrame(
                camera_id="cam-restart",
                frame_bgr=frame,
                captured_mono=10.0,
                captured_utc="2026-12-24T00:00:10Z",
                frame_seq=1,
            )
        )
        worker.process_once(now_mono=10.0, now_utc="2026-12-24T00:00:10Z")

        reader.buffer.put(
            CapturedFrame(
                camera_id="cam-restart",
                frame_bgr=frame,
                captured_mono=15.0,
                captured_utc="2026-12-24T00:00:15Z",
                frame_seq=2,
            )
        )
        worker.process_once(now_mono=15.0, now_utc="2026-12-24T00:00:15Z")

        for batch in reporter.batches:
            for event in batch["events"]:
                if event["event_type"] == "VIOLATION_OPENED":
                    opened_ids.append(event["violation_id"])

    assert len(opened_ids) == 2
    assert opened_ids[0] != opened_ids[1]


def test_worker_retries_initial_sync_config_until_backend_ready() -> None:
    attempts = 0
    worker_holder: dict[str, CVWorkerApp] = {}

    class _FlakyReporter(_CaptureReporter):
        def fetch_config(self) -> dict[str, Any]:
            nonlocal attempts
            attempts += 1
            if attempts <= 2:
                raise httpx.ConnectError("backend starting")
            worker_holder["app"].stop()
            return self._config

    config = {
        "config_version": 1,
        "settings": {
            "debounce_occupied_sec": 1,
            "debounce_empty_sec": 1,
            "grace_period_sec": 1,
            "default_violation_threshold_sec": 5,
            "camera_offline_timeout_sec": 10,
            "bottom_band_ratio": 0.25,
            "ttl_days": 14,
        },
        "cameras": [],
    }
    reporter = _FlakyReporter(config)
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=_FakeDetector(),
        parent_pid=os.getpid(),
        poll_interval_sec=0.01,
    )
    worker_holder["app"] = worker

    exit_code = worker.run()
    assert exit_code == 0
    assert attempts == 3
