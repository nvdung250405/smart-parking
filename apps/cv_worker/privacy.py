"""In-memory privacy anonymization and bounded JPEG encoding for cv_worker."""

from __future__ import annotations

import base64
import math
from collections.abc import Sequence
from typing import Any

import cv2
import numpy as np

from .spatial import NormalizedBBox, VehicleDetection

MAX_SNAPSHOT_BYTES = 512 * 1024
MAX_SNAPSHOT_BASE64_LEN = 700000

_PLATE_TOP_RATIO = 0.55
_PLATE_HORIZONTAL_INSET_RATIO = 0.08
_FACE_BOTTOM_RATIO = 0.45
_MIN_BLUR_KERNEL = 25
_PIXELATE_FACTOR = 8
_QUALITY_STEPS = (70, 55, 40)
_DOWNSCALE_FACTOR = 0.85


def _clamp_roi(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    frame_width: int,
    frame_height: int,
) -> tuple[int, int, int, int] | None:
    if frame_width <= 0 or frame_height <= 0:
        return None
    ix1 = max(0, min(frame_width, int(math.floor(x1))))
    iy1 = max(0, min(frame_height, int(math.floor(y1))))
    ix2 = max(0, min(frame_width, int(math.ceil(x2))))
    iy2 = max(0, min(frame_height, int(math.ceil(y2))))
    if ix2 <= ix1 or iy2 <= iy1:
        return None
    return (ix1, iy1, ix2, iy2)


def compute_plate_regions(
    vehicles: Sequence[VehicleDetection],
    frame_width: int,
    frame_height: int,
) -> list[tuple[int, int, int, int]]:
    """Compute pixel ROIs covering lower license-plate bands of detected vehicles."""
    regions: list[tuple[int, int, int, int]] = []
    for det in vehicles:
        bbox = det.bbox
        x1 = bbox.x1 * frame_width
        x2 = bbox.x2 * frame_width
        y1 = bbox.y1 * frame_height
        y2 = bbox.y2 * frame_height
        width = x2 - x1
        height = y2 - y1
        roi = _clamp_roi(
            x1 + _PLATE_HORIZONTAL_INSET_RATIO * width,
            y1 + _PLATE_TOP_RATIO * height,
            x2 - _PLATE_HORIZONTAL_INSET_RATIO * width,
            y2,
            frame_width,
            frame_height,
        )
        if roi is not None:
            regions.append(roi)
    return regions


def compute_face_regions(
    persons: Sequence[NormalizedBBox],
    frame_width: int,
    frame_height: int,
) -> list[tuple[int, int, int, int]]:
    """Compute pixel ROIs covering upper head/face bands of detected persons."""
    regions: list[tuple[int, int, int, int]] = []
    for bbox in persons:
        x1 = bbox.x1 * frame_width
        x2 = bbox.x2 * frame_width
        y1 = bbox.y1 * frame_height
        y2 = bbox.y2 * frame_height
        height = y2 - y1
        roi = _clamp_roi(
            x1,
            y1,
            x2,
            y1 + _FACE_BOTTOM_RATIO * height,
            frame_width,
            frame_height,
        )
        if roi is not None:
            regions.append(roi)
    return regions


def _blur_roi(roi: np.ndarray) -> np.ndarray:
    if roi.size == 0:
        return roi
    height, width = roi.shape[:2]
    small_w = max(1, width // _PIXELATE_FACTOR)
    small_h = max(1, height // _PIXELATE_FACTOR)

    if small_w < width or small_h < height:
        downsampled = cv2.resize(roi, (small_w, small_h), interpolation=cv2.INTER_AREA)
        pixelated = cv2.resize(downsampled, (width, height), interpolation=cv2.INTER_NEAREST)
    else:
        pixelated = roi.copy()

    kernel_w = max(_MIN_BLUR_KERNEL, (width // 4) | 1)
    kernel_h = max(_MIN_BLUR_KERNEL, (height // 4) | 1)
    return cv2.GaussianBlur(
        pixelated,
        (kernel_w, kernel_h),
        sigmaX=0,
        borderType=cv2.BORDER_REPLICATE,
    )


def anonymize_frame_in_memory(
    frame_bgr: np.ndarray,
    vehicles: Sequence[VehicleDetection],
    persons: Sequence[NormalizedBBox],
) -> np.ndarray:
    """Return a copy of frame_bgr with vehicle plate and person face regions blurred."""
    out = frame_bgr.copy()
    frame_height, frame_width = out.shape[:2]
    regions = compute_plate_regions(vehicles, frame_width, frame_height)
    regions.extend(compute_face_regions(persons, frame_width, frame_height))
    for x1, y1, x2, y2 in regions:
        out[y1:y2, x1:x2] = _blur_roi(out[y1:y2, x1:x2])
    return out


def encode_jpeg_bounded(
    frame_bgr: np.ndarray,
    max_bytes: int = MAX_SNAPSHOT_BYTES,
    max_height: int = 720,
    initial_quality: int = 85,
) -> bytes:
    """Encode BGR frame to JPEG strictly within max_bytes and max_height in RAM."""
    if max_bytes <= 0:
        raise ValueError(f"max_bytes must be positive, got {max_bytes}.")
    if max_height <= 0:
        raise ValueError(f"max_height must be positive, got {max_height}.")
    if not (1 <= initial_quality <= 100):
        raise ValueError(f"initial_quality must be in [1, 100], got {initial_quality}.")

    working = frame_bgr
    height, width = working.shape[:2]
    if height > max_height:
        scale = max_height / height
        new_w = max(1, int(round(width * scale)))
        working = cv2.resize(working, (new_w, max_height), interpolation=cv2.INTER_AREA)

    qualities: list[int] = [int(initial_quality)]
    for step in _QUALITY_STEPS:
        if step < initial_quality and step not in qualities:
            qualities.append(step)

    while True:
        for quality in qualities:
            ok, encoded = cv2.imencode(
                ".jpg",
                working,
                [int(cv2.IMWRITE_JPEG_QUALITY), quality],
            )
            if not ok:
                raise RuntimeError("OpenCV failed to encode frame as JPEG.")
            data = encoded.tobytes()
            if len(data) <= max_bytes and data.startswith(b"\xff\xd8\xff"):
                return data

        cur_h, cur_w = working.shape[:2]
        if cur_h <= 1 and cur_w <= 1:
            break
        next_w = max(1, int(round(cur_w * _DOWNSCALE_FACTOR)))
        next_h = max(1, int(round(cur_h * _DOWNSCALE_FACTOR)))
        if next_w == cur_w and next_h == cur_h:
            next_w = max(1, cur_w - 1)
            next_h = max(1, cur_h - 1)
        working = cv2.resize(working, (next_w, next_h), interpolation=cv2.INTER_AREA)

    raise ValueError(f"Unable to encode JPEG within {max_bytes} bytes.")


def build_anonymized_snapshot_payload(
    frame_bgr: np.ndarray,
    vehicles: Sequence[VehicleDetection],
    persons: Sequence[NormalizedBBox],
    snapshot_id: str,
    captured_at: str,
) -> dict[str, Any]:
    """Anonymize frame in memory and build an AnonymizedSnapshotPayload contract dict."""
    anonymized = anonymize_frame_in_memory(frame_bgr, vehicles, persons)
    max_raw_for_b64 = (MAX_SNAPSHOT_BASE64_LEN // 4) * 3
    target_max_bytes = min(MAX_SNAPSHOT_BYTES, max_raw_for_b64)

    jpeg_bytes = encode_jpeg_bounded(anonymized, max_bytes=target_max_bytes)
    image_base64 = base64.b64encode(jpeg_bytes).decode("ascii")
    while len(image_base64) > MAX_SNAPSHOT_BASE64_LEN and target_max_bytes > 1:
        target_max_bytes = max(1, int(target_max_bytes * 0.9))
        jpeg_bytes = encode_jpeg_bounded(anonymized, max_bytes=target_max_bytes)
        image_base64 = base64.b64encode(jpeg_bytes).decode("ascii")

    return {
        "snapshot_id": snapshot_id,
        "captured_at": captured_at,
        "anonymized": True,
        "mime_type": "image/jpeg",
        "image_base64": image_base64,
    }
