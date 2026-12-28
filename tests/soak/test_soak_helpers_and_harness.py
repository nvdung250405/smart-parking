"""Unit tests for soak benchmark helpers and staging RTSP harness configs."""

from __future__ import annotations

import os

import pytest
import yaml

from scripts.benchmark import soak_test as soak_mod
from scripts.benchmark.soak_test import (
    compute_percentile,
    evaluate_soak_thresholds,
    get_pid_rss_mb,
    resolve_real_process_pid,
    sample_backend_rss_mb,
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


def test_sample_backend_rss_mb_falls_back_to_parent_pid_when_resolved_child_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    monkeypatch.setattr(
        soak_mod,
        "resolve_real_process_pid",
        lambda pid, exclude_pids=frozenset(): 9999,
    )

    def fake_get_rss(pid: int) -> float | None:
        calls.append(pid)
        if pid == 9999:
            return None
        if pid == 1234:
            return 48.5
        return None

    monkeypatch.setattr(soak_mod, "get_pid_rss_mb", fake_get_rss)
    assert sample_backend_rss_mb(1234, exclude_pids=frozenset({5555})) == pytest.approx(48.5)
    assert calls == [9999, 1234]


def test_sample_backend_rss_mb_does_not_double_query_when_pid_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(
        soak_mod,
        "resolve_real_process_pid",
        lambda pid, exclude_pids=frozenset(): pid,
    )

    def fake_get_rss(pid: int) -> float | None:
        calls.append(pid)
        return None

    monkeypatch.setattr(soak_mod, "get_pid_rss_mb", fake_get_rss)
    assert sample_backend_rss_mb(1234) is None
    assert calls == [1234]


def test_win32_get_pid_rss_mb_falls_back_to_query_limited_information(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes

    opened_masks: list[int] = []
    closed_handles: list[int] = []

    class FakeKernel32:
        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            opened_masks.append(access)
            if access == soak_mod._PROCESS_QUERY_LIMITED_AND_VM_READ:
                return 0
            if access == soak_mod._PROCESS_QUERY_LIMITED_INFORMATION:
                return 42
            return 0

        def CloseHandle(self, handle: int) -> int:
            closed_handles.append(handle)
            return 1

    class FakePsapi:
        def GetProcessMemoryInfo(self, handle: int, counters_ptr: object, cb: int) -> int:
            assert handle == 42
            counters = ctypes.cast(
                counters_ptr,
                ctypes.POINTER(soak_mod._ProcessMemoryCounters),
            ).contents
            counters.WorkingSetSize = 64 * 1024 * 1024
            return 1

    monkeypatch.setattr(soak_mod.sys, "platform", "win32")
    monkeypatch.setattr(soak_mod, "_get_win32_kernel32", lambda: FakeKernel32())
    monkeypatch.setattr(soak_mod, "_get_win32_psapi", lambda: FakePsapi())

    rss = get_pid_rss_mb(7777)
    assert rss == pytest.approx(64.0)
    assert opened_masks == [
        soak_mod._PROCESS_QUERY_LIMITED_AND_VM_READ,
        soak_mod._PROCESS_QUERY_LIMITED_INFORMATION,
    ]
    assert closed_handles == [42]


def test_win32_resolve_real_process_pid_ignores_non_python_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes

    entries = [
        (5001, 2000, "conhost.exe"),
        (5002, 2000, "cmd.exe"),
    ]
    state = {"idx": 0}

    class FakeKernel32:
        def CreateToolhelp32Snapshot(self, flags: int, pid: int) -> int:
            return 99

        def Process32FirstW(self, snapshot: int, entry_ptr: object) -> int:
            return self._fill(entry_ptr)

        def Process32NextW(self, snapshot: int, entry_ptr: object) -> int:
            return self._fill(entry_ptr)

        def _fill(self, entry_ptr: object) -> int:
            if state["idx"] >= len(entries):
                return 0
            child_pid, parent_pid, exe = entries[state["idx"]]
            state["idx"] += 1
            entry = ctypes.cast(entry_ptr, ctypes.POINTER(soak_mod._ProcessEntry32W)).contents
            entry.th32ProcessID = child_pid
            entry.th32ParentProcessID = parent_pid
            entry.szExeFile = exe
            return 1

        def CloseHandle(self, handle: int) -> int:
            return 1

    monkeypatch.setattr(soak_mod.sys, "platform", "win32")
    monkeypatch.setattr(soak_mod, "_get_win32_kernel32", lambda: FakeKernel32())

    assert resolve_real_process_pid(2000) == 2000


def test_run_soak_benchmark_rejects_out_of_range_camera_counts() -> None:
    with pytest.raises(ValueError, match="cameras must be between 1 and 8"):
        soak_mod.run_soak_benchmark(duration_sec=1.0, cameras=0)
    with pytest.raises(ValueError, match="cameras must be between 1 and 8"):
        soak_mod.run_soak_benchmark(duration_sec=1.0, cameras=9)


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
