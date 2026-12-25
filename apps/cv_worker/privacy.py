"""In-memory privacy anonymization and bounded JPEG encoding for cv_worker."""

from __future__ import annotations

import base64
import math
import unicodedata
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
_MAX_BLUR_KERNEL = 61
_PIXELATE_FACTOR = 8
_QUALITY_STEPS = (70, 55, 40)
_DOWNSCALE_FACTOR = 0.85

_AMBER_BGR = (11, 158, 245)
_DARK_OUTLINE_BGR = (42, 23, 15)
_RED_BGR = (68, 68, 239)
_WHITE_BGR = (248, 250, 252)
_POLYGON_FILL_ALPHA = 0.14
_MAX_LABEL_LEN = 24
_DEFAULT_VIOLATION_LABEL = "NO_PARKING"


def _ensure_bgr(frame: np.ndarray) -> np.ndarray:
    """Validate frame dimensions and convert 2D grayscale or 4-channel BGRA to 3-channel BGR."""
    if frame.ndim == 2:
        height, width = frame.shape
        if height <= 0 or width <= 0:
            raise ValueError("Frame dimensions must be strictly positive.")
        return cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    if frame.ndim == 3 and frame.shape[2] == 4:
        height, width = frame.shape[:2]
        if height <= 0 or width <= 0:
            raise ValueError("Frame dimensions must be strictly positive.")
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    if frame.ndim == 3 and frame.shape[2] == 3:
        height, width = frame.shape[:2]
        if height <= 0 or width <= 0:
            raise ValueError("Frame dimensions must be strictly positive.")
        return frame
    raise ValueError(f"Expected HxW, HxWx3, or HxWx4 image frame, got shape {frame.shape}.")


def _to_ascii_label(label: str | None) -> str:
    """Normalize a zone label into a concise printable ASCII badge string."""
    if not label:
        return _DEFAULT_VIOLATION_LABEL
    replaced = label.replace("Đ", "D").replace("đ", "d")
    normalized = unicodedata.normalize("NFKD", replaced)
    ascii_only = "".join(ch for ch in normalized if 32 <= ord(ch) <= 126)
    collapsed = " ".join(ascii_only.split())
    truncated = collapsed[:_MAX_LABEL_LEN].rstrip()
    return truncated or _DEFAULT_VIOLATION_LABEL


def _draw_dashed_polygon(
    image: np.ndarray,
    pts: np.ndarray,
    color: tuple[int, int, int],
    outline_color: tuple[int, int, int],
    thickness: int,
) -> None:
    dash_len = max(8, thickness * 5)
    gap_len = max(5, thickness * 3)
    step = float(dash_len + gap_len)
    segments: list[tuple[tuple[int, int], tuple[int, int]]] = []

    count = len(pts)
    for idx in range(count):
        x1, y1 = int(pts[idx][0]), int(pts[idx][1])
        x2, y2 = int(pts[(idx + 1) % count][0]), int(pts[(idx + 1) % count][1])
        dx = float(x2 - x1)
        dy = float(y2 - y1)
        edge_len = math.hypot(dx, dy)
        if edge_len < 1e-6:
            continue
        ux = dx / edge_len
        uy = dy / edge_len
        dist = 0.0
        while dist < edge_len:
            seg_end = min(edge_len, dist + dash_len)
            p_start = (int(round(x1 + ux * dist)), int(round(y1 + uy * dist)))
            p_end = (int(round(x1 + ux * seg_end)), int(round(y1 + uy * seg_end)))
            segments.append((p_start, p_end))
            dist += step

    for p_start, p_end in segments:
        cv2.line(image, p_start, p_end, outline_color, thickness + 2, cv2.LINE_AA)
    for p_start, p_end in segments:
        cv2.line(image, p_start, p_end, color, thickness, cv2.LINE_AA)


def _draw_rounded_pill(
    image: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    fill_bgr: tuple[int, int, int],
    border_bgr: tuple[int, int, int],
    border_thickness: int,
) -> None:
    if x2 <= x1 or y2 <= y1:
        return
    radius = min((y2 - y1) // 2, (x2 - x1) // 2, max(4, border_thickness * 3))
    if radius <= 1:
        cv2.rectangle(image, (x1, y1), (x2, y2), fill_bgr, -1)
        cv2.rectangle(image, (x1, y1), (x2, y2), border_bgr, border_thickness, cv2.LINE_AA)
        return

    cv2.rectangle(image, (x1 + radius, y1), (x2 - radius, y2), fill_bgr, -1)
    cv2.rectangle(image, (x1, y1 + radius), (x2, y2 - radius), fill_bgr, -1)
    for cx, cy in (
        (x1 + radius, y1 + radius),
        (x2 - radius, y1 + radius),
        (x1 + radius, y2 - radius),
        (x2 - radius, y2 - radius),
    ):
        cv2.circle(image, (cx, cy), radius, fill_bgr, -1, cv2.LINE_AA)

    cv2.line(image, (x1 + radius, y1), (x2 - radius, y1), border_bgr, border_thickness, cv2.LINE_AA)
    cv2.line(image, (x1 + radius, y2), (x2 - radius, y2), border_bgr, border_thickness, cv2.LINE_AA)
    cv2.line(image, (x1, y1 + radius), (x1, y2 - radius), border_bgr, border_thickness, cv2.LINE_AA)
    cv2.line(image, (x2, y1 + radius), (x2, y2 - radius), border_bgr, border_thickness, cv2.LINE_AA)
    cv2.ellipse(
        image,
        (x1 + radius, y1 + radius),
        (radius, radius),
        180.0,
        0.0,
        90.0,
        border_bgr,
        border_thickness,
        cv2.LINE_AA,
    )
    cv2.ellipse(
        image,
        (x2 - radius, y1 + radius),
        (radius, radius),
        270.0,
        0.0,
        90.0,
        border_bgr,
        border_thickness,
        cv2.LINE_AA,
    )
    cv2.ellipse(
        image,
        (x2 - radius, y2 - radius),
        (radius, radius),
        0.0,
        0.0,
        90.0,
        border_bgr,
        border_thickness,
        cv2.LINE_AA,
    )
    cv2.ellipse(
        image,
        (x1 + radius, y2 - radius),
        (radius, radius),
        90.0,
        0.0,
        90.0,
        border_bgr,
        border_thickness,
        cv2.LINE_AA,
    )


def annotate_violation_regions(
    frame_bgr: np.ndarray,
    zone_polygon: Sequence[Sequence[float]],
    offending_bboxes: Sequence[NormalizedBBox],
    *,
    label_text: str = "NO_PARKING",
) -> np.ndarray:
    """Render violation zone polygon, offending vehicle boxes, and label pill on a frame copy."""
    out = _ensure_bgr(frame_bgr).copy()
    height, width = out.shape[:2]
    if len(zone_polygon) < 3:
        return out

    thickness = max(2, round(height / 360))
    pts = np.array(
        [
            [
                max(0, min(width - 1, int(round(float(vertex[0]) * width)))),
                max(0, min(height - 1, int(round(float(vertex[1]) * height)))),
            ]
            for vertex in zone_polygon
        ],
        dtype=np.int32,
    )

    overlay = out.copy()
    cv2.fillPoly(overlay, [pts], _AMBER_BGR)
    out = cv2.addWeighted(
        overlay,
        _POLYGON_FILL_ALPHA,
        out,
        1.0 - _POLYGON_FILL_ALPHA,
        0.0,
    )

    _draw_dashed_polygon(out, pts, _AMBER_BGR, _DARK_OUTLINE_BGR, thickness)

    for bbox in offending_bboxes:
        bx1 = max(0, min(width - 1, int(round(bbox.x1 * width))))
        by1 = max(0, min(height - 1, int(round(bbox.y1 * height))))
        bx2 = max(0, min(width - 1, int(round(bbox.x2 * width))))
        by2 = max(0, min(height - 1, int(round(bbox.y2 * height))))
        if bx2 <= bx1 or by2 <= by1:
            continue
        cv2.rectangle(out, (bx1, by1), (bx2, by2), _DARK_OUTLINE_BGR, thickness + 2, cv2.LINE_AA)
        cv2.rectangle(out, (bx1, by1), (bx2, by2), _RED_BGR, thickness, cv2.LINE_AA)

    badge_text = f"! {_to_ascii_label(label_text)}"
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = max(0.45, min(1.0, height / 1100.0))
    font_thickness = max(1, round(thickness * 0.75))
    (text_w, text_h), baseline = cv2.getTextSize(badge_text, font, font_scale, font_thickness)

    pad_x = max(10, thickness * 5)
    pad_y = max(4, thickness * 2)
    pill_w = text_w + 2 * pad_x
    pill_h = text_h + baseline + 2 * pad_y

    poly_min_y = int(pts[:, 1].min())
    top_band_y = poly_min_y + max(4, thickness * 2)
    top_xs = pts[pts[:, 1] <= top_band_y, 0]
    anchor_cx = int(round(float(top_xs.mean())))
    gap = max(4, thickness * 2)

    px1 = max(0, min(max(0, width - 1 - pill_w), anchor_cx - pill_w // 2))
    py1 = max(0, min(max(0, height - 1 - pill_h), poly_min_y - pill_h - gap))
    px2 = min(width - 1, px1 + pill_w)
    py2 = min(height - 1, py1 + pill_h)

    _draw_rounded_pill(out, px1, py1, px2, py2, _DARK_OUTLINE_BGR, _AMBER_BGR, thickness)
    text_origin = (px1 + pad_x, min(py2 - 1, py1 + pad_y + text_h))
    cv2.putText(
        out,
        badge_text,
        text_origin,
        font,
        font_scale,
        _WHITE_BGR,
        font_thickness,
        cv2.LINE_AA,
    )
    return out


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

    kernel_w = min(_MAX_BLUR_KERNEL, max(_MIN_BLUR_KERNEL, (width // 4) | 1))
    kernel_h = min(_MAX_BLUR_KERNEL, max(_MIN_BLUR_KERNEL, (height // 4) | 1))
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
    out = _ensure_bgr(frame_bgr).copy()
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

    working = _ensure_bgr(frame_bgr)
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
    *,
    violation_zone_polygon: Sequence[Sequence[float]] | None = None,
    offending_bboxes: Sequence[NormalizedBBox] = (),
    violation_label: str | None = None,
) -> dict[str, Any]:
    """Anonymize frame in memory, optionally overlay violation regions, and build contract dict."""
    anonymized = anonymize_frame_in_memory(frame_bgr, vehicles, persons)
    rendered = anonymized
    if violation_zone_polygon is not None and len(violation_zone_polygon) >= 3:
        rendered = annotate_violation_regions(
            anonymized,
            violation_zone_polygon,
            offending_bboxes,
            label_text=violation_label if violation_label is not None else _DEFAULT_VIOLATION_LABEL,
        )

    max_raw_for_b64 = (MAX_SNAPSHOT_BASE64_LEN // 4) * 3
    target_max_bytes = min(MAX_SNAPSHOT_BYTES, max_raw_for_b64)

    jpeg_bytes = encode_jpeg_bounded(rendered, max_bytes=target_max_bytes)
    image_base64 = base64.b64encode(jpeg_bytes).decode("ascii")
    while len(image_base64) > MAX_SNAPSHOT_BASE64_LEN and target_max_bytes > 1:
        target_max_bytes = max(1, int(target_max_bytes * 0.9))
        jpeg_bytes = encode_jpeg_bounded(rendered, max_bytes=target_max_bytes)
        image_base64 = base64.b64encode(jpeg_bytes).decode("ascii")

    return {
        "snapshot_id": snapshot_id,
        "captured_at": captured_at,
        "anonymized": True,
        "mime_type": "image/jpeg",
        "image_base64": image_base64,
    }
