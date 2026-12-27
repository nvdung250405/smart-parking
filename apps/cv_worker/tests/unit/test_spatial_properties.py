"""Property-based (invariant) tests for apps/cv_worker/spatial.py."""

from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st

from apps.cv_worker.spatial import (
    NormalizedBBox,
    NormalizedPolygon,
    VehicleDetection,
    ZoneGeometry,
    compute_bottom_band_coverage,
    evaluate_zones_occupancy,
    find_occupying_vehicle_bboxes,
    is_valid_simple_polygon,
    validate_normalized_polygon,
)

_HYPOTHESIS_SETTINGS = settings(max_examples=80, derandomize=True, deadline=None)
_NON_VEHICLE_LABELS = ("person", "bicycle", "dog", "motorcycle", "cat", "traffic light")


@st.composite
def valid_convex_polygon_strategy(
    draw: st.DrawFn,
    *,
    min_coord: float = 0.0,
    max_coord: float = 1.0,
) -> NormalizedPolygon:
    """Generate a guaranteed simple convex polygon with strictly positive area."""
    margin = 0.04
    cx = draw(
        st.floats(min_value=min_coord + margin, max_value=max_coord - margin, allow_nan=False)
    )
    cy = draw(
        st.floats(min_value=min_coord + margin, max_value=max_coord - margin, allow_nan=False)
    )
    max_radius = min(cx - min_coord, max_coord - cx, cy - min_coord, max_coord - cy)
    radius = draw(st.floats(min_value=0.02, max_value=max(0.02, max_radius), allow_nan=False))
    num_vertices = draw(st.integers(min_value=3, max_value=8))
    base_angle = draw(st.floats(min_value=0.0, max_value=2.0 * math.pi, allow_nan=False))
    step = (2.0 * math.pi) / num_vertices
    jitter_max = step * 0.25

    points: list[tuple[float, float]] = []
    for idx in range(num_vertices):
        jitter = draw(st.floats(min_value=-jitter_max, max_value=jitter_max, allow_nan=False))
        angle = base_angle + idx * step + jitter
        px = min(max_coord, max(min_coord, cx + radius * math.cos(angle)))
        py = min(max_coord, max(min_coord, cy + radius * math.sin(angle)))
        points.append((px, py))

    return validate_normalized_polygon(points)


@st.composite
def valid_concave_polygon_strategy(draw: st.DrawFn) -> NormalizedPolygon:
    """Generate a valid concave L-shaped polygon, including edge-hugging coordinates at 0.0/1.0."""
    x0 = draw(st.floats(min_value=0.0, max_value=0.45, allow_nan=False))
    y0 = draw(st.floats(min_value=0.0, max_value=0.45, allow_nan=False))
    width = draw(st.floats(min_value=0.1, max_value=1.0 - x0, allow_nan=False))
    height = draw(st.floats(min_value=0.1, max_value=1.0 - y0, allow_nan=False))
    cut_w = draw(st.floats(min_value=0.25, max_value=0.75, allow_nan=False)) * width
    cut_h = draw(st.floats(min_value=0.25, max_value=0.75, allow_nan=False)) * height
    x1 = min(1.0, x0 + width)
    y1 = min(1.0, y0 + height)
    xm = x0 + cut_w
    ym = y0 + cut_h
    return validate_normalized_polygon(
        ((x0, y0), (x1, y0), (x1, ym), (xm, ym), (xm, y1), (x0, y1))
    )


@st.composite
def valid_polygon_strategy(draw: st.DrawFn) -> NormalizedPolygon:
    return draw(st.one_of(valid_convex_polygon_strategy(), valid_concave_polygon_strategy()))


@st.composite
def valid_bbox_strategy(draw: st.DrawFn) -> NormalizedBBox:
    x1 = draw(st.floats(min_value=0.0, max_value=0.98, allow_nan=False))
    y1 = draw(st.floats(min_value=0.0, max_value=0.98, allow_nan=False))
    x2 = draw(st.floats(min_value=x1 + 1e-3, max_value=1.0, allow_nan=False))
    y2 = draw(st.floats(min_value=y1 + 1e-3, max_value=1.0, allow_nan=False))
    return NormalizedBBox(x1=x1, y1=y1, x2=x2, y2=y2)


@st.composite
def vehicle_detection_strategy(draw: st.DrawFn) -> VehicleDetection:
    label = draw(st.sampled_from(("car", "truck", "bus", "CAR", "Truck")))
    conf = draw(st.floats(min_value=0.0, max_value=1.0, allow_nan=False))
    bbox = draw(valid_bbox_strategy())
    return VehicleDetection(label=label, confidence=conf, bbox=bbox)


@st.composite
def non_vehicle_detection_strategy(draw: st.DrawFn) -> VehicleDetection:
    label = draw(st.sampled_from(_NON_VEHICLE_LABELS))
    conf = draw(st.floats(min_value=0.0, max_value=1.0, allow_nan=False))
    bbox = draw(valid_bbox_strategy())
    return VehicleDetection(label=label, confidence=conf, bbox=bbox)


@_HYPOTHESIS_SETTINGS
@given(
    polygon=valid_polygon_strategy(),
    bbox=valid_bbox_strategy(),
    strip_height_ratio=st.floats(min_value=0.01, max_value=1.0, allow_nan=False),
)
def test_bottom_band_coverage_is_finite_and_bounded_unit_interval(
    polygon: NormalizedPolygon,
    bbox: NormalizedBBox,
    strip_height_ratio: float,
) -> None:
    coverage = compute_bottom_band_coverage(
        bbox,
        polygon,
        strip_height_ratio=strip_height_ratio,
    )
    assert math.isfinite(coverage)
    assert 0.0 <= coverage <= 1.0


@_HYPOTHESIS_SETTINGS
@given(
    polygons=st.lists(valid_polygon_strategy(), min_size=1, max_size=4),
    detections=st.lists(vehicle_detection_strategy(), min_size=0, max_size=5),
    r_a=st.floats(min_value=0.01, max_value=1.0, allow_nan=False),
    r_b=st.floats(min_value=0.01, max_value=1.0, allow_nan=False),
)
def test_increasing_bottom_band_ratio_never_increases_occupied_set(
    polygons: list[NormalizedPolygon],
    detections: list[VehicleDetection],
    r_a: float,
    r_b: float,
) -> None:
    r1, r2 = (r_a, r_b) if r_a <= r_b else (r_b, r_a)
    zones = [ZoneGeometry(zone_id=f"z-{idx}", polygon=poly) for idx, poly in enumerate(polygons)]

    res_low = evaluate_zones_occupancy(zones, detections, bottom_band_ratio=r1)
    res_high = evaluate_zones_occupancy(zones, detections, bottom_band_ratio=r2)

    occupied_low = {zid for zid, obs in res_low.items() if obs.occupied}
    occupied_high = {zid for zid, obs in res_high.items() if obs.occupied}
    assert occupied_high <= occupied_low

    for zone in zones:
        bboxes_low = set(
            find_occupying_vehicle_bboxes(zone.polygon, detections, bottom_band_ratio=r1)
        )
        bboxes_high = set(
            find_occupying_vehicle_bboxes(zone.polygon, detections, bottom_band_ratio=r2)
        )
        assert bboxes_high <= bboxes_low


@_HYPOTHESIS_SETTINGS
@given(
    polygons=st.lists(valid_polygon_strategy(), min_size=1, max_size=3),
    vehicles=st.lists(vehicle_detection_strategy(), min_size=0, max_size=4),
    noise=st.lists(non_vehicle_detection_strategy(), min_size=1, max_size=6),
    bottom_band_ratio=st.floats(min_value=0.05, max_value=0.95, allow_nan=False),
    min_confidence=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
)
def test_non_vehicle_noise_never_changes_zone_occupancy_br01(
    polygons: list[NormalizedPolygon],
    vehicles: list[VehicleDetection],
    noise: list[VehicleDetection],
    bottom_band_ratio: float,
    min_confidence: float,
) -> None:
    zones = [ZoneGeometry(zone_id=f"z-{idx}", polygon=poly) for idx, poly in enumerate(polygons)]
    baseline = evaluate_zones_occupancy(
        zones,
        vehicles,
        bottom_band_ratio=bottom_band_ratio,
        min_confidence=min_confidence,
    )
    with_noise = evaluate_zones_occupancy(
        zones,
        [*noise[: len(noise) // 2], *vehicles, *noise[len(noise) // 2 :]],
        bottom_band_ratio=bottom_band_ratio,
        min_confidence=min_confidence,
    )
    assert with_noise == baseline


@_HYPOTHESIS_SETTINGS
@given(
    edge_kind=st.sampled_from(("full_frame", "top_left_concave", "bottom_right_tri")),
    x1=st.sampled_from((0.0, 1e-4, 0.25, 0.5, 0.999)),
    y1=st.sampled_from((0.0, 1e-4, 0.25, 0.5, 0.999)),
    dx=st.sampled_from((1e-4, 0.05, 0.5, 1.0)),
    dy=st.sampled_from((1e-4, 0.05, 0.5, 1.0)),
)
def test_boundary_hugging_polygons_and_bboxes_never_raise_or_emit_nan(
    edge_kind: str,
    x1: float,
    y1: float,
    dx: float,
    dy: float,
) -> None:
    if edge_kind == "full_frame":
        poly: NormalizedPolygon = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    elif edge_kind == "top_left_concave":
        poly = ((0.0, 0.0), (1.0, 0.0), (1.0, 0.3), (0.3, 0.3), (0.3, 1.0), (0.0, 1.0))
    else:
        poly = ((1.0, 1.0), (0.0, 1.0), (1.0, 0.0))

    assert is_valid_simple_polygon(poly)
    x2 = min(1.0, x1 + dx)
    y2 = min(1.0, y1 + dy)
    if x2 <= x1 or y2 <= y1:
        return

    bbox = NormalizedBBox(x1=x1, y1=y1, x2=x2, y2=y2)
    cov = compute_bottom_band_coverage(bbox, poly)
    assert math.isfinite(cov)
    assert 0.0 <= cov <= 1.0

    obs = evaluate_zones_occupancy(
        [ZoneGeometry(zone_id="edge-zone", polygon=poly)],
        [VehicleDetection(label="car", confidence=0.8, bbox=bbox)],
    )["edge-zone"]
    assert math.isfinite(obs.coverage_ratio)
    assert 0.0 <= obs.coverage_ratio <= 1.0
