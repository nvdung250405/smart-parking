"""Direct unit tests for process_utils, runtime_config, event_codec, and worker re-exports."""

from __future__ import annotations

import logging
import math
import os
import re
import sys
import time
from typing import Any

import numpy as np
import pytest

from apps.cv_worker import event_codec, process_utils, runtime_config, worker
from apps.cv_worker.spatial import NormalizedBBox, VehicleDetection
from apps.cv_worker.state_engine import (
    EngineStepResult,
    SlotStateTransition,
    ViolationEndedAction,
    ViolationOpenedAction,
    ViolationUpdatedAction,
    ZoneDefinition,
)


def test_process_utils_liveness_rss_and_posix_simulation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert process_utils.is_process_alive(os.getpid()) is True
    assert process_utils.is_process_alive(0) is False
    assert process_utils.is_process_alive(-42) is False
    non_int_pid: Any = "1234"
    assert process_utils.is_process_alive(non_int_pid) is False
    none_pid: Any = None
    assert process_utils.is_process_alive(none_pid) is False

    rss = process_utils.get_process_rss_mb()
    assert math.isfinite(rss)
    assert rss >= 0.0

    if sys.platform == "win32":
        assert process_utils._get_win32_kernel32() is process_utils._get_win32_kernel32()
        assert process_utils._get_win32_psapi() is process_utils._get_win32_psapi()

    # Simulate POSIX branch of is_process_alive without invoking real OS signals.
    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    with pytest.raises(RuntimeError):
        process_utils._get_win32_kernel32()
    with pytest.raises(RuntimeError):
        process_utils._get_win32_psapi()

    called_pids: list[tuple[int, int]] = []

    def _kill_ok(pid: int, sig: int) -> None:
        called_pids.append((pid, sig))

    monkeypatch.setattr(process_utils.os, "kill", _kill_ok)
    assert process_utils.is_process_alive(12345) is True
    assert called_pids == [(12345, 0)]

    def _kill_missing(_pid: int, _sig: int) -> None:
        raise ProcessLookupError()

    monkeypatch.setattr(process_utils.os, "kill", _kill_missing)
    assert process_utils.is_process_alive(12345) is False

    def _kill_denied(_pid: int, _sig: int) -> None:
        raise PermissionError()

    monkeypatch.setattr(process_utils.os, "kill", _kill_denied)
    assert process_utils.is_process_alive(12345) is True


def test_runtime_config_masking_worker_id_and_fps_policies() -> None:
    raw_text = (
        "Failed rtsp://admin:SuperPass!@10.0.0.9:554/stream "
        "X-Worker-Token: tok-abc123 "
        "Authorization=BearerSecret "
        "http://127.0.0.1:8000/sse?token=qtok99&api_key=key88"
    )
    masked = runtime_config.mask_sensitive_text(raw_text)
    for secret in ("SuperPass!", "tok-abc123", "BearerSecret", "qtok99", "key88"):
        assert secret not in masked
    assert "rtsp://admin:***@10.0.0.9:554/stream" in masked
    assert "X-Worker-Token: ***" in masked
    assert "Authorization=***" in masked
    assert "?token=***&api_key=***" in masked

    assert runtime_config.resolve_worker_id({"APP_WORKER_ID": "  wrk-custom  "}) == "wrk-custom"
    fallback_id = runtime_config.resolve_worker_id({"APP_WORKER_ID": "   "})
    assert re.fullmatch(r"wrk-[0-9a-f]{8}", fallback_id) is not None

    # resolve_worker_max_fps: case-insensitive key, unlimited tokens, invalid, defaults.
    assert runtime_config.resolve_worker_max_fps("CPU", {"app_worker_max_fps": "3.5"}) == 3.5
    for token in ("0", "none", "OFF", "unlimited", "-1"):
        assert (
            runtime_config.resolve_worker_max_fps("CPU", {"APP_WORKER_MAX_FPS": token}) is None
        )
    assert (
        runtime_config.resolve_worker_max_fps("CPU", {"APP_WORKER_MAX_FPS": "not-a-number"})
        == runtime_config.DEFAULT_CPU_MAX_FPS
    )
    assert runtime_config.resolve_worker_max_fps("CUDA", {}) is None
    assert runtime_config.resolve_worker_max_fps("OPENVINO", {}) is None

    assert runtime_config._fps_to_min_interval_sec(2.0) == pytest.approx(0.5)
    assert runtime_config._fps_to_min_interval_sec(None) == 0.0
    assert runtime_config._fps_to_min_interval_sec(0.0) == 0.0
    assert runtime_config._fps_to_min_interval_sec(-3.0) == 0.0
    assert runtime_config._fps_to_min_interval_sec(float("nan")) == 0.0

    # _resolve_effective_max_fps precedence and edge values.
    assert runtime_config._resolve_effective_max_fps(None, 1.5) == 1.5
    assert runtime_config._resolve_effective_max_fps(True, 1.5) == 1.5
    assert runtime_config._resolve_effective_max_fps(False, 1.5) == 1.5
    assert runtime_config._resolve_effective_max_fps(float("nan"), 1.5) == 1.5
    assert runtime_config._resolve_effective_max_fps("bad", 1.5) == 1.5
    assert runtime_config._resolve_effective_max_fps(0.0, 1.5) is None
    assert runtime_config._resolve_effective_max_fps(-2.0, 1.5) is None
    assert runtime_config._resolve_effective_max_fps(6.0, 1.5) == 6.0


def test_runtime_config_logging_formatter_and_handler_restoration() -> None:
    formatter = runtime_config._WorkerSecretMaskingFormatter(
        fmt="%(levelname)s %(message)s",
        worker_token="raw-secret-token-xyz",
    )
    assert formatter.converter is time.gmtime
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="token=%s uri=%s",
        args=("raw-secret-token-xyz", "rtsp://op:pw123@192.168.1.2:554/live"),
        exc_info=None,
    )
    rendered = formatter.format(record)
    assert "raw-secret-token-xyz" not in rendered
    assert "pw123" not in rendered
    assert "***" in rendered

    root_logger = logging.getLogger()
    orig_handlers = list(root_logger.handlers)
    orig_level = root_logger.level
    try:
        handler = runtime_config._configure_worker_logging(worker_token="raw-secret-token-xyz")
        assert root_logger.handlers == [handler]
        assert root_logger.level == logging.INFO
        assert isinstance(handler.formatter, runtime_config._WorkerSecretMaskingFormatter)
    finally:
        root_logger.handlers.clear()
        for existing in orig_handlers:
            root_logger.addHandler(existing)
        root_logger.setLevel(orig_level)


def test_event_codec_capping_config_builders_and_serialization() -> None:
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", event_codec.utc_now_iso())
    assert re.fullmatch(r"tst-[0-9a-f]{12}", event_codec._new_event_id("tst"))

    # Under limit returns copy unchanged.
    small = [{"event_id": "e1", "event_type": "VIOLATION_OPENED"}]
    capped_small = event_codec._cap_pending_events(small, max_events=3)
    assert capped_small == small
    assert capped_small is not small

    # Over limit drops oldest VIOLATION_UPDATED first while preserving critical events.
    mixed = [
        {"event_id": "open-1", "event_type": "VIOLATION_OPENED"},
        {"event_id": "upd-1", "event_type": "VIOLATION_UPDATED"},
        {"event_id": "upd-2", "event_type": "VIOLATION_UPDATED"},
        {"event_id": "end-1", "event_type": "VIOLATION_ENDED"},
    ]
    capped_mixed = event_codec._cap_pending_events(mixed, max_events=3)
    assert [e["event_id"] for e in capped_mixed] == ["open-1", "upd-2", "end-1"]

    # When still over limit with no VIOLATION_UPDATED left, keeps newest tail.
    critical_only = [
        {"event_id": f"c-{i}", "event_type": "SLOT_STATES_SYNC"} for i in range(5)
    ]
    capped_tail = event_codec._cap_pending_events(critical_only, max_events=2)
    assert [e["event_id"] for e in capped_tail] == ["c-3", "c-4"]

    settings = event_codec._build_engine_settings(
        {
            "debounce_occupied_sec": 5,
            "debounce_empty_sec": 3,
            "grace_period_sec": 4,
            "default_violation_threshold_sec": 60,
            "camera_offline_timeout_sec": 10,
            "bottom_band_ratio": 0.35,
        }
    )
    assert settings.debounce_occupied_sec == 5.0
    assert settings.default_violation_threshold_sec == 60
    assert settings.bottom_band_ratio == pytest.approx(0.35)

    zones = event_codec._build_zone_definitions(
        [
            {
                "zone_id": "z-slot",
                "label": "A-01",
                "zone_type": "PARKING_SLOT",
                "polygon": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]],
                "violation_threshold_sec": None,
            },
            {
                "zone_id": "z-np",
                "label": "NP-01",
                "zone_type": "NO_PARKING",
                "polygon": [[0.5, 0.5], [0.9, 0.5], [0.9, 0.9], [0.5, 0.9]],
                "violation_threshold_sec": 60,
            },
        ]
    )
    assert [z.zone_id for z in zones] == ["z-slot", "z-np"]
    zones_by_id: dict[str, ZoneDefinition] = {z.zone_id: z for z in zones}

    now_utc = "2026-12-29T12:00:00Z"
    step_result = EngineStepResult(
        slot_transitions=(
            SlotStateTransition(
                zone_id="z-slot",
                status="OCCUPIED",
                confidence=0.9,
                updated_at=now_utc,
            ),
        ),
        violations_opened=(
            ViolationOpenedAction(
                violation_id="vio-1",
                zone_id="z-np",
                started_at="2026-12-29T11:59:00Z",
                detected_at=now_utc,
                duration_sec=60,
            ),
        ),
        violations_updated=(
            ViolationUpdatedAction(
                violation_id="vio-2",
                zone_id="z-np",
                duration_sec=90,
                occurred_at=now_utc,
            ),
        ),
        violations_ended=(
            ViolationEndedAction(
                violation_id="vio-3",
                zone_id="z-np",
                ended_at=now_utc,
                termination_reason="VEHICLE_LEFT",
                duration_sec=120,
                occurred_at=now_utc,
            ),
        ),
    )

    # Without frame_bgr, VIOLATION_OPENED is skipped while other events are serialized.
    no_frame_events = event_codec._step_result_to_events(step_result, now_utc=now_utc)
    assert [e["event_type"] for e in no_frame_events] == [
        "SLOT_STATES_SYNC",
        "VIOLATION_UPDATED",
        "VIOLATION_ENDED",
    ]

    # With a real BGR frame, VIOLATION_OPENED produces an anonymized JPEG payload.
    frame_bgr = np.full((180, 320, 3), 120, dtype=np.uint8)
    vehicles = (
        VehicleDetection(
            bbox=NormalizedBBox(x1=0.55, y1=0.55, x2=0.85, y2=0.85),
            confidence=0.91,
            label="car",
        ),
    )
    persons = (NormalizedBBox(x1=0.05, y1=0.05, x2=0.15, y2=0.25),)
    with_frame_events = event_codec._step_result_to_events(
        step_result,
        now_utc=now_utc,
        frame_bgr=frame_bgr,
        vehicles=vehicles,
        persons=persons,
        zones_by_id=zones_by_id,
        bottom_band_ratio=0.35,
    )
    assert [e["event_type"] for e in with_frame_events] == [
        "SLOT_STATES_SYNC",
        "VIOLATION_OPENED",
        "VIOLATION_UPDATED",
        "VIOLATION_ENDED",
    ]
    opened_evt = with_frame_events[1]
    assert opened_evt["violation_id"] == "vio-1"
    assert opened_evt["snapshot"]["anonymized"] is True
    assert opened_evt["snapshot"]["mime_type"] == "image/jpeg"
    assert len(opened_evt["snapshot"]["image_base64"]) > 20


def test_worker_reexport_identity_contract() -> None:
    assert worker.get_process_rss_mb is process_utils.get_process_rss_mb
    assert worker.is_process_alive is process_utils.is_process_alive
    assert worker._get_win32_kernel32 is process_utils._get_win32_kernel32
    assert worker._get_win32_psapi is process_utils._get_win32_psapi

    assert worker.DEFAULT_CPU_MAX_FPS == runtime_config.DEFAULT_CPU_MAX_FPS
    assert worker.mask_sensitive_text is runtime_config.mask_sensitive_text
    assert worker.resolve_worker_id is runtime_config.resolve_worker_id
    assert worker.resolve_worker_max_fps is runtime_config.resolve_worker_max_fps
    assert (
        worker._WorkerSecretMaskingFormatter
        is runtime_config._WorkerSecretMaskingFormatter
    )
    assert worker._configure_worker_logging is runtime_config._configure_worker_logging
    assert worker._fps_to_min_interval_sec is runtime_config._fps_to_min_interval_sec
    assert worker._resolve_effective_max_fps is runtime_config._resolve_effective_max_fps

    assert worker.MAX_BATCH_EVENTS == event_codec.MAX_BATCH_EVENTS
    assert worker.MAX_PENDING_EVENTS == event_codec.MAX_PENDING_EVENTS
    assert worker.utc_now_iso is event_codec.utc_now_iso
    assert worker._cap_pending_events is event_codec._cap_pending_events
    assert worker._new_event_id is event_codec._new_event_id
    assert worker._build_engine_settings is event_codec._build_engine_settings
    assert worker._build_zone_definitions is event_codec._build_zone_definitions
    assert worker._step_result_to_events is event_codec._step_result_to_events
