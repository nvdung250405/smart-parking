"""Slice-based NFR-01 and NFR-02 evaluation harness for Smart Parking."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

NFR01_DAY_MIN_F1 = 0.88
NFR01_DAY_TARGET_F1 = 0.92
NFR01_DAY_MIN_PRECISION_EMPTY = 0.90
NFR01_DAY_TARGET_PRECISION_EMPTY = 0.94
NFR01_NIGHT_MIN_F1 = 0.78
NFR01_NIGHT_TARGET_F1 = 0.85

NFR02_MIN_PRECISION = 0.75
NFR02_TARGET_PRECISION = 0.85
NFR02_MIN_RECALL = 0.80
NFR02_TARGET_RECALL = 0.85
NFR02_MAX_DURATION_ERROR_SEC = 10.0
NFR02_TARGET_DURATION_ERROR_SEC = 5.0

SlotLabel = Literal["EMPTY", "OCCUPIED"]
_VALID_SLOT_LABELS = ("EMPTY", "OCCUPIED")


@dataclass(frozen=True)
class SlotEvalRecord:
    """Single slot occupancy evaluation sample."""

    slice_name: str
    zone_id: str
    ground_truth: SlotLabel
    predicted: SlotLabel

    def __post_init__(self) -> None:
        if not isinstance(self.slice_name, str) or not self.slice_name.strip():
            raise ValueError("slice_name must be a non-empty string.")
        if not isinstance(self.zone_id, str) or not self.zone_id.strip():
            raise ValueError("zone_id must be a non-empty string.")
        if self.ground_truth not in _VALID_SLOT_LABELS:
            raise ValueError(f"Invalid ground_truth label: {self.ground_truth!r}.")
        if self.predicted not in _VALID_SLOT_LABELS:
            raise ValueError(f"Invalid predicted label: {self.predicted!r}.")


@dataclass(frozen=True)
class SliceMetrics:
    """Binary occupancy metrics (positive class: OCCUPIED) for one lighting slice."""

    slice_name: str
    total: int
    tp: int
    fp: int
    fn: int
    tn: int
    precision_occupied: float
    recall_occupied: float
    f1_occupied: float
    precision_empty: float
    meets_minimum: bool
    meets_target: bool


@dataclass(frozen=True)
class ViolationInterval:
    """No-parking violation time interval for a specific zone."""

    zone_id: str
    start_sec: float
    end_sec: float

    def __post_init__(self) -> None:
        if not isinstance(self.zone_id, str) or not self.zone_id.strip():
            raise ValueError("zone_id must be a non-empty string.")
        if not (math.isfinite(self.start_sec) and math.isfinite(self.end_sec)):
            raise ValueError("start_sec and end_sec must be finite numbers.")
        if self.end_sec < self.start_sec:
            raise ValueError(
                f"end_sec ({self.end_sec}) must be >= start_sec ({self.start_sec})."
            )

    @property
    def duration_sec(self) -> float:
        return max(0.0, float(self.end_sec) - float(self.start_sec))


@dataclass(frozen=True)
class ViolationMetrics:
    """Aggregate NFR-02 metrics for no-parking violation detection."""

    gt_count: int
    pred_count: int
    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    f1: float
    duration_mae_sec: float
    max_duration_error_sec: float
    meets_minimum: bool
    meets_target: bool


def _safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator > 0.0 else 0.0


def _evaluate_slice_thresholds(
    slice_name: str,
    f1_occupied: float,
    precision_empty: float,
) -> tuple[bool, bool]:
    """Compare slice metrics against NFR-01 thresholds.

    Night slices (``night_wet`` or starting with ``night``) use the night F1
    threshold only. Day slices (``day_shadow`` or starting with ``day``) and any
    other unrecognized slice names use the stricter day F1 and empty-precision
    thresholds so unknown slices never pass with weaker bars.
    """
    normalized = slice_name.strip().lower()
    if normalized == "night_wet" or normalized.startswith("night"):
        return (
            f1_occupied >= NFR01_NIGHT_MIN_F1,
            f1_occupied >= NFR01_NIGHT_TARGET_F1,
        )
    meets_min = (
        f1_occupied >= NFR01_DAY_MIN_F1
        and precision_empty >= NFR01_DAY_MIN_PRECISION_EMPTY
    )
    meets_target = (
        f1_occupied >= NFR01_DAY_TARGET_F1
        and precision_empty >= NFR01_DAY_TARGET_PRECISION_EMPTY
    )
    return (meets_min, meets_target)


def compute_slice_metrics(
    slice_name: str,
    records: Sequence[SlotEvalRecord],
) -> SliceMetrics:
    """Compute NFR-01 metrics for a single slice."""
    tp = fp = fn = tn = 0
    for rec in records:
        if rec.ground_truth == "OCCUPIED" and rec.predicted == "OCCUPIED":
            tp += 1
        elif rec.ground_truth == "EMPTY" and rec.predicted == "OCCUPIED":
            fp += 1
        elif rec.ground_truth == "OCCUPIED" and rec.predicted == "EMPTY":
            fn += 1
        else:
            tn += 1

    precision_occupied = _safe_div(tp, tp + fp)
    recall_occupied = _safe_div(tp, tp + fn)
    f1_occupied = _safe_div(
        2.0 * precision_occupied * recall_occupied,
        precision_occupied + recall_occupied,
    )
    precision_empty = _safe_div(tn, tn + fn)
    meets_min, meets_target = _evaluate_slice_thresholds(slice_name, f1_occupied, precision_empty)

    return SliceMetrics(
        slice_name=slice_name,
        total=len(records),
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision_occupied=precision_occupied,
        recall_occupied=recall_occupied,
        f1_occupied=f1_occupied,
        precision_empty=precision_empty,
        meets_minimum=meets_min,
        meets_target=meets_target,
    )


def compute_slot_metrics_by_slice(records: Sequence[SlotEvalRecord]) -> list[SliceMetrics]:
    """Group records by slice_name and compute metrics for each slice independently."""
    grouped: dict[str, list[SlotEvalRecord]] = defaultdict(list)
    for rec in records:
        grouped[rec.slice_name].append(rec)
    return [compute_slice_metrics(name, grouped[name]) for name in sorted(grouped)]


def compute_violation_metrics(
    ground_truth: Sequence[ViolationInterval],
    predicted: Sequence[ViolationInterval],
    iou_time_min: float = 0.0,
    start_tolerance_sec: float = 15.0,
) -> ViolationMetrics:
    """Match violation intervals 1-to-1 per zone and compute NFR-02 metrics."""
    gt_count = len(ground_truth)
    pred_count = len(predicted)

    if gt_count == 0 and pred_count == 0:
        return ViolationMetrics(
            gt_count=0,
            pred_count=0,
            tp=0,
            fp=0,
            fn=0,
            precision=1.0,
            recall=1.0,
            f1=1.0,
            duration_mae_sec=0.0,
            max_duration_error_sec=0.0,
            meets_minimum=True,
            meets_target=True,
        )
    if gt_count == 0:
        return ViolationMetrics(
            gt_count=0,
            pred_count=pred_count,
            tp=0,
            fp=pred_count,
            fn=0,
            precision=0.0,
            recall=0.0,
            f1=0.0,
            duration_mae_sec=0.0,
            max_duration_error_sec=0.0,
            meets_minimum=False,
            meets_target=False,
        )

    candidates: list[tuple[float, float, float, float, int, int]] = []
    for gt_idx, gt in enumerate(ground_truth):
        for pred_idx, pred in enumerate(predicted):
            if gt.zone_id != pred.zone_id:
                continue
            overlap = max(0.0, min(gt.end_sec, pred.end_sec) - max(gt.start_sec, pred.start_sec))
            union = max(gt.end_sec, pred.end_sec) - min(gt.start_sec, pred.start_sec)
            if union > 0.0:
                temporal_iou = overlap / union
            else:
                temporal_iou = 1.0 if overlap == 0.0 and gt.start_sec == pred.start_sec else 0.0
            start_diff = abs(gt.start_sec - pred.start_sec)
            if temporal_iou > iou_time_min or start_diff <= start_tolerance_sec:
                duration_diff = abs(pred.duration_sec - gt.duration_sec)
                candidates.append(
                    (-temporal_iou, -overlap, start_diff, duration_diff, gt_idx, pred_idx)
                )

    candidates.sort()
    matched_gt: set[int] = set()
    matched_pred: set[int] = set()
    duration_errors: list[float] = []

    for _, _, _, duration_diff, gt_idx, pred_idx in candidates:
        if gt_idx in matched_gt or pred_idx in matched_pred:
            continue
        matched_gt.add(gt_idx)
        matched_pred.add(pred_idx)
        duration_errors.append(duration_diff)

    tp = len(duration_errors)
    fp = pred_count - tp
    fn = gt_count - tp
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2.0 * precision * recall, precision + recall)
    duration_mae = sum(duration_errors) / tp if tp > 0 else 0.0
    max_duration_err = max(duration_errors) if tp > 0 else 0.0

    meets_min = (
        precision >= NFR02_MIN_PRECISION
        and recall >= NFR02_MIN_RECALL
        and (
            tp == 0
            or (
                duration_mae <= NFR02_MAX_DURATION_ERROR_SEC
                and max_duration_err <= NFR02_MAX_DURATION_ERROR_SEC
            )
        )
    )
    meets_target = (
        precision >= NFR02_TARGET_PRECISION
        and recall >= NFR02_TARGET_RECALL
        and (
            tp == 0
            or (
                duration_mae <= NFR02_TARGET_DURATION_ERROR_SEC
                and max_duration_err <= NFR02_TARGET_DURATION_ERROR_SEC
            )
        )
    )

    return ViolationMetrics(
        gt_count=gt_count,
        pred_count=pred_count,
        tp=tp,
        fp=fp,
        fn=fn,
        precision=precision,
        recall=recall,
        f1=f1,
        duration_mae_sec=duration_mae,
        max_duration_error_sec=max_duration_err,
        meets_minimum=meets_min,
        meets_target=meets_target,
    )


def _evaluate_slot_images(
    manifest_dir: Path,
    slot_images: Sequence[dict[str, Any]],
    model_path: Path,
    *,
    conf_threshold: float = 0.25,
    bottom_band_ratio: float = 0.25,
    strip_height_ratio: float | None = None,
    input_size: int | None = None,
) -> list[SlotEvalRecord]:
    """Run runtime ONNX detector and spatial occupancy logic on manifest images."""
    import cv2

    from apps.cv_worker.detector import OnnxYoloDetector
    from apps.cv_worker.spatial import (
        DEFAULT_STRIP_HEIGHT_RATIO,
        ZoneGeometry,
        evaluate_zones_occupancy,
    )

    if not model_path.is_file():
        raise FileNotFoundError(f"ONNX model not found: {model_path}")

    resolved_strip = (
        DEFAULT_STRIP_HEIGHT_RATIO if strip_height_ratio is None else float(strip_height_ratio)
    )
    detector = OnnxYoloDetector(
        model_path=model_path,
        input_size=input_size,
        conf_threshold=conf_threshold,
    )
    records: list[SlotEvalRecord] = []
    try:
        for entry in slot_images:
            slice_name = str(entry["slice_name"])
            raw_image_path = Path(str(entry["image_path"]))
            image_path = (
                raw_image_path if raw_image_path.is_absolute() else manifest_dir / raw_image_path
            )
            if not image_path.is_file():
                raise FileNotFoundError(f"Evaluation image not found: {image_path}")

            frame_bgr = cv2.imread(str(image_path))
            if frame_bgr is None:
                raise ValueError(f"Failed to decode evaluation image: {image_path}")

            raw_zones = entry.get("zones", [])
            zone_geoms = [
                ZoneGeometry(
                    zone_id=str(z["zone_id"]),
                    polygon=tuple((float(pt[0]), float(pt[1])) for pt in z["polygon"]),
                )
                for z in raw_zones
            ]
            gt_by_zone = {str(z["zone_id"]): str(z["ground_truth"]).upper() for z in raw_zones}

            detections = detector.detect(frame_bgr)
            observations = evaluate_zones_occupancy(
                zone_geoms,
                detections.vehicles,
                bottom_band_ratio=bottom_band_ratio,
                strip_height_ratio=resolved_strip,
            )

            for zone_id, gt_label in gt_by_zone.items():
                obs = observations[zone_id]
                pred_label: SlotLabel = "OCCUPIED" if obs.occupied else "EMPTY"
                records.append(
                    SlotEvalRecord(
                        slice_name=slice_name,
                        zone_id=zone_id,
                        ground_truth=gt_label,  # type: ignore[arg-type]
                        predicted=pred_label,
                    )
                )
    finally:
        detector.close()

    return records


def _parse_slot_records(raw_records: Sequence[dict[str, Any]]) -> list[SlotEvalRecord]:
    return [
        SlotEvalRecord(
            slice_name=str(item["slice_name"]),
            zone_id=str(item["zone_id"]),
            ground_truth=str(item["ground_truth"]).upper(),  # type: ignore[arg-type]
            predicted=str(item["predicted"]).upper(),  # type: ignore[arg-type]
        )
        for item in raw_records
    ]


def _parse_violation_intervals(raw_intervals: Sequence[dict[str, Any]]) -> list[ViolationInterval]:
    return [
        ViolationInterval(
            zone_id=str(item["zone_id"]),
            start_sec=float(item["start_sec"]),
            end_sec=float(item["end_sec"]),
        )
        for item in raw_intervals
    ]


def render_markdown_report(report: dict[str, Any]) -> str:
    """Format NFR-01 and NFR-02 evaluation results as a concise Markdown report."""
    eval_cfg = report.get("eval_config") or {}
    cfg_summary = (
        f"conf={eval_cfg.get('conf_threshold', 0.25)}, "
        f"bottom_band_ratio={eval_cfg.get('bottom_band_ratio', 0.25)}, "
        f"strip_height_ratio={eval_cfg.get('strip_height_ratio', 'default')}, "
        f"input_size={eval_cfg.get('input_size', 'auto')}"
    )
    lines: list[str] = [
        "# Smart Parking NFR Evaluation Report",
        "",
        f"- Manifest: `{report['manifest_path']}`",
        f"- Mode: `{report['mode']}`",
        f"- Model: `{report['model_path'] or 'N/A'}`",
        f"- Eval config: `{cfg_summary}`",
        f"- Overall minimum met: **{'PASS' if report['overall_meets_minimum'] else 'FAIL'}**",
        "",
        "## NFR-01 — Slot Occupancy by Slice",
        "",
        "| Slice | Total | TP | FP | FN | TN | F1 (OCC) | Precision (EMPTY) | Min | Target |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |",
    ]

    for s in report["slot_slices"]:
        lines.append(
            f"| `{s['slice_name']}` | {s['total']} | {s['tp']} | {s['fp']} | {s['fn']} | {s['tn']} "
            f"| {s['f1_occupied']:.4f} | {s['precision_empty']:.4f} "
            f"| {'PASS' if s['meets_minimum'] else 'FAIL'} "
            f"| {'PASS' if s['meets_target'] else 'FAIL'} |"
        )

    if not report["slot_slices"]:
        empty_flag = "FAIL" if report.get("empty_manifest") else "PASS"
        lines.append(
            f"| _(none)_ | 0 | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | {empty_flag} | {empty_flag} |"
        )

    v = report["violations"]
    lines.extend(
        [
            "",
            "## NFR-02 — No-Parking Violations",
            "",
            (
                "| GT | Pred | TP | FP | FN | Precision | Recall | F1 "
                "| MAE (s) | Max Err (s) | Min | Target |"
            ),
            (
                "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: "
                "| ---: | ---: | :---: | :---: |"
            ),
            (
                f"| {v['gt_count']} | {v['pred_count']} | {v['tp']} | {v['fp']} | {v['fn']} "
                f"| {v['precision']:.4f} | {v['recall']:.4f} | {v['f1']:.4f} "
                f"| {v['duration_mae_sec']:.2f} | {v['max_duration_error_sec']:.2f} "
                f"| {'PASS' if v['meets_minimum'] else 'FAIL'} "
                f"| {'PASS' if v['meets_target'] else 'FAIL'} |"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def evaluate_manifest(
    manifest_path: Path,
    model_path: Path | None = None,
    output_json: Path | None = None,
    output_md: Path | None = None,
    *,
    conf_threshold: float = 0.25,
    bottom_band_ratio: float = 0.25,
    strip_height_ratio: float | None = None,
    input_size: int | None = None,
) -> dict[str, Any]:
    """Evaluate a JSON manifest in direct or ONNX inference mode."""
    from apps.cv_worker.spatial import DEFAULT_STRIP_HEIGHT_RATIO

    manifest_file = Path(manifest_path)
    if not manifest_file.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_file}")

    payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Manifest root must be a JSON object.")

    resolved_strip = (
        DEFAULT_STRIP_HEIGHT_RATIO if strip_height_ratio is None else float(strip_height_ratio)
    )

    if model_path is not None and "slot_images" in payload:
        mode = "onnx_inference"
        slot_records = _evaluate_slot_images(
            manifest_dir=manifest_file.parent,
            slot_images=payload.get("slot_images", []),
            model_path=Path(model_path),
            conf_threshold=conf_threshold,
            bottom_band_ratio=bottom_band_ratio,
            strip_height_ratio=resolved_strip,
            input_size=input_size,
        )
    else:
        mode = "direct"
        slot_records = _parse_slot_records(payload.get("slot_records", []))

    slice_metrics = compute_slot_metrics_by_slice(slot_records)
    violations_gt = _parse_violation_intervals(payload.get("violations_gt", []))
    violations_pred = _parse_violation_intervals(payload.get("violations_pred", []))
    violation_metrics = compute_violation_metrics(violations_gt, violations_pred)

    empty_manifest = (
        len(slice_metrics) == 0
        and len(violations_gt) == 0
        and len(violations_pred) == 0
    )
    if empty_manifest:
        overall_slots_meet_min = False
        overall_meets_min = False
    else:
        overall_slots_meet_min = all(item.meets_minimum for item in slice_metrics)
        overall_meets_min = overall_slots_meet_min and violation_metrics.meets_minimum

    report: dict[str, Any] = {
        "manifest_path": str(manifest_file),
        "mode": mode,
        "model_path": str(model_path) if model_path is not None else None,
        "eval_config": {
            "conf_threshold": float(conf_threshold),
            "bottom_band_ratio": float(bottom_band_ratio),
            "strip_height_ratio": resolved_strip,
            "input_size": input_size,
        },
        "empty_manifest": empty_manifest,
        "slot_slices": [asdict(item) for item in slice_metrics],
        "overall_slots_meet_minimum": overall_slots_meet_min,
        "violations": asdict(violation_metrics),
        "overall_meets_minimum": overall_meets_min,
    }

    if output_json is not None:
        out_json = Path(output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    if output_md is not None:
        out_md = Path(output_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(render_markdown_report(report), encoding="utf-8")

    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate Smart Parking NFR-01 and NFR-02 metrics from a JSON manifest."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Path to evaluation manifest JSON.",
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=None,
        help="Optional YOLO ONNX model for inference mode.",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=Path("data/reports/eval_nfr.json"),
        help="Output JSON report path (default: data/reports/eval_nfr.json).",
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        default=Path("data/reports/eval_nfr.md"),
        help="Output Markdown report path (default: data/reports/eval_nfr.md).",
    )
    parser.add_argument(
        "--conf",
        type=float,
        default=0.25,
        help="Vehicle detection confidence threshold (default: 0.25).",
    )
    parser.add_argument(
        "--bottom-band-ratio",
        type=float,
        default=0.25,
        help="Minimum bottom-band polygon coverage ratio (default: 0.25).",
    )
    parser.add_argument(
        "--strip-height-ratio",
        type=float,
        default=None,
        help="Vehicle bottom-band height ratio (defaults to runtime DEFAULT_STRIP_HEIGHT_RATIO).",
    )
    parser.add_argument(
        "--imgsz",
        type=int,
        default=None,
        help="Optional ONNX detector square input resolution override.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    report = evaluate_manifest(
        manifest_path=args.manifest,
        model_path=args.model,
        output_json=args.out_json,
        output_md=args.out_md,
        conf_threshold=args.conf,
        bottom_band_ratio=args.bottom_band_ratio,
        strip_height_ratio=args.strip_height_ratio,
        input_size=args.imgsz,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["overall_meets_minimum"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
