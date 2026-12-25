"""Offline YOLO-to-ONNX exporter and runtime compatibility verifier."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def _is_channel_three(dim: object) -> bool:
    return isinstance(dim, int) and dim == 3


def verify_onnx_model(onnx_path: Path, input_size: int | None = None) -> dict[str, Any]:
    """Verify an ONNX model works with runtime cv_worker pre/post-processing on CPU."""
    model_file = Path(onnx_path)
    if not model_file.is_file():
        raise FileNotFoundError(f"ONNX model not found: {model_file}")
    if input_size is not None and input_size <= 0:
        raise ValueError(f"input_size must be positive, got {input_size}.")

    import numpy as np
    import onnxruntime as ort

    from apps.cv_worker.detector import (
        _infer_static_square_input_size,
        decode_yolo_output,
        letterbox_bgr,
    )

    session = ort.InferenceSession(str(model_file), providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    if not inputs:
        raise ValueError("ONNX model exposes no inputs.")

    input_meta = inputs[0]
    input_name = str(input_meta.name)
    input_shape = list(input_meta.shape)
    if len(input_shape) != 4:
        raise ValueError(f"Expected rank-4 NCHW input, got shape {input_shape}.")
    channel_dim = input_shape[1]
    if isinstance(channel_dim, int) and not _is_channel_three(channel_dim):
        raise ValueError(f"Expected 3 input channels in NCHW tensor, got shape {input_shape}.")

    resolved_input_size = (
        int(input_size)
        if input_size is not None
        else _infer_static_square_input_size(input_shape, default=640)
    )

    synthetic_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    blob, scale, pad_xy = letterbox_bgr(synthetic_frame, input_size=resolved_input_size)

    start = time.perf_counter()
    outputs = session.run(None, {input_name: blob})
    cpu_inference_ms = (time.perf_counter() - start) * 1000.0

    if not outputs:
        raise ValueError("ONNX model returned no outputs.")

    raw_output = np.asarray(outputs[0])
    vehicles, persons = decode_yolo_output(
        raw_output,
        orig_shape=(720, 1280),
        input_size=resolved_input_size,
        scale=scale,
        pad_xy=pad_xy,
    )

    return {
        "onnx_path": str(model_file),
        "input_name": input_name,
        "input_shape": input_shape,
        "resolved_input_size": resolved_input_size,
        "output_shape": list(raw_output.shape),
        "output_dtype": str(raw_output.dtype),
        "cpu_inference_ms": round(cpu_inference_ms, 3),
        "num_vehicles": len(vehicles),
        "num_persons": len(persons),
        "compatible": True,
    }


def export_pt_to_onnx(
    weights_path: Path,
    output_path: Path,
    input_size: int = 960,
    half: bool = False,
    simplify: bool = True,
) -> Path:
    """Export a PyTorch YOLO checkpoint to ONNX in an offline training environment."""
    weights_file = Path(weights_path)
    if not weights_file.is_file():
        raise FileNotFoundError(f"Weights file not found: {weights_file}")
    if input_size <= 0:
        raise ValueError(f"input_size must be positive, got {input_size}.")

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError(
            "ultralytics is not installed. Install it in a separate offline training "
            "environment (see training/README.md; ADR-0002), never in the runtime .venv."
        ) from exc

    model = YOLO(str(weights_file))
    exported = Path(
        str(
            model.export(
                format="onnx",
                imgsz=input_size,
                half=half,
                simplify=simplify,
            )
        )
    )
    if not exported.is_file():
        raise RuntimeError(f"Expected exported ONNX artifact not found: {exported}")

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if exported.resolve() != destination.resolve():
        shutil.copy2(exported, destination)
    return destination


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export YOLO .pt weights to ONNX or verify an existing ONNX model."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--verify-only",
        type=Path,
        help="Verify compatibility of an existing .onnx file.",
    )
    mode.add_argument("--weights", type=Path, help="Source PyTorch .pt weights to export.")

    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination .onnx path (required with --weights).",
    )
    parser.add_argument(
        "--imgsz",
        type=int,
        default=None,
        help=(
            "Square input resolution (auto-inferred for --verify-only; "
            "defaults to 960 for --weights)."
        ),
    )
    parser.add_argument("--half", action="store_true", help="Export FP16 weights where supported.")
    parser.add_argument(
        "--no-simplify",
        action="store_true",
        help="Disable ONNX graph simplification.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.verify_only is not None:
        result = verify_onnx_model(args.verify_only, input_size=args.imgsz)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    if args.output is None:
        raise SystemExit("--output is required when using --weights.")

    export_imgsz = 960 if args.imgsz is None else args.imgsz
    exported_path = export_pt_to_onnx(
        weights_path=args.weights,
        output_path=args.output,
        input_size=export_imgsz,
        half=args.half,
        simplify=not args.no_simplify,
    )
    print(json.dumps({"exported_onnx": str(exported_path)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
