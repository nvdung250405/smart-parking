"""Pure-Python geometry validation for normalized [0.0, 1.0] polygons."""

from __future__ import annotations

import math
from typing import Any

from ...core.errors import AppError

_EPS = 1e-12
_AREA_EPS = 1e-9
MAX_POLYGON_VERTICES = 64


def _invalid_polygon(reason: str) -> AppError:
    return AppError(
        status_code=422,
        error_code="INVALID_POLYGON",
        message="Polygon must be simple, non-degenerate, and normalized within [0.0, 1.0].",
        details=[{"field": "polygon", "reason": reason}],
    )


def _cross(
    origin: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
) -> float:
    return (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])


def _on_segment(
    a: tuple[float, float],
    b: tuple[float, float],
    p: tuple[float, float],
) -> bool:
    return (
        min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
        and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    )


def _segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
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
    prev_pt: tuple[float, float],
    shared_pt: tuple[float, float],
    next_pt: tuple[float, float],
) -> bool:
    if abs(_cross(shared_pt, prev_pt, next_pt)) > _EPS:
        return False
    dot = (prev_pt[0] - shared_pt[0]) * (next_pt[0] - shared_pt[0]) + (
        prev_pt[1] - shared_pt[1]
    ) * (next_pt[1] - shared_pt[1])
    return dot > _EPS


def validate_normalized_polygon(polygon: Any) -> list[list[float]]:
    """Validate polygon vertices, range, area, and simplicity without external CV deps."""
    if not isinstance(polygon, list) or len(polygon) < 3:
        raise _invalid_polygon("Polygon must be a list of at least 3 vertices.")
    if len(polygon) > MAX_POLYGON_VERTICES:
        raise _invalid_polygon(f"Polygon must not exceed {MAX_POLYGON_VERTICES} vertices.")

    points: list[tuple[float, float]] = []
    for idx, vertex in enumerate(polygon):
        if not isinstance(vertex, (list, tuple)) or len(vertex) != 2:
            raise _invalid_polygon(f"Vertex {idx} must be a [x, y] pair.")
        x_raw, y_raw = vertex
        if (
            isinstance(x_raw, bool)
            or isinstance(y_raw, bool)
            or not isinstance(x_raw, (int, float))
            or not isinstance(y_raw, (int, float))
        ):
            raise _invalid_polygon(f"Vertex {idx} coordinates must be finite numbers.")
        x = float(x_raw)
        y = float(y_raw)
        if not (math.isfinite(x) and math.isfinite(y)):
            raise _invalid_polygon(f"Vertex {idx} coordinates must be finite numbers.")
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise _invalid_polygon(f"Vertex {idx} coordinates must be within [0.0, 1.0].")
        points.append((x, y))

    count = len(points)
    for i in range(count):
        a = points[i]
        b = points[(i + 1) % count]
        if abs(a[0] - b[0]) <= _EPS and abs(a[1] - b[1]) <= _EPS:
            raise _invalid_polygon("Consecutive polygon vertices must not be identical.")

    area2 = 0.0
    for i in range(count):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % count]
        area2 += x1 * y2 - x2 * y1
    if abs(area2) * 0.5 <= _AREA_EPS:
        raise _invalid_polygon("Polygon area must be strictly positive (non-collinear).")

    for i in range(count):
        prev_pt = points[(i - 1) % count]
        curr_pt = points[i]
        next_pt = points[(i + 1) % count]
        if _adjacent_edges_fold_back(prev_pt, curr_pt, next_pt):
            raise _invalid_polygon("Adjacent polygon edges must not fold back and overlap.")

    for i in range(count):
        a = points[i]
        b = points[(i + 1) % count]
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            c = points[j]
            d = points[(j + 1) % count]
            if _segments_intersect(a, b, c, d):
                raise _invalid_polygon("Polygon edges must not intersect or touch each other.")

    return [[x, y] for x, y in points]
