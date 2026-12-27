"""ONNX Runtime object detector and YOLO output decoding for cv_worker."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import cv2
import numpy as np
import onnxruntime as ort

from .spatial import NormalizedBBox, VehicleDetection

logger = logging.getLogger(__name__)

ExecutionProviderName = Literal["CUDA", "OPENVINO", "CPU"]

_PROVIDER_PRIORITY: tuple[tuple[str, ExecutionProviderName], ...] = (
    ("CUDAExecutionProvider", "CUDA"),
    ("OpenVINOExecutionProvider", "OPENVINO"),
    ("CPUExecutionProvider", "CPU"),
)
_PROVIDER_NAME_MAP: dict[str, ExecutionProviderName] = dict(_PROVIDER_PRIORITY)
_VEHICLE_CLASS_LABELS: dict[int, str] = {
    2: "car",
    5: "bus",
    7: "truck",
}
_PERSON_CLASS_ID = 0
_COCO_OUTPUT_DIM = 84
_LETTERBOX_PAD_VALUE = (114, 114, 114)
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class FrameDetections:
    """Detection results for a single video frame."""

    vehicles: tuple[VehicleDetection, ...]
    persons: tuple[NormalizedBBox, ...]
    inference_ms: float


class ObjectDetector(Protocol):
    """Protocol implemented by object detectors in cv_worker."""

    @property
    def provider(self) -> ExecutionProviderName: ...

    def detect(self, frame_bgr: np.ndarray) -> FrameDetections: ...

    def close(self) -> None: ...


def select_execution_providers(
    available_providers: Sequence[str] | None = None,
) -> tuple[list[str], ExecutionProviderName]:
    """Select ONNX Runtime execution providers in priority order with CPU fallback."""
    providers = (
        ort.get_available_providers() if available_providers is None else list(available_providers)
    )
    available_set = set(providers)
    selected = [provider for provider, _ in _PROVIDER_PRIORITY if provider in available_set]
    if not selected:
        return (["CPUExecutionProvider"], "CPU")
    if "CPUExecutionProvider" not in selected:
        selected.append("CPUExecutionProvider")
    primary = _PROVIDER_NAME_MAP.get(selected[0], "CPU")
    return (selected, primary)


def letterbox_bgr(
    frame_bgr: np.ndarray,
    input_size: int = 640,
) -> tuple[np.ndarray, float, tuple[float, float]]:
    """Resize image frame preserving aspect ratio, pad to square, and convert to NCHW float32."""
    if frame_bgr.ndim == 2:
        orig_h, orig_w = frame_bgr.shape
        if orig_h <= 0 or orig_w <= 0:
            raise ValueError("Frame dimensions must be strictly positive.")
        frame_bgr = cv2.cvtColor(frame_bgr, cv2.COLOR_GRAY2BGR)
    elif frame_bgr.ndim == 3 and frame_bgr.shape[2] == 4:
        orig_h, orig_w = frame_bgr.shape[:2]
        if orig_h <= 0 or orig_w <= 0:
            raise ValueError("Frame dimensions must be strictly positive.")
        frame_bgr = cv2.cvtColor(frame_bgr, cv2.COLOR_BGRA2BGR)
    elif frame_bgr.ndim == 3 and frame_bgr.shape[2] == 3:
        orig_h, orig_w = frame_bgr.shape[:2]
        if orig_h <= 0 or orig_w <= 0:
            raise ValueError("Frame dimensions must be strictly positive.")
    else:
        raise ValueError(f"Expected HxW, HxWx3, or HxWx4 image frame, got shape {frame_bgr.shape}.")
    if input_size <= 0:
        raise ValueError(f"input_size must be positive, got {input_size}.")

    scale = min(input_size / orig_w, input_size / orig_h)
    new_w = max(1, int(round(orig_w * scale)))
    new_h = max(1, int(round(orig_h * scale)))

    if new_w != orig_w or new_h != orig_h:
        interpolation = cv2.INTER_AREA if (new_w < orig_w or new_h < orig_h) else cv2.INTER_LINEAR
        resized = cv2.resize(frame_bgr, (new_w, new_h), interpolation=interpolation)
    else:
        resized = frame_bgr

    pad_w = input_size - new_w
    pad_h = input_size - new_h
    left = pad_w // 2
    right = pad_w - left
    top = pad_h // 2
    bottom = pad_h - top

    padded = cv2.copyMakeBorder(
        resized,
        top,
        bottom,
        left,
        right,
        cv2.BORDER_CONSTANT,
        value=_LETTERBOX_PAD_VALUE,
    )
    blob = cv2.dnn.blobFromImage(
        padded,
        scalefactor=1.0 / 255.0,
        swapRB=True,
        crop=False,
    )
    return (blob, float(scale), (float(left), float(top)))


def nms_xyxy(
    boxes: np.ndarray,
    scores: np.ndarray,
    iou_threshold: float = 0.45,
) -> list[int]:
    """Run pure NumPy non-maximum suppression and return kept indices sorted by score."""
    boxes_arr = np.asarray(boxes, dtype=np.float32)
    scores_arr = np.asarray(scores, dtype=np.float32)
    if boxes_arr.size == 0 or scores_arr.size == 0:
        return []
    if boxes_arr.ndim != 2 or boxes_arr.shape[1] != 4:
        raise ValueError(f"boxes must have shape (N, 4), got {boxes_arr.shape}.")
    if scores_arr.ndim != 1 or scores_arr.shape[0] != boxes_arr.shape[0]:
        raise ValueError("scores must be 1D with the same length as boxes.")

    x1 = boxes_arr[:, 0]
    y1 = boxes_arr[:, 1]
    x2 = boxes_arr[:, 2]
    y2 = boxes_arr[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores_arr.argsort()[::-1]

    keep: list[int] = []
    while order.size > 0:
        idx = int(order[0])
        keep.append(idx)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[idx], x1[rest])
        yy1 = np.maximum(y1[idx], y1[rest])
        xx2 = np.minimum(x2[idx], x2[rest])
        yy2 = np.minimum(y2[idx], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[idx] + areas[rest] - inter
        iou = np.where(union > 0.0, inter / union, 0.0)
        order = rest[iou <= iou_threshold]
    return keep


def _normalize_yolo_predictions(raw_output: np.ndarray) -> np.ndarray:
    arr = np.asarray(raw_output, dtype=np.float32)
    if arr.ndim == 3:
        if arr.shape[0] != 1:
            raise ValueError(f"Expected batch size 1, got shape {arr.shape}.")
        arr = arr[0]
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D or 3D YOLO output, got shape {arr.shape}.")
    if arr.size == 0:
        return arr

    dim1, dim2 = arr.shape
    if dim1 == _COCO_OUTPUT_DIM and dim2 != _COCO_OUTPUT_DIM:
        arr = arr.T
    elif dim2 == _COCO_OUTPUT_DIM and dim1 != _COCO_OUTPUT_DIM:
        pass
    elif dim1 < dim2 and dim1 >= 5:
        arr = arr.T

    if arr.shape[1] < 5:
        raise ValueError(f"Expected at least 5 channels (xywh + class), got shape {arr.shape}.")
    return arr


def decode_yolo_output(
    raw_output: np.ndarray,
    orig_shape: tuple[int, int],
    input_size: int,
    scale: float,
    pad_xy: tuple[float, float],
    conf_threshold: float = 0.25,
    iou_threshold: float = 0.45,
) -> tuple[tuple[VehicleDetection, ...], tuple[NormalizedBBox, ...]]:
    """Decode YOLOv8/v11 ONNX output into normalized vehicle and person detections."""
    orig_h, orig_w = orig_shape
    if orig_h <= 0 or orig_w <= 0:
        raise ValueError(f"orig_shape dimensions must be positive, got {orig_shape}.")
    if input_size <= 0:
        raise ValueError(f"input_size must be positive, got {input_size}.")
    if scale <= 0.0:
        raise ValueError(f"scale must be positive, got {scale}.")

    preds = _normalize_yolo_predictions(raw_output)
    if preds.size == 0:
        return ((), ())

    class_scores = preds[:, 4:]
    num_classes = class_scores.shape[1]
    class_ids = np.argmax(class_scores, axis=1)
    confidences = class_scores[np.arange(preds.shape[0]), class_ids]

    valid_mask = np.isfinite(confidences) & (confidences >= conf_threshold)
    if not np.any(valid_mask):
        return ((), ())

    preds = preds[valid_mask]
    class_ids = class_ids[valid_mask]
    confidences = confidences[valid_mask]

    cx = preds[:, 0]
    cy = preds[:, 1]
    w = preds[:, 2]
    h = preds[:, 3]
    pad_x, pad_y = pad_xy

    max_coord = float(input_size)
    x1 = np.clip(cx - w * 0.5, 0.0, max_coord)
    y1 = np.clip(cy - h * 0.5, 0.0, max_coord)
    x2 = np.clip(cx + w * 0.5, 0.0, max_coord)
    y2 = np.clip(cy + h * 0.5, 0.0, max_coord)

    norm_x1 = np.clip((x1 - pad_x) / scale / orig_w, 0.0, 1.0)
    norm_y1 = np.clip((y1 - pad_y) / scale / orig_h, 0.0, 1.0)
    norm_x2 = np.clip((x2 - pad_x) / scale / orig_w, 0.0, 1.0)
    norm_y2 = np.clip((y2 - pad_y) / scale / orig_h, 0.0, 1.0)

    finite_boxes = (
        np.isfinite(norm_x1)
        & np.isfinite(norm_y1)
        & np.isfinite(norm_x2)
        & np.isfinite(norm_y2)
        & (norm_x2 > norm_x1)
        & (norm_y2 > norm_y1)
    )
    if not np.any(finite_boxes):
        return ((), ())

    norm_boxes = np.stack((norm_x1, norm_y1, norm_x2, norm_y2), axis=1)[finite_boxes]
    class_ids = class_ids[finite_boxes]
    confidences = confidences[finite_boxes]

    vehicles: list[VehicleDetection] = []
    valid_vehicle_ids = [cid for cid in _VEHICLE_CLASS_LABELS if cid < num_classes]
    if valid_vehicle_ids:
        veh_mask = np.isin(class_ids, valid_vehicle_ids)
        if np.any(veh_mask):
            veh_boxes = norm_boxes[veh_mask]
            veh_scores = confidences[veh_mask]
            veh_class_ids = class_ids[veh_mask]
            for kept in nms_xyxy(veh_boxes, veh_scores, iou_threshold=iou_threshold):
                bx1, by1, bx2, by2 = (float(v) for v in veh_boxes[kept])
                conf = float(np.clip(veh_scores[kept], 0.0, 1.0))
                label = _VEHICLE_CLASS_LABELS[int(veh_class_ids[kept])]
                vehicles.append(
                    VehicleDetection(
                        label=label,
                        confidence=conf,
                        bbox=NormalizedBBox(x1=bx1, y1=by1, x2=bx2, y2=by2),
                    )
                )

    persons: list[NormalizedBBox] = []
    if _PERSON_CLASS_ID < num_classes:
        person_mask = class_ids == _PERSON_CLASS_ID
        if np.any(person_mask):
            person_boxes = norm_boxes[person_mask]
            person_scores = confidences[person_mask]
            for kept in nms_xyxy(person_boxes, person_scores, iou_threshold=iou_threshold):
                bx1, by1, bx2, by2 = (float(v) for v in person_boxes[kept])
                persons.append(NormalizedBBox(x1=bx1, y1=by1, x2=bx2, y2=by2))

    return (tuple(vehicles), tuple(persons))


def _infer_static_square_input_size(
    shape: Sequence[object] | None,
    default: int = 640,
) -> int:
    if shape is None or len(shape) != 4:
        return default
    height, width = shape[2], shape[3]
    if (
        isinstance(height, int)
        and not isinstance(height, bool)
        and isinstance(width, int)
        and not isinstance(width, bool)
        and height > 0
        and height == width
    ):
        return height
    return default


def _build_session_options() -> ort.SessionOptions:
    """Build memory-efficient ONNX Runtime SessionOptions with optional env overrides."""
    sess_options = ort.SessionOptions()
    sess_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_options.inter_op_num_threads = 1
    raw_arena = os.environ.get("APP_WORKER_CPU_MEM_ARENA", "").strip().lower()
    enable_cpu_mem_arena = raw_arena in _TRUTHY_ENV_VALUES
    sess_options.enable_cpu_mem_arena = enable_cpu_mem_arena
    sess_options.enable_mem_reuse = True
    sess_options.enable_mem_pattern = True
    raw_spin = os.environ.get("APP_WORKER_ORT_SPINNING", "").strip().lower()
    allow_spinning = raw_spin in _TRUTHY_ENV_VALUES
    spin_val = "1" if allow_spinning else "0"
    sess_options.add_session_config_entry("session.intra_op.allow_spinning", spin_val)
    sess_options.add_session_config_entry("session.inter_op.allow_spinning", spin_val)
    raw_intra = os.environ.get("APP_WORKER_INTRA_THREADS", "").strip()
    if raw_intra:
        try:
            intra_threads = int(raw_intra)
            if intra_threads > 0:
                sess_options.intra_op_num_threads = intra_threads
        except ValueError:
            pass
    return sess_options


class OnnxYoloDetector:
    """Thread-safe YOLOv8/v11 detector backed by a single ONNX Runtime session."""

    def __init__(
        self,
        model_path: Path,
        input_size: int | None = None,
        conf_threshold: float = 0.25,
        iou_threshold: float = 0.45,
    ) -> None:
        if input_size is not None and input_size <= 0:
            raise ValueError(f"input_size must be positive, got {input_size}.")
        if not (0.0 <= conf_threshold <= 1.0):
            raise ValueError(f"conf_threshold must be in [0.0, 1.0], got {conf_threshold}.")
        if not (0.0 <= iou_threshold <= 1.0):
            raise ValueError(f"iou_threshold must be in [0.0, 1.0], got {iou_threshold}.")

        self._model_path = Path(model_path)
        self._conf_threshold = float(conf_threshold)
        self._iou_threshold = float(iou_threshold)
        self._lock = threading.Lock()

        sess_options = _build_session_options()
        providers, selected_provider = select_execution_providers()
        session: ort.InferenceSession | None = None
        if selected_provider != "CPU":
            try:
                session = ort.InferenceSession(
                    str(self._model_path),
                    sess_options=sess_options,
                    providers=providers,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to initialize ONNX Runtime with provider %s (%s); falling back to CPU.",
                    selected_provider,
                    exc,
                )
                session = ort.InferenceSession(
                    str(self._model_path),
                    sess_options=sess_options,
                    providers=["CPUExecutionProvider"],
                )
                selected_provider = "CPU"
        else:
            session = ort.InferenceSession(
                str(self._model_path),
                sess_options=sess_options,
                providers=["CPUExecutionProvider"],
            )

        active_providers = session.get_providers()
        if active_providers:
            selected_provider = _PROVIDER_NAME_MAP.get(active_providers[0], "CPU")

        input_meta = session.get_inputs()[0]
        self._session: ort.InferenceSession | None = session
        self._input_name: str = input_meta.name
        self._input_is_fp16: bool = getattr(input_meta, "type", "") == "tensor(float16)"
        self._input_size: int = (
            int(input_size)
            if input_size is not None
            else _infer_static_square_input_size(input_meta.shape)
        )
        self._provider: ExecutionProviderName = selected_provider

    @property
    def provider(self) -> ExecutionProviderName:
        return self._provider

    def detect(self, frame_bgr: np.ndarray) -> FrameDetections:
        blob, scale, pad_xy = letterbox_bgr(frame_bgr, input_size=self._input_size)
        if self._input_is_fp16:
            blob = blob.astype(np.float16)
        with self._lock:
            if self._session is None:
                raise RuntimeError("OnnxYoloDetector session has been closed.")
            start = time.perf_counter()
            outputs = self._session.run(None, {self._input_name: blob})
            inference_ms = (time.perf_counter() - start) * 1000.0

        vehicles, persons = decode_yolo_output(
            outputs[0],
            orig_shape=(frame_bgr.shape[0], frame_bgr.shape[1]),
            input_size=self._input_size,
            scale=scale,
            pad_xy=pad_xy,
            conf_threshold=self._conf_threshold,
            iou_threshold=self._iou_threshold,
        )
        return FrameDetections(
            vehicles=vehicles,
            persons=persons,
            inference_ms=inference_ms,
        )

    def close(self) -> None:
        with self._lock:
            self._session = None


class NullDetector:
    """No-op detector returning empty detections for tests and degraded mode."""

    def __init__(self, provider: ExecutionProviderName = "CPU") -> None:
        self._provider: ExecutionProviderName = provider

    @property
    def provider(self) -> ExecutionProviderName:
        return self._provider

    def detect(self, frame_bgr: np.ndarray) -> FrameDetections:
        return FrameDetections(vehicles=(), persons=(), inference_ms=0.0)

    def close(self) -> None:
        return None
