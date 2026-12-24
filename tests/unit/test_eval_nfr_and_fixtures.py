"""Unit tests for Slice 6 offline evaluation, fixtures, soak helpers, and staging YAML."""

from __future__ import annotations

import builtins
import json
import os
from pathlib import Path

import cv2
import pytest
import yaml

from scripts.benchmark.soak_test import (
    compute_percentile,
    evaluate_soak_thresholds,
    get_pid_rss_mb,
    resolve_real_process_pid,
)
from tests._helpers import REPO_ROOT
from training.eval_nfr import (
    SlotEvalRecord,
    ViolationInterval,
    compute_slot_metrics_by_slice,
    compute_violation_metrics,
    evaluate_manifest,
)
from training.export_onnx import export_pt_to_onnx
from training.synthetic_fixture import generate_synthetic_parking_video


def _build_records(
    slice_name: str,
    *,
    tp: int,
    fp: int,
    fn: int,
    tn: int,
) -> list[SlotEvalRecord]:
    records: list[SlotEvalRecord] = []
    idx = 0
    for _ in range(tp):
        records.append(SlotEvalRecord(slice_name, f"z-{idx}", "OCCUPIED", "OCCUPIED"))
        idx += 1
    for _ in range(fp):
        records.append(SlotEvalRecord(slice_name, f"z-{idx}", "EMPTY", "OCCUPIED"))
        idx += 1
    for _ in range(fn):
        records.append(SlotEvalRecord(slice_name, f"z-{idx}", "OCCUPIED", "EMPTY"))
        idx += 1
    for _ in range(tn):
        records.append(SlotEvalRecord(slice_name, f"z-{idx}", "EMPTY", "EMPTY"))
        idx += 1
    return records


def test_slot_metrics_by_slice_catches_simpsons_paradox() -> None:
    day_records = _build_records("day_shadow", tp=95, fp=2, fn=2, tn=101)
    night_records = _build_records("night_wet", tp=60, fp=20, fn=20, tn=40)

    slices = {
        item.slice_name: item
        for item in compute_slot_metrics_by_slice(day_records + night_records)
    }
    assert set(slices) == {"day_shadow", "night_wet"}

    day = slices["day_shadow"]
    assert day.f1_occupied == pytest.approx(95.0 / 97.0)
    assert day.precision_empty == pytest.approx(101.0 / 103.0)
    assert day.meets_minimum is True
    assert day.meets_target is True

    night = slices["night_wet"]
    assert night.f1_occupied == pytest.approx(0.75)
    assert night.meets_minimum is False
    assert night.meets_target is False


def test_slot_metrics_day_fails_when_precision_empty_below_threshold() -> None:
    records = _build_records("day_shadow", tp=90, fp=0, fn=12, tn=88)
    result = compute_slot_metrics_by_slice(records)[0]
    assert result.f1_occupied >= 0.88
    assert result.precision_empty < 0.90
    assert result.meets_minimum is False


def test_violation_metrics_handles_tp_fp_fn_and_duration_errors() -> None:
    gt = [
        ViolationInterval("np-1", 10.0, 80.0),
        ViolationInterval("np-1", 120.0, 200.0),
        ViolationInterval("np-2", 30.0, 90.0),
        ViolationInterval("np-2", 150.0, 210.0),
        ViolationInterval("np-3", 0.0, 65.0),
    ]
    pred_ok = [
        ViolationInterval("np-1", 12.0, 84.0),
        ViolationInterval("np-1", 121.0, 198.0),
        ViolationInterval("np-2", 29.0, 92.0),
        ViolationInterval("np-2", 152.0, 215.0),
        ViolationInterval("np-4", 5.0, 70.0),
    ]
    metrics_ok = compute_violation_metrics(gt, pred_ok)
    assert metrics_ok.tp == 4
    assert metrics_ok.fp == 1
    assert metrics_ok.fn == 1
    assert metrics_ok.precision == pytest.approx(0.8)
    assert metrics_ok.recall == pytest.approx(0.8)
    assert metrics_ok.max_duration_error_sec == pytest.approx(3.0)
    assert metrics_ok.duration_mae_sec == pytest.approx((2.0 + 3.0 + 3.0 + 3.0) / 4.0)
    assert metrics_ok.meets_minimum is True
    assert metrics_ok.meets_target is False

    pred_bad_duration = [
        ViolationInterval("np-1", 10.0, 95.0),
        ViolationInterval("np-1", 120.0, 200.0),
        ViolationInterval("np-2", 30.0, 90.0),
        ViolationInterval("np-2", 150.0, 210.0),
    ]
    metrics_bad = compute_violation_metrics(gt, pred_bad_duration)
    assert metrics_bad.max_duration_error_sec == pytest.approx(15.0)
    assert metrics_bad.meets_minimum is False


def test_evaluate_manifest_direct_mode_writes_json_and_markdown(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    out_json = tmp_path / "report.json"
    out_md = tmp_path / "report.md"

    records = _build_records("day_shadow", tp=20, fp=1, fn=1, tn=20) + _build_records(
        "night_wet",
        tp=16,
        fp=4,
        fn=4,
        tn=16,
    )
    payload = {
        "slot_records": [
            {
                "slice_name": r.slice_name,
                "zone_id": r.zone_id,
                "ground_truth": r.ground_truth,
                "predicted": r.predicted,
            }
            for r in records
        ],
        "violations_gt": [{"zone_id": "np-1", "start_sec": 0.0, "end_sec": 60.0}],
        "violations_pred": [{"zone_id": "np-1", "start_sec": 1.0, "end_sec": 63.0}],
    }
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    report = evaluate_manifest(manifest_path, output_json=out_json, output_md=out_md)
    assert report["mode"] == "direct"
    assert report["overall_slots_meet_minimum"] is True
    assert report["overall_meets_minimum"] is True
    assert out_json.is_file()
    assert out_md.is_file()

    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(loaded["slot_slices"]) == 2
    md_text = out_md.read_text(encoding="utf-8")
    assert "NFR-01" in md_text
    assert "NFR-02" in md_text


def test_export_pt_to_onnx_lazy_import_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    weights_path = tmp_path / "best.pt"
    weights_path.write_bytes(b"fake")
    real_import = builtins.__import__

    def _blocked_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "ultralytics" or name.startswith("ultralytics."):
            raise ImportError("No module named 'ultralytics'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_import)
    with pytest.raises(RuntimeError, match="ADR-0002"):
        export_pt_to_onnx(weights_path, tmp_path / "yolo.onnx")


def test_generate_synthetic_parking_video_produces_readable_720p_avi(tmp_path: Path) -> None:
    out_path = tmp_path / "syn.avi"
    generated = generate_synthetic_parking_video(
        out_path,
        duration_sec=2.0,
        fps=4.0,
        width=1280,
        height=720,
        seed=7,
    )
    assert generated == out_path
    assert out_path.is_file() and out_path.stat().st_size > 0

    cap = cv2.VideoCapture(str(out_path))
    try:
        assert cap.isOpened()
        frame_count = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            assert frame.shape == (720, 1280, 3)
            frame_count += 1
        assert frame_count == 8
    finally:
        cap.release()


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
