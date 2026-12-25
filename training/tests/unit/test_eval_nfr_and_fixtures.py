"""Unit tests for offline training evaluation, ONNX export, and synthetic fixtures."""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import onnxruntime as ort
import pytest

from training.eval_nfr import (
    SlotEvalRecord,
    ViolationInterval,
    compute_slot_metrics_by_slice,
    compute_violation_metrics,
    evaluate_manifest,
)
from training.export_onnx import export_pt_to_onnx, verify_onnx_model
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


def test_evaluate_manifest_empty_manifest_fails_instead_of_false_pass(tmp_path: Path) -> None:
    manifest_path = tmp_path / "empty.json"
    out_md = tmp_path / "empty.md"
    manifest_path.write_text("{}", encoding="utf-8")

    report = evaluate_manifest(manifest_path, output_md=out_md)
    assert report["empty_manifest"] is True
    assert report["overall_slots_meet_minimum"] is False
    assert report["overall_meets_minimum"] is False
    assert report["eval_config"]["conf_threshold"] == pytest.approx(0.25)
    assert report["eval_config"]["strip_height_ratio"] == pytest.approx(0.35)
    md_text = out_md.read_text(encoding="utf-8")
    assert "Overall minimum met: **FAIL**" in md_text
    assert "Eval config:" in md_text


def test_compute_violation_metrics_zero_gt_with_fp_and_temporal_iou() -> None:
    fp_only = compute_violation_metrics(
        [],
        [ViolationInterval("np-1", 10.0, 75.0), ViolationInterval("np-2", 20.0, 90.0)],
    )
    assert fp_only.gt_count == 0
    assert fp_only.pred_count == 2
    assert fp_only.tp == 0
    assert fp_only.fp == 2
    assert fp_only.meets_minimum is False

    gt = [ViolationInterval("np-1", 0.0, 100.0)]
    low_iou = compute_violation_metrics(
        gt,
        [ViolationInterval("np-1", 75.0, 125.0)],
        iou_time_min=0.5,
        start_tolerance_sec=0.0,
    )
    assert low_iou.tp == 0
    assert low_iou.fp == 1
    assert low_iou.fn == 1

    high_iou = compute_violation_metrics(
        gt,
        [ViolationInterval("np-1", 25.0, 125.0)],
        iou_time_min=0.5,
        start_tolerance_sec=0.0,
    )
    assert high_iou.tp == 1
    assert high_iou.fp == 0
    assert high_iou.fn == 0


def test_verify_onnx_model_infers_static_960_and_rejects_invalid_shapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_onnx = tmp_path / "yolo.onnx"
    fake_onnx.write_bytes(b"fake-onnx")
    seen_shapes: list[tuple[int, ...]] = []

    class _FakeSession960:
        def __init__(self, path: str, providers: list[str] | None = None) -> None:
            self.path = path
            self.providers = providers

        def get_inputs(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="images", shape=[1, 3, 960, 960])]

        def run(
            self,
            output_names: object,
            feed: dict[str, np.ndarray],
        ) -> list[np.ndarray]:
            blob = feed["images"]
            seen_shapes.append(tuple(blob.shape))
            return [np.zeros((1, 84, 16), dtype=np.float32)]

    monkeypatch.setattr(ort, "InferenceSession", _FakeSession960)
    result = verify_onnx_model(fake_onnx, input_size=None)
    assert result["compatible"] is True
    assert result["resolved_input_size"] == 960
    assert result["input_shape"] == [1, 3, 960, 960]
    assert seen_shapes == [(1, 3, 960, 960)]

    class _BadRankSession:
        def __init__(self, path: str, providers: list[str] | None = None) -> None:
            pass

        def get_inputs(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="images", shape=[3, 640, 640])]

    monkeypatch.setattr(ort, "InferenceSession", _BadRankSession)
    with pytest.raises(ValueError, match="rank-4"):
        verify_onnx_model(fake_onnx)

    class _BadChannelSession:
        def __init__(self, path: str, providers: list[str] | None = None) -> None:
            pass

        def get_inputs(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="images", shape=[1, 1, 640, 640])]

    monkeypatch.setattr(ort, "InferenceSession", _BadChannelSession)
    with pytest.raises(ValueError, match="3 input channels"):
        verify_onnx_model(fake_onnx)
