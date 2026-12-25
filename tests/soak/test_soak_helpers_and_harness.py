"""Unit tests for soak benchmark helpers and staging RTSP harness configs."""

from __future__ import annotations

import os

import pytest
import yaml

from scripts.benchmark.soak_test import (
    compute_percentile,
    evaluate_soak_thresholds,
    get_pid_rss_mb,
    resolve_real_process_pid,
)
from tests._helpers import REPO_ROOT


def test_compute_percentile_and_soak_threshold_checks() -> None:
    assert compute_percentile([], 95.0) == 0.0
    assert compute_percentile([42.0], 95.0) == 42.0
    assert compute_percentile([10.0, 20.0, 30.0, 40.0], 50.0) == pytest.approx(25.0)
    assert compute_percentile([0.0, 100.0], 95.0) == pytest.approx(95.0)
    with pytest.raises(ValueError):
        compute_percentile([1.0], 101.0)

    good = evaluate_soak_thresholds(
        {
            "ram_growth_pct": 4.2,
            "crash_count": 0,
            "api_p95_ms": 120.0,
            "sse_p95_sec": 1.5,
            "avg_fps_per_camera": 2.0,
        }
    )
    assert good["passed"] is True

    bad_ram = evaluate_soak_thresholds(
        {
            "ram_growth_pct": 10.0,
            "crash_count": 0,
            "api_p95_ms": 120.0,
            "sse_p95_sec": 1.5,
            "avg_fps_per_camera": 2.0,
        }
    )
    assert bad_ram["ram_growth_ok"] is False
    assert bad_ram["passed"] is False

    bad_api_and_crash = evaluate_soak_thresholds(
        {
            "ram_growth_pct": 2.0,
            "crash_count": 1,
            "api_p95_ms": 350.0,
            "sse_p95_sec": 6.0,
            "avg_fps_per_camera": 0.5,
        }
    )
    assert bad_api_and_crash["zero_crashes_ok"] is False
    assert bad_api_and_crash["api_p95_ok"] is False
    assert bad_api_and_crash["sse_p95_ok"] is False
    assert bad_api_and_crash["avg_fps_ok"] is False
    assert bad_api_and_crash["passed"] is False

    bad_backend_ram = evaluate_soak_thresholds(
        {
            "ram_growth_pct": 2.0,
            "backend_ram_growth_pct": 10.0,
            "crash_count": 0,
            "api_p95_ms": 120.0,
            "sse_p95_sec": 1.5,
            "avg_fps_per_camera": 2.0,
        }
    )
    assert bad_backend_ram["backend_ram_growth_ok"] is False
    assert bad_backend_ram["passed"] is False

    missing_ram = evaluate_soak_thresholds(
        {
            "ram_growth_pct": None,
            "crash_count": 0,
            "api_p95_ms": 120.0,
            "sse_p95_sec": 1.5,
            "avg_fps_per_camera": 2.0,
        }
    )
    assert missing_ram["ram_growth_ok"] is False
    assert missing_ram["passed"] is False

    bad_mjpeg = evaluate_soak_thresholds(
        {
            "ram_growth_pct": 2.0,
            "crash_count": 0,
            "api_p95_ms": 120.0,
            "sse_p95_sec": 1.5,
            "avg_fps_per_camera": 2.0,
            "mjpeg_enabled": True,
            "mjpeg_frames_received": 0,
        }
    )
    assert bad_mjpeg["mjpeg_ok"] is False
    assert bad_mjpeg["passed"] is False

    good_mjpeg = evaluate_soak_thresholds(
        {
            "ram_growth_pct": 2.0,
            "crash_count": 0,
            "api_p95_ms": 120.0,
            "sse_p95_sec": 1.5,
            "avg_fps_per_camera": 2.0,
            "mjpeg_enabled": True,
            "mjpeg_frames_received": 5,
        }
    )
    assert good_mjpeg["mjpeg_ok"] is True
    assert good_mjpeg["passed"] is True


def test_get_pid_rss_mb_reports_current_process_and_rejects_invalid_pid() -> None:
    assert resolve_real_process_pid(os.getpid()) > 0
    rss_mb = get_pid_rss_mb(os.getpid())
    assert rss_mb is not None
    assert rss_mb > 0.0
    assert get_pid_rss_mb(-1) is None


def test_rtsp_harness_yaml_configs_are_valid_and_external_only() -> None:
    harness_dir = REPO_ROOT / "scripts" / "staging" / "rtsp-harness"
    compose = yaml.safe_load((harness_dir / "docker-compose.yml").read_text(encoding="utf-8"))
    mediamtx = yaml.safe_load((harness_dir / "mediamtx.yml").read_text(encoding="utf-8"))

    assert isinstance(compose, dict)
    assert set(compose["services"]) == {"mediamtx", "rtsp-publisher"}
    assert "127.0.0.1:8554:8554" in compose["services"]["mediamtx"]["ports"]

    assert isinstance(mediamtx, dict)
    assert "protocols" in mediamtx
    assert "rtspTransports" not in mediamtx
    assert set(mediamtx["paths"]) == {"cam1", "cam2"}
    assert mediamtx["authMethod"] == "internal"
