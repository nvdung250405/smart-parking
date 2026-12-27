"""Self-contained unit tests for apps/cv_worker ingestion, reporter, and worker modules."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any

import cv2
import httpx
import numpy as np
import pytest

from apps.cv_worker.detector import ExecutionProviderName, FrameDetections
from apps.cv_worker.ingestion import (
    CameraStreamReader,
    CapturedFrame,
    LatestFrameBuffer,
    ReaderSignal,
    mask_rtsp_uri,
)
from apps.cv_worker.reporter import WorkerReporter
from apps.cv_worker.spatial import NormalizedBBox, VehicleDetection
from apps.cv_worker.worker import (
    DEFAULT_CPU_MAX_FPS,
    MAX_BATCH_EVENTS,
    CVWorkerApp,
    _cap_pending_events,
    _get_win32_kernel32,
    _get_win32_psapi,
    _WorkerSecretMaskingFormatter,
    get_process_rss_mb,
    is_process_alive,
    mask_sensitive_text,
    resolve_worker_id,
    resolve_worker_max_fps,
)


def _wait_until(predicate: Any, timeout_sec: float = 3.0, interval_sec: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval_sec)
    return bool(predicate())


def _base_config(
    *,
    camera_id: str = "cam-1",
    source_uri: str = "clip_a.avi",
    zones: list[dict[str, Any]] | None = None,
    config_version: int = 1,
    worker_max_fps: float | None = None,
) -> dict[str, Any]:
    return {
        "config_version": config_version,
        "settings": {
            "debounce_occupied_sec": 1,
            "debounce_empty_sec": 1,
            "grace_period_sec": 1,
            "default_violation_threshold_sec": 5,
            "camera_offline_timeout_sec": 10,
            "bottom_band_ratio": 0.25,
            "ttl_days": 14,
            "worker_max_fps": worker_max_fps,
        },
        "cameras": [
            {
                "camera_id": camera_id,
                "lot_id": "default-lot",
                "name": "Unit Cam",
                "source_type": "VIDEO_FILE",
                "source_uri": source_uri,
                "loop_enabled": False,
                "enabled": True,
                "zones": zones or [],
            }
        ],
    }


class _DummyReader:
    def __init__(self, **_kwargs: Any) -> None:
        self.buffer = LatestFrameBuffer()
        self.stopped = False

    def start(self) -> None:
        return None

    def stop(self, timeout_sec: float = 3.0) -> None:
        self.stopped = True


class _StubDetector:
    def __init__(self, vehicles: tuple[VehicleDetection, ...] = ()) -> None:
        self._vehicles = vehicles

    @property
    def provider(self) -> ExecutionProviderName:
        return "CPU"

    def detect(self, frame_bgr: np.ndarray) -> FrameDetections:
        return FrameDetections(vehicles=self._vehicles, persons=(), inference_ms=4.0)

    def close(self) -> None:
        return None


class _MockReporter:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.batches: list[dict[str, Any]] = []
        self.next_error: Exception | None = None
        self.error_queue: list[Exception | None] = []
        self.upload_return = True
        self.stream_needed = False

    def fetch_config(self) -> dict[str, Any]:
        return self.config

    def send_event_batch(self, **kwargs: Any) -> dict[str, Any]:
        self.batches.append(kwargs)
        if self.error_queue:
            err = self.error_queue.pop(0)
            if err is not None:
                raise err
        elif self.next_error is not None:
            raise self.next_error
        return {
            "config_version": self.config["config_version"],
            "stream_needed": self.stream_needed,
        }

    def upload_frame(self, camera_id: str, jpeg_bytes: bytes) -> bool:
        return self.upload_return

    def close(self) -> None:
        return None


def _http_status_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://127.0.0.1:8000/__internal/worker/events")
    response = httpx.Response(status_code=status_code, request=request, text=f"HTTP {status_code}")
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=request, response=response)


def test_mask_rtsp_uri_and_latest_frame_buffer_atomic_eof() -> None:
    masked = mask_rtsp_uri("rtsp://admin:S3cr3t@10.0.0.5:554/ch1 rtsps://op:p#w@cam/live")
    assert "S3cr3t" not in masked
    assert "p#w" not in masked
    assert "rtsp://admin:***@10.0.0.5:554/ch1" in masked
    assert "rtsps://op:***@cam/live" in masked

    buf = LatestFrameBuffer()
    for seq in (1, 2, 3):
        buf.put(
            CapturedFrame(
                camera_id="cam-1",
                frame_bgr=np.full((4, 4, 3), seq, dtype=np.uint8),
                captured_mono=float(seq),
                captured_utc="2026-12-25T00:00:00Z",
                frame_seq=seq,
            )
        )
    assert buf.dropped_count == 2
    buf.push_signal_and_clear_frame(
        ReaderSignal(
            kind="EOF_LOOP_RESET",
            occurred_at="2026-12-25T00:00:05Z",
            message="EOF",
            loop_count=1,
        )
    )
    assert buf.pop_latest() is None
    signals = buf.drain_signals()
    assert len(signals) == 1
    assert signals[0].kind == "EOF_LOOP_RESET"


def test_camera_stream_reader_sets_ffmpeg_env_in_init_only_for_rtsp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", raising=False)
    CameraStreamReader(
        camera_id="cam-file",
        source_type="VIDEO_FILE",
        source_uri="demo.avi",
        loop_enabled=False,
    )
    assert "OPENCV_FFMPEG_CAPTURE_OPTIONS" not in os.environ

    CameraStreamReader(
        camera_id="cam-rtsp",
        source_type="RTSP",
        source_uri="rtsp://127.0.0.1:8554/cam1",
        loop_enabled=False,
    )
    assert "rtsp_transport;tcp" in os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS", "")


def test_camera_stream_reader_open_capture_sets_decode_threads_for_video_and_rtsp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []

    def _fake_video_capture(*args: Any) -> object:
        calls.append(args)
        return object()

    monkeypatch.setattr("apps.cv_worker.ingestion.cv2.VideoCapture", _fake_video_capture)
    monkeypatch.delenv("APP_WORKER_DECODE_THREADS", raising=False)

    video_reader = CameraStreamReader(
        camera_id="cam-video",
        source_type="VIDEO_FILE",
        source_uri="demo.mp4",
        loop_enabled=True,
    )
    video_reader._open_capture()

    rtsp_reader = CameraStreamReader(
        camera_id="cam-rtsp",
        source_type="RTSP",
        source_uri="rtsp://127.0.0.1:8554/stream",
        loop_enabled=False,
    )
    rtsp_reader._open_capture()

    assert len(calls) == 2
    assert calls[0][0] == "demo.mp4"
    assert calls[0][1] == cv2.CAP_FFMPEG
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        assert calls[0][2] == [cv2.CAP_PROP_N_THREADS, 2]

    assert calls[1][0] == "rtsp://127.0.0.1:8554/stream"
    assert calls[1][1] == cv2.CAP_FFMPEG
    rtsp_params = calls[1][2]
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        assert rtsp_params[:2] == [cv2.CAP_PROP_N_THREADS, 2]
    if hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC") and hasattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC"):
        assert cv2.CAP_PROP_OPEN_TIMEOUT_MSEC in rtsp_params
        assert cv2.CAP_PROP_READ_TIMEOUT_MSEC in rtsp_params

    monkeypatch.setenv("APP_WORKER_DECODE_THREADS", "4")
    calls.clear()
    video_reader._open_capture()
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        assert calls[0][2] == [cv2.CAP_PROP_N_THREADS, 4]

    for invalid_val in ("0", "-1", "abc"):
        monkeypatch.setenv("APP_WORKER_DECODE_THREADS", invalid_val)
        calls.clear()
        video_reader._open_capture()
        if hasattr(cv2, "CAP_PROP_N_THREADS"):
            assert calls[0][2] == [cv2.CAP_PROP_N_THREADS, 2]


def test_camera_stream_reader_deadline_pacing_and_grab_catchup() -> None:
    stats = {"reads": 0, "grabs": 0}
    total_frames = 20
    fps = 50.0  # 20ms per frame -> 400ms nominal clip duration

    class _SlowDecodeCapture:
        def __init__(self, _uri: str) -> None:
            self._pos = 0
            self._frame = np.zeros((16, 16, 3), dtype=np.uint8)

        def isOpened(self) -> bool:
            return True

        def get(self, prop_id: int) -> float:
            if prop_id == cv2.CAP_PROP_FPS:
                return fps
            return 0.0

        def read(self) -> tuple[bool, Any]:
            if self._pos >= total_frames:
                return (False, None)
            self._pos += 1
            stats["reads"] += 1
            time.sleep(0.055)
            return (True, self._frame)

        def grab(self) -> bool:
            if self._pos >= total_frames:
                return False
            self._pos += 1
            stats["grabs"] += 1
            return True

        def retrieve(self) -> tuple[bool, Any]:
            return (True, self._frame)

        def set(self, prop_id: int, value: float) -> bool:
            if prop_id == cv2.CAP_PROP_POS_FRAMES and value == 0:
                self._pos = 0
                return True
            return False

        def release(self) -> None:
            return None

    reader = CameraStreamReader(
        camera_id="cam-slow",
        source_type="VIDEO_FILE",
        source_uri="slow.avi",
        loop_enabled=False,
        capture_factory=_SlowDecodeCapture,
    )
    started = time.monotonic()
    reader.start()
    try:
        assert _wait_until(lambda: not reader.is_alive(), timeout_sec=3.0)
        elapsed = time.monotonic() - started
    finally:
        reader.stop()

    assert stats["grabs"] > 0
    assert stats["reads"] < total_frames
    assert stats["reads"] + stats["grabs"] == total_frames
    # Without catch-up, 20 * 55ms would take >= 1.10s; with catch-up it stays close to ~0.40s.
    assert elapsed < 0.85
    assert reader.last_error is None


def test_camera_stream_reader_handles_eof_during_grab_catchup_cleanly() -> None:
    # 3 frames at 50 FPS (20ms interval): read #1 sleeps 80ms -> tries to skip 3 frames via grab(),
    # hitting EOF on the 3rd grab() -> must emit EOF_LOOP_RESET cleanly without STREAM_READ_ERROR.
    class _ShortSlowCapture:
        def __init__(self, _uri: str) -> None:
            self._pos = 0
            self._frame = np.zeros((16, 16, 3), dtype=np.uint8)

        def isOpened(self) -> bool:
            return True

        def get(self, prop_id: int) -> float:
            return 50.0 if prop_id == cv2.CAP_PROP_FPS else 0.0

        def read(self) -> tuple[bool, Any]:
            if self._pos >= 3:
                return (False, None)
            self._pos += 1
            time.sleep(0.08)
            return (True, self._frame)

        def grab(self) -> bool:
            if self._pos >= 3:
                return False
            self._pos += 1
            return True

        def retrieve(self) -> tuple[bool, Any]:
            return (True, self._frame)

        def set(self, prop_id: int, value: float) -> bool:
            if prop_id == cv2.CAP_PROP_POS_FRAMES and value == 0:
                self._pos = 0
                return True
            return False

        def release(self) -> None:
            return None

    reader = CameraStreamReader(
        camera_id="cam-eof-grab",
        source_type="VIDEO_FILE",
        source_uri="short.avi",
        loop_enabled=True,
        capture_factory=_ShortSlowCapture,
    )
    reader.start()
    try:
        assert _wait_until(lambda: reader.loop_count >= 1, timeout_sec=3.0)
        signals = reader.buffer.drain_signals()
        assert any(sig.kind == "EOF_LOOP_RESET" for sig in signals)
        assert all(sig.kind != "STREAM_ERROR" for sig in signals)
        assert reader.last_error is None
    finally:
        reader.stop()


def test_worker_reporter_trust_env_url_encoding_and_batch_id_passthrough() -> None:
    seen_requests: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.method == "PUT":
            return httpx.Response(status_code=204)
        return httpx.Response(
            status_code=200,
            json={"accepted": True, "config_version": 1, "stream_needed": False},
        )

    reporter = WorkerReporter(
        backend_url="http://127.0.0.1:8000",
        worker_token="secret-token",
        worker_id="wrk-unit",
        transport=httpx.MockTransport(_handler),
    )
    try:
        assert reporter._client._trust_env is False

        ok = reporter.upload_frame("cam/1?x=2", b"\xff\xd8\xfftest")
        assert ok is True
        put_req = seen_requests[0]
        assert put_req.url.raw_path == b"/__internal/worker/cameras/cam%2F1%3Fx%3D2/frame"
        assert put_req.url.query == b""

        reporter.send_event_batch(
            camera_id="cam-1",
            sequence_no=7,
            sent_at="2026-12-25T00:00:00Z",
            metrics={
                "fps": 1.0,
                "inference_ms": 5.0,
                "provider": "CPU",
                "worker_rss_mb": 50.0,
                "last_frame_at": None,
            },
            events=[],
            batch_id="bat-fixed-1234",
        )
        post_body = json.loads(seen_requests[1].content.decode("utf-8"))
        assert post_body["batch_id"] == "bat-fixed-1234"
        assert post_body["sequence_no"] == 7
    finally:
        reporter.close()


def test_worker_helpers_masking_capping_ids_and_process_stats() -> None:
    masked = mask_sensitive_text(
        "rtsp://u:pw@host/live X-Worker-Token: tok123 Authorization=BearerXYZ "
        "http://127.0.0.1/x?token=abc&api_key=def"
    )
    for secret in ("pw@", "tok123", "BearerXYZ", "abc", "def"):
        assert secret not in masked

    events = [
        {"event_id": f"u-{i}", "event_type": "VIOLATION_UPDATED"} for i in range(6)
    ] + [{"event_id": "e-1", "event_type": "VIOLATION_ENDED"}]
    capped = _cap_pending_events(events, max_events=4)
    assert len(capped) == 4
    assert capped[-1]["event_id"] == "e-1"
    assert [e["event_id"] for e in capped[:3]] == ["u-3", "u-4", "u-5"]

    assert resolve_worker_id({"APP_WORKER_ID": "  wrk-custom  "}) == "wrk-custom"
    assert resolve_worker_id({"APP_WORKER_ID": "   "}).startswith("wrk-")
    assert is_process_alive(os.getpid()) is True
    assert is_process_alive(-1) is False
    assert get_process_rss_mb() >= 0.0
    if sys.platform == "win32":
        assert _get_win32_kernel32() is _get_win32_kernel32()
        assert _get_win32_psapi() is _get_win32_psapi()


def test_worker_reuses_batch_id_and_sequence_no_on_transient_retry_with_backoff() -> None:
    reporter = _MockReporter(_base_config())
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=_StubDetector(),
        reader_factory=_DummyReader,  # type: ignore[arg-type]
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    pipeline = worker._pipelines["cam-1"]
    pipeline.pending_events = [
        {
            "event_id": "evt-001",
            "event_type": "STREAM_ERROR",
            "occurred_at": "2026-12-25T00:00:01Z",
            "error_code": "STREAM_READ_ERROR",
            "message": "temporary",
        }
    ]

    reporter.next_error = _http_status_error(503)
    worker.process_once(now_mono=10.0, now_utc="2026-12-25T00:00:10Z")
    assert len(reporter.batches) == 1
    first_batch = reporter.batches[0]
    assert first_batch["batch_id"].startswith("bat-")
    assert first_batch["sequence_no"] == 1
    assert pipeline.retry_after_mono == pytest.approx(10.5)

    # During backoff window (t=10.2 < 10.5), a new event arrives; worker must NOT resend yet.
    pipeline.pending_events.append(
        {
            "event_id": "evt-002",
            "event_type": "STREAM_ERROR",
            "occurred_at": "2026-12-25T00:00:10Z",
            "error_code": "STREAM_READ_ERROR",
            "message": "subsequent",
        }
    )
    worker.process_once(now_mono=10.2, now_utc="2026-12-25T00:00:10Z")
    assert len(reporter.batches) == 1

    # After backoff window (t=10.6 >= 10.5), worker flushes original chunk [evt-001] with
    # identical batch_id & sequence_no=1, then sends [evt-002] with a new batch_id & sequence_no=2.
    reporter.next_error = None
    worker.process_once(now_mono=10.6, now_utc="2026-12-25T00:00:11Z")
    assert len(reporter.batches) == 3

    retry_batch = reporter.batches[1]
    assert [ev["event_id"] for ev in retry_batch["events"]] == ["evt-001"]
    assert retry_batch["batch_id"] == first_batch["batch_id"]
    assert retry_batch["sequence_no"] == 1

    new_batch = reporter.batches[2]
    assert [ev["event_id"] for ev in new_batch["events"]] == ["evt-002"]
    assert new_batch["batch_id"] != first_batch["batch_id"]
    assert new_batch["sequence_no"] == 2

    assert pipeline.pending_events == []
    assert pipeline.retry_batch_id is None
    assert pipeline.retry_backoff_idx == 0


def test_worker_404_clears_stale_queue_and_triggers_config_sync() -> None:
    reporter = _MockReporter(_base_config())
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=_StubDetector(),
        reader_factory=_DummyReader,  # type: ignore[arg-type]
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    pipeline = worker._pipelines["cam-1"]
    pipeline.pending_events = [
        {
            "event_id": "evt-stale",
            "event_type": "STREAM_ERROR",
            "occurred_at": "2026-12-25T00:00:01Z",
            "error_code": "STREAM_READ_ERROR",
            "message": "stale",
        }
    ]

    reporter.next_error = _http_status_error(404)
    changed = worker.process_once(now_mono=10.0, now_utc="2026-12-25T00:00:10Z")
    assert changed is True
    assert pipeline.pending_events == []
    assert pipeline.retry_batch_id is None

    # Pure heartbeat 404 also triggers config_changed=True.
    changed_hb = worker.process_once(now_mono=15.0, now_utc="2026-12-25T00:00:15Z")
    assert changed_hb is True


def test_worker_422_poison_pill_drops_only_bad_chunk_and_sends_remaining_chunk() -> None:
    reporter = _MockReporter(_base_config())
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=_StubDetector(),
        reader_factory=_DummyReader,  # type: ignore[arg-type]
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    pipeline = worker._pipelines["cam-1"]
    pipeline.pending_events = [
        {
            "event_id": f"evt-{idx:03d}",
            "event_type": "STREAM_ERROR",
            "occurred_at": "2026-12-25T00:00:01Z",
            "error_code": "STREAM_READ_ERROR",
            "message": "msg",
        }
        for idx in range(MAX_BATCH_EVENTS + 5)
    ]

    # First chunk (100 events) rejected with 422; second chunk (5 events) succeeds.
    reporter.error_queue = [_http_status_error(422), None]
    worker.process_once(now_mono=10.0, now_utc="2026-12-25T00:00:10Z")

    assert len(reporter.batches) == 2
    assert len(reporter.batches[0]["events"]) == MAX_BATCH_EVENTS
    assert len(reporter.batches[1]["events"]) == 5
    assert reporter.batches[1]["events"][0]["event_id"] == f"evt-{MAX_BATCH_EVENTS:03d}"
    assert pipeline.pending_events == []


def test_worker_source_changed_closes_open_violation_and_sets_slot_unknown() -> None:
    zones = [
        {
            "zone_id": "slot-1",
            "label": "A1",
            "zone_type": "PARKING_SLOT",
            "polygon": [[0.10, 0.70], [0.65, 0.70], [0.65, 0.95], [0.10, 0.95]],
            "violation_threshold_sec": None,
        },
        {
            "zone_id": "np-1",
            "label": "NP1",
            "zone_type": "NO_PARKING",
            "polygon": [[0.10, 0.70], [0.65, 0.70], [0.65, 0.95], [0.10, 0.95]],
            "violation_threshold_sec": 5,
        },
    ]
    car = VehicleDetection("car", 0.92, NormalizedBBox(0.15, 0.30, 0.60, 0.85))
    reporter = _MockReporter(_base_config(source_uri="clip_a.avi", zones=zones, config_version=1))
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=_StubDetector(vehicles=(car,)),
        reader_factory=_DummyReader,  # type: ignore[arg-type]
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    pipeline = worker._pipelines["cam-1"]
    frame = np.full((64, 64, 3), 120, dtype=np.uint8)

    for sec in (1, 2, 7):
        pipeline.reader.buffer.put(
            CapturedFrame(
                camera_id="cam-1",
                frame_bgr=frame,
                captured_mono=float(sec),
                captured_utc=f"2026-12-25T00:00:0{sec}Z",
                frame_seq=sec,
            )
        )
        worker.process_once(now_mono=float(sec), now_utc=f"2026-12-25T00:00:0{sec}Z")

    assert pipeline.engine.get_slot_statuses() == {"slot-1": "OCCUPIED"}
    open_ids = pipeline.engine.get_active_violation_ids()
    assert "np-1" in open_ids
    open_vio_id = open_ids["np-1"]

    pipeline.pending_events.append({"event_id": "stale-err", "event_type": "STREAM_ERROR"})
    pipeline.retry_batch_id = "bat-old"
    pipeline.retry_after_mono = 999.0

    reporter.config = _base_config(source_uri="clip_b.avi", zones=zones, config_version=2)
    worker.sync_config(now_mono=10.0, now_utc="2026-12-25T00:00:10Z")

    assert pipeline.retry_batch_id is None
    assert pipeline.retry_after_mono == 0.0
    assert all(ev.get("event_id") != "stale-err" for ev in pipeline.pending_events)

    by_type = {ev["event_type"]: ev for ev in pipeline.pending_events}
    assert set(by_type) == {"SLOT_STATES_SYNC", "VIOLATION_ENDED", "CONNECTIVITY_CHANGE"}
    assert by_type["SLOT_STATES_SYNC"]["slots"][0]["status"] == "UNKNOWN"
    assert by_type["VIOLATION_ENDED"]["violation_id"] == open_vio_id
    assert by_type["VIOLATION_ENDED"]["termination_reason"] == "CAMERA_OFFLINE"
    assert by_type["CONNECTIVITY_CHANGE"]["previous_connectivity"] == "ONLINE"
    assert by_type["CONNECTIVITY_CHANGE"]["new_connectivity"] == "OFFLINE"


def test_worker_skips_offline_timeout_when_already_offline_and_warns_on_upload_false(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    reporter = _MockReporter(_base_config())
    reporter.stream_needed = True
    reporter.upload_return = False
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=_StubDetector(),
        reader_factory=_DummyReader,  # type: ignore[arg-type]
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    pipeline = worker._pipelines["cam-1"]

    offline_calls = 0

    def _spy_offline(now_mono: float, now_utc: str) -> Any:
        nonlocal offline_calls
        offline_calls += 1
        return None

    monkeypatch.setattr(pipeline.engine, "check_offline_timeout", _spy_offline)
    # Connectivity starts OFFLINE -> check_offline_timeout must not be invoked.
    worker.process_once(now_mono=5.0, now_utc="2026-12-25T00:00:05Z")
    assert offline_calls == 0

    # Deliver frames with stream_needed=True and upload_frame returning False -> logs warning once.
    pipeline.stream_needed = True
    frame = np.full((64, 64, 3), 100, dtype=np.uint8)
    with caplog.at_level(logging.WARNING, logger="smart_parking.cv_worker"):
        for t in (6.0, 7.0):
            pipeline.reader.buffer.put(
                CapturedFrame(
                    camera_id="cam-1",
                    frame_bgr=frame,
                    captured_mono=t,
                    captured_utc=f"2026-12-25T00:00:0{int(t)}Z",
                    frame_seq=int(t),
                )
            )
            worker.process_once(now_mono=t, now_utc=f"2026-12-25T00:00:0{int(t)}Z")

    warn_msgs = [rec.message for rec in caplog.records if "non-2xx" in rec.message]
    assert len(warn_msgs) == 1


def test_worker_secret_masking_formatter_masks_rtsp_and_worker_token() -> None:
    formatter = _WorkerSecretMaskingFormatter(
        fmt="%(asctime)sZ %(levelname)s %(name)s %(message)s",
        worker_token="super-secret-worker-tok-999",
    )
    record = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=(
            "Failed request to rtsp://operator:myPass123@10.0.0.9:554/stream "
            "with raw token super-secret-worker-tok-999"
        ),
        args=(),
        exc_info=None,
    )
    formatted = formatter.format(record)
    assert "myPass123" not in formatted
    assert "super-secret-worker-tok-999" not in formatted
    assert "rtsp://operator:***@10.0.0.9:554/stream" in formatted
    assert "***" in formatted
    assert formatter.converter is time.gmtime


def test_resolve_worker_max_fps_defaults_and_overrides() -> None:
    assert resolve_worker_max_fps("CPU", {}) == pytest.approx(DEFAULT_CPU_MAX_FPS)
    assert resolve_worker_max_fps("CUDA", {}) is None
    assert resolve_worker_max_fps("OPENVINO", {}) is None

    assert resolve_worker_max_fps("CPU", {"APP_WORKER_MAX_FPS": "2.5"}) == pytest.approx(2.5)
    assert resolve_worker_max_fps("CUDA", {"APP_WORKER_MAX_FPS": "3.0"}) == pytest.approx(3.0)

    for unlimited_val in ("0", "0.0", "-2", "none", "OFF", "unlimited", " Unlimited "):
        assert resolve_worker_max_fps("CPU", {"APP_WORKER_MAX_FPS": unlimited_val}) is None

    for invalid_val in ("abc", "nan", "inf", "-inf", ""):
        assert resolve_worker_max_fps("CPU", {"APP_WORKER_MAX_FPS": invalid_val}) == pytest.approx(
            DEFAULT_CPU_MAX_FPS
        )
        assert resolve_worker_max_fps("CUDA", {"APP_WORKER_MAX_FPS": invalid_val}) is None
        assert resolve_worker_max_fps("OPENVINO", {"APP_WORKER_MAX_FPS": invalid_val}) is None


def test_worker_max_fps_pacing_throttles_inference_without_delaying_eof_signals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _CountingDetector(_StubDetector):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def detect(self, frame_bgr: np.ndarray) -> FrameDetections:
            self.calls += 1
            return super().detect(frame_bgr)

    detector = _CountingDetector()
    reporter = _MockReporter(_base_config())
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=detector,
        reader_factory=_DummyReader,  # type: ignore[arg-type]
        max_fps=1.5,
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    pipeline = worker._pipelines["cam-1"]

    offline_checks = 0
    real_check_offline = pipeline.engine.check_offline_timeout

    def _spy_offline(now_mono: float, now_utc: str) -> Any:
        nonlocal offline_checks
        offline_checks += 1
        return real_check_offline(now_mono, now_utc)

    monkeypatch.setattr(pipeline.engine, "check_offline_timeout", _spy_offline)
    frame = np.full((32, 32, 3), 100, dtype=np.uint8)

    # Frame 1 at t=1.0 -> processed immediately.
    pipeline.reader.buffer.put(
        CapturedFrame(
            camera_id="cam-1",
            frame_bgr=frame,
            captured_mono=1.0,
            captured_utc="2026-12-25T00:00:01Z",
            frame_seq=1,
        )
    )
    worker.process_once(now_mono=1.0, now_utc="2026-12-25T00:00:01Z")
    assert detector.calls == 1
    assert pipeline.connectivity == "ONLINE"
    assert offline_checks == 0

    # Frame 2 pushed, tick at t=1.3 (< 1.0 + 1/1.5) -> throttled, frame stays buffered,
    # and check_offline_timeout is not invoked.
    pipeline.reader.buffer.put(
        CapturedFrame(
            camera_id="cam-1",
            frame_bgr=frame,
            captured_mono=1.3,
            captured_utc="2026-12-25T00:00:01Z",
            frame_seq=2,
        )
    )
    worker.process_once(now_mono=1.3, now_utc="2026-12-25T00:00:01Z")
    assert detector.calls == 1
    assert offline_checks == 0

    # Tick at t=1.7 (>= 1.0 + 0.667) -> pacing window elapsed, Frame 2 is popped and processed.
    worker.process_once(now_mono=1.7, now_utc="2026-12-25T00:00:02Z")
    assert detector.calls == 2
    assert offline_checks == 0

    # While throttled at t=1.9 (< 1.7 + 0.667), EOF_LOOP_RESET signal is still drained immediately.
    pipeline.reader.buffer.push_signal_and_clear_frame(
        ReaderSignal(
            kind="EOF_LOOP_RESET",
            occurred_at="2026-12-25T00:00:02Z",
            message="Reached EOF",
            loop_count=1,
        )
    )
    worker.process_once(now_mono=1.9, now_utc="2026-12-25T00:00:02Z")
    assert detector.calls == 2
    assert offline_checks == 0
    sent_types = [ev["event_type"] for batch in reporter.batches for ev in batch["events"]]
    assert "EOF_LOOP_RESET" in sent_types


def test_worker_hot_reloads_worker_max_fps_without_recreating_reader_or_detector() -> None:
    class _CountingDetector(_StubDetector):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def detect(self, frame_bgr: np.ndarray) -> FrameDetections:
            self.calls += 1
            return super().detect(frame_bgr)

    created_readers: list[_DummyReader] = []

    def _tracking_reader_factory(**kwargs: Any) -> _DummyReader:
        reader = _DummyReader(**kwargs)
        created_readers.append(reader)
        return reader

    detector = _CountingDetector()
    reporter = _MockReporter(_base_config(config_version=1, worker_max_fps=None))
    worker = CVWorkerApp(
        reporter=reporter,  # type: ignore[arg-type]
        detector=detector,
        reader_factory=_tracking_reader_factory,  # type: ignore[arg-type]
        max_fps=1.5,
    )
    worker.sync_config(now_mono=0.0, now_utc="2026-12-25T00:00:00Z")
    assert len(created_readers) == 1
    initial_reader = worker._pipelines["cam-1"].reader
    assert worker._min_infer_interval_sec == pytest.approx(1.0 / 1.5)

    # 1) Hot-reload to 1.0 FPS (interval = 1.0s) without recreating reader or detector
    reporter.config = _base_config(config_version=2, worker_max_fps=1.0)
    worker.sync_config(now_mono=0.5, now_utc="2026-12-25T00:00:00Z")
    assert len(created_readers) == 1
    assert worker._pipelines["cam-1"].reader is initial_reader
    assert worker._detector is detector
    assert worker._min_infer_interval_sec == pytest.approx(1.0)

    frame = np.full((32, 32, 3), 100, dtype=np.uint8)
    pipeline = worker._pipelines["cam-1"]
    pipeline.reader.buffer.put(
        CapturedFrame("cam-1", frame, 1.0, "2026-12-25T00:00:01Z", 1)
    )
    worker.process_once(now_mono=1.0, now_utc="2026-12-25T00:00:01Z")
    assert detector.calls == 1

    # At t=1.7 (< 1.0 + 1.0s), throttled under 1.0 FPS cap (would have run under 1.5 FPS).
    pipeline.reader.buffer.put(
        CapturedFrame("cam-1", frame, 1.7, "2026-12-25T00:00:01Z", 2)
    )
    worker.process_once(now_mono=1.7, now_utc="2026-12-25T00:00:01Z")
    assert detector.calls == 1

    worker.process_once(now_mono=2.05, now_utc="2026-12-25T00:00:02Z")
    assert detector.calls == 2

    # 2) Hot-reload to 0.0 (unlimited) -> immediate inference with zero interval
    reporter.config = _base_config(config_version=3, worker_max_fps=0.0)
    worker.sync_config(now_mono=2.06, now_utc="2026-12-25T00:00:02Z")
    assert len(created_readers) == 1
    assert worker._min_infer_interval_sec == 0.0

    pipeline.reader.buffer.put(
        CapturedFrame("cam-1", frame, 2.10, "2026-12-25T00:00:02Z", 3)
    )
    worker.process_once(now_mono=2.10, now_utc="2026-12-25T00:00:02Z")
    assert detector.calls == 3

    # 3) Hot-reload back to None (Auto) -> reverts to base_max_fps (1.5 FPS)
    reporter.config = _base_config(config_version=4, worker_max_fps=None)
    worker.sync_config(now_mono=2.15, now_utc="2026-12-25T00:00:02Z")
    assert len(created_readers) == 1
    assert worker._min_infer_interval_sec == pytest.approx(1.0 / 1.5)

    pipeline.reader.buffer.put(
        CapturedFrame("cam-1", frame, 2.30, "2026-12-25T00:00:02Z", 4)
    )
    worker.process_once(now_mono=2.30, now_utc="2026-12-25T00:00:02Z")
    assert detector.calls == 3

    worker.process_once(now_mono=2.80, now_utc="2026-12-25T00:00:03Z")
    assert detector.calls == 4
