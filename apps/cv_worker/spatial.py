"""Pure deterministic spatial geometry module (AI Sandwich core)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

NormalizedPoint = tuple[float, float]
NormalizedPolygon = tuple[NormalizedPoint, ...]

ALLOWED_VEHICLE_LABELS = frozenset({"car", "truck", "bus"})
# Bottom 35% covers near and far tires under elevated perspective without roof bleed (ADR-0001).
DEFAULT_STRIP_HEIGHT_RATIO = 0.35

_EPS = 1e-12
_AREA_EPS = 1e-9
_RATIO_EPS = 1e-9


def _is_finite_number(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _validate_ratio(value: float, name: str) -> float:
    if not _is_finite_number(value):
        raise ValueError(f"{name} must be a finite number in (0.0, 1.0].")
    numeric = float(value)
    if not (0.0 < numeric <= 1.0):
        raise ValueError(f"{name} must be in (0.0, 1.0], got {numeric}.")
    return numeric


@dataclass(frozen=True)
class NormalizedBBox:
    """Axis-aligned bounding box with normalized coordinates in [0.0, 1.0]."""

    x1: float
    y1: float
    x2: float
    y2: float

    def __post_init__(self) -> None:
        for name, value in (
            ("x1", self.x1),
            ("y1", self.y1),
            ("x2", self.x2),
            ("y2", self.y2),
        ):
            if not _is_finite_number(value):
                raise ValueError(f"{name} must be a finite number in [0.0, 1.0].")
            numeric = float(value)
            if not (0.0 <= numeric <= 1.0):
                raise ValueError(f"{name} must be within [0.0, 1.0], got {numeric}.")
        if float(self.x1) >= float(self.x2):
            raise ValueError("x1 must be strictly less than x2.")
        if float(self.y1) >= float(self.y2):
            raise ValueError("y1 must be strictly less than y2.")

    @property
    def width(self) -> float:
        return float(self.x2) - float(self.x1)

    @property
    def height(self) -> float:
        return float(self.y2) - float(self.y1)


@dataclass(frozen=True)
class VehicleDetection:
    """Single object detection result passed into the deterministic spatial layer."""

    label: str
    confidence: float
    bbox: NormalizedBBox

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("Detection label must be a non-empty string.")
        if not _is_finite_number(self.confidence):
            raise ValueError("Detection confidence must be a finite number in [0.0, 1.0].")
        conf = float(self.confidence)
        if not (0.0 <= conf <= 1.0):
            raise ValueError(f"Detection confidence must be within [0.0, 1.0], got {conf}.")


@dataclass(frozen=True)
class ZoneGeometry:
    """Normalized polygon geometry associated with a configured zone identifier."""

    zone_id: str
    polygon: NormalizedPolygon

    def __post_init__(self) -> None:
        if not isinstance(self.zone_id, str) or not self.zone_id.strip():
            raise ValueError("zone_id must be a non-empty string.")
        object.__setattr__(self, "polygon", validate_normalized_polygon(self.polygon))


@dataclass(frozen=True)
class ZoneOccupancyObservation:
    """Instantaneous occupancy evaluation result for a single zone."""

    zone_id: str
    occupied: bool
    coverage_ratio: float
    confidence: float | None


def _cross(origin: NormalizedPoint, a: NormalizedPoint, b: NormalizedPoint) -> float:
    return (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])


def _on_segment(a: NormalizedPoint, b: NormalizedPoint, p: NormalizedPoint) -> bool:
    return (
        min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
        and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    )


def _segments_intersect(
    p1: NormalizedPoint,
    p2: NormalizedPoint,
    q1: NormalizedPoint,
    q2: NormalizedPoint,
) -> bool:
    o1 = _cross(p1, p2, q1)
    o2 = _cross(p1, p2, q2)
    o3 = _cross(q1, q2, p1)
    o4 = _cross(q1, q2, p2)

    if ((o1 > _EPS and o2 < -_EPS) or (o1 < -_EPS and o2 > _EPS)) and (
        (o3 > _EPS and o4 < -_EPS) or (o3 < -_EPS and o4 > _EPS)
    ):
        return True

    if abs(o1) <= _EPS and _on_segment(p1, p2, q1):
        return True
    if abs(o2) <= _EPS and _on_segment(p1, p2, q2):
        return True
    if abs(o3) <= _EPS and _on_segment(q1, q2, p1):
        return True
    if abs(o4) <= _EPS and _on_segment(q1, q2, p2):
        return True
    return False


def _adjacent_edges_fold_back(
    prev_pt: NormalizedPoint,
    shared_pt: NormalizedPoint,
    next_pt: NormalizedPoint,
) -> bool:
    if abs(_cross(shared_pt, prev_pt, next_pt)) > _EPS:
        return False
    dot = (prev_pt[0] - shared_pt[0]) * (next_pt[0] - shared_pt[0]) + (
        prev_pt[1] - shared_pt[1]
    ) * (next_pt[1] - shared_pt[1])
    return dot > _EPS


def polygon_area(polygon: NormalizedPolygon) -> float:
    """Compute polygon area using the Shoelace formula."""
    count = len(polygon)
    if count < 3:
        return 0.0
    area2 = 0.0
    for i in range(count):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % count]
        area2 += x1 * y2 - x2 * y1
    return abs(area2) * 0.5


def validate_normalized_polygon(polygon: Sequence[Sequence[float]]) -> NormalizedPolygon:
    """Validate simplicity, positive area, and [0.0, 1.0] coordinate bounds."""
    if isinstance(polygon, (str, bytes)) or len(polygon) < 3:
        raise ValueError("Polygon must contain at least 3 vertices.")

    points: list[NormalizedPoint] = []
    for idx, vertex in enumerate(polygon):
        if isinstance(vertex, (str, bytes)) or len(vertex) != 2:
            raise ValueError(f"Vertex {idx} must be an (x, y) pair.")
        x_raw, y_raw = vertex[0], vertex[1]
        if not (_is_finite_number(x_raw) and _is_finite_number(y_raw)):
            raise ValueError(f"Vertex {idx} coordinates must be finite numbers.")
        x = float(x_raw)
        y = float(y_raw)
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError(f"Vertex {idx} coordinates must lie within [0.0, 1.0].")
        points.append((x, y))

    count = len(points)
    for i in range(count):
        a = points[i]
        b = points[(i + 1) % count]
        if abs(a[0] - b[0]) <= _EPS and abs(a[1] - b[1]) <= _EPS:
            raise ValueError("Consecutive polygon vertices must not be identical.")

    if polygon_area(tuple(points)) <= _AREA_EPS:
        raise ValueError("Polygon area must be strictly positive (non-collinear).")

    for i in range(count):
        if _adjacent_edges_fold_back(
            points[(i - 1) % count],
            points[i],
            points[(i + 1) % count],
        ):
            raise ValueError("Adjacent polygon edges must not fold back and overlap.")

    for i in range(count):
        a = points[i]
        b = points[(i + 1) % count]
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if _segments_intersect(a, b, points[j], points[(j + 1) % count]):
                raise ValueError("Polygon edges must not intersect or touch each other.")

    return tuple(points)


def is_valid_simple_polygon(polygon: Sequence[Sequence[float]]) -> bool:
    """Return True iff polygon is valid, simple, non-degenerate, and normalized."""
    try:
        validate_normalized_polygon(polygon)
        return True
    except ValueError:
        return False


def extract_bottom_band_rect(
    bbox: NormalizedBBox,
    strip_height_ratio: float = DEFAULT_STRIP_HEIGHT_RATIO,
) -> tuple[float, float, float, float]:
    """Return ground-contact strip rectangle at the bottom edge of bbox."""
    ratio = _validate_ratio(strip_height_ratio, "strip_height_ratio")
    y_top = max(float(bbox.y1), float(bbox.y2) - ratio * bbox.height)
    return (float(bbox.x1), y_top, float(bbox.x2), float(bbox.y2))


def _clip_edge(
    subject: list[NormalizedPoint],
    inside: Callable[[NormalizedPoint], bool],
    intersect: Callable[[NormalizedPoint, NormalizedPoint], NormalizedPoint],
) -> list[NormalizedPoint]:
    if not subject:
        return []
    output: list[NormalizedPoint] = []
    prev_pt = subject[-1]
    prev_in = inside(prev_pt)

    for curr_pt in subject:
        curr_in = inside(curr_pt)
        if curr_in:
            if not prev_in:
                output.append(intersect(prev_pt, curr_pt))
            output.append(curr_pt)
        elif prev_in:
            output.append(intersect(prev_pt, curr_pt))
        prev_pt = curr_pt
        prev_in = curr_in
    return output


def clip_polygon_to_rect(
    polygon: NormalizedPolygon,
    rect: tuple[float, float, float, float],
) -> NormalizedPolygon:
    """Clip a convex or concave polygon against an axis-aligned rectangle (Sutherland-Hodgman)."""
    rx1, ry1, rx2, ry2 = rect
    points = list(polygon)

    def _lerp_x(a: NormalizedPoint, b: NormalizedPoint, bound_x: float) -> NormalizedPoint:
        dx = b[0] - a[0]
        if abs(dx) <= _EPS:
            return (bound_x, a[1])
        t = (bound_x - a[0]) / dx
        return (bound_x, a[1] + t * (b[1] - a[1]))

    def _lerp_y(a: NormalizedPoint, b: NormalizedPoint, bound_y: float) -> NormalizedPoint:
        dy = b[1] - a[1]
        if abs(dy) <= _EPS:
            return (a[0], bound_y)
        t = (bound_y - a[1]) / dy
        return (a[0] + t * (b[0] - a[0]), bound_y)

    points = _clip_edge(points, lambda p: p[0] >= rx1, lambda a, b: _lerp_x(a, b, rx1))
    points = _clip_edge(points, lambda p: p[0] <= rx2, lambda a, b: _lerp_x(a, b, rx2))
    points = _clip_edge(points, lambda p: p[1] >= ry1, lambda a, b: _lerp_y(a, b, ry1))
    points = _clip_edge(points, lambda p: p[1] <= ry2, lambda a, b: _lerp_y(a, b, ry2))
    return tuple(points) if len(points) >= 3 else ()


def compute_bottom_band_coverage(
    bbox: NormalizedBBox,
    polygon: NormalizedPolygon,
    strip_height_ratio: float = DEFAULT_STRIP_HEIGHT_RATIO,
) -> float:
    """Return fraction of the vehicle bottom band covered by the given zone polygon."""
    rx1, ry1, rx2, ry2 = extract_bottom_band_rect(bbox, strip_height_ratio)
    rect_area = (rx2 - rx1) * (ry2 - ry1)
    if rect_area <= 0.0:
        return 0.0
    clipped = clip_polygon_to_rect(polygon, (rx1, ry1, rx2, ry2))
    if not clipped:
        return 0.0
    coverage = polygon_area(clipped) / rect_area
    return min(1.0, max(0.0, coverage))


def filter_vehicle_detections(
    detections: Sequence[VehicleDetection],
    allowed_labels: frozenset[str] = ALLOWED_VEHICLE_LABELS,
    min_confidence: float = 0.0,
) -> tuple[VehicleDetection, ...]:
    """Keep only allowed vehicle classes above min_confidence (BR-01)."""
    if not _is_finite_number(min_confidence) or not (0.0 <= float(min_confidence) <= 1.0):
        raise ValueError("min_confidence must be a finite number in [0.0, 1.0].")
    normalized_labels = frozenset(label.strip().lower() for label in allowed_labels)
    threshold = float(min_confidence)
    return tuple(
        det
        for det in detections
        if det.label.strip().lower() in normalized_labels and float(det.confidence) >= threshold
    )


def find_occupying_vehicle_bboxes(
    polygon: NormalizedPolygon,
    detections: Sequence[VehicleDetection],
    *,
    bottom_band_ratio: float = 0.25,
    allowed_labels: frozenset[str] = ALLOWED_VEHICLE_LABELS,
    min_confidence: float = 0.0,
    strip_height_ratio: float = DEFAULT_STRIP_HEIGHT_RATIO,
) -> tuple[NormalizedBBox, ...]:
    """Return bboxes of allowed vehicles whose bottom band covers polygon >= bottom_band_ratio."""
    threshold = _validate_ratio(bottom_band_ratio, "bottom_band_ratio")
    _validate_ratio(strip_height_ratio, "strip_height_ratio")
    vehicles = filter_vehicle_detections(
        detections,
        allowed_labels=allowed_labels,
        min_confidence=min_confidence,
    )
    return tuple(
        det.bbox
        for det in vehicles
        if compute_bottom_band_coverage(
            det.bbox,
            polygon,
            strip_height_ratio=strip_height_ratio,
        )
        + _RATIO_EPS
        >= threshold
    )


def evaluate_zones_occupancy(
    zones: Sequence[ZoneGeometry],
    detections: Sequence[VehicleDetection],
    bottom_band_ratio: float = 0.25,
    allowed_labels: frozenset[str] = ALLOWED_VEHICLE_LABELS,
    min_confidence: float = 0.0,
    strip_height_ratio: float = DEFAULT_STRIP_HEIGHT_RATIO,
) -> dict[str, ZoneOccupancyObservation]:
    """Evaluate instantaneous occupancy across zones using a unified bottom-band rule."""
    threshold = _validate_ratio(bottom_band_ratio, "bottom_band_ratio")
    _validate_ratio(strip_height_ratio, "strip_height_ratio")
    vehicles = filter_vehicle_detections(
        detections,
        allowed_labels=allowed_labels,
        min_confidence=min_confidence,
    )

    results: dict[str, ZoneOccupancyObservation] = {}
    for zone in zones:
        max_coverage = 0.0
        best_confidence: float | None = None
        for det in vehicles:
            coverage = compute_bottom_band_coverage(
                det.bbox,
                zone.polygon,
                strip_height_ratio=strip_height_ratio,
            )
            if coverage > max_coverage:
                max_coverage = coverage
            if coverage + _RATIO_EPS >= threshold:
                conf = float(det.confidence)
                if best_confidence is None or conf > best_confidence:
                    best_confidence = conf

        results[zone.zone_id] = ZoneOccupancyObservation(
            zone_id=zone.zone_id,
            occupied=best_confidence is not None,
            coverage_ratio=max_coverage,
            confidence=best_confidence,
        )
    return results
