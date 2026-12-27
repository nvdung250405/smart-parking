"""Pure deterministic unit tests for apps/cv_worker/spatial.py (Slice 3)."""

from __future__ import annotations

import math

import pytest

from apps.cv_worker.spatial import (
    DEFAULT_STRIP_HEIGHT_RATIO,
    NormalizedBBox,
    VehicleDetection,
    ZoneGeometry,
    compute_bottom_band_coverage,
    evaluate_zones_occupancy,
    filter_vehicle_detections,
    find_occupying_vehicle_bboxes,
    is_valid_simple_polygon,
    validate_normalized_polygon,
)


def test_validate_normalized_polygon_accepts_convex_and_concave() -> None:
    convex = [(0.1, 0.1), (0.4, 0.1), (0.4, 0.4), (0.1, 0.4)]
    concave_l = [(0.1, 0.1), (0.5, 0.1), (0.5, 0.2), (0.2, 0.2), (0.2, 0.6), (0.1, 0.6)]
    assert is_valid_simple_polygon(convex) is True
    assert is_valid_simple_polygon(concave_l) is True
    assert len(validate_normalized_polygon(concave_l)) == 6


@pytest.mark.parametrize(
    "bad_polygon",
    [
        [(0.1, 0.1), (0.2, 0.2)],
        [(0.1, 0.1), (1.1, 0.1), (0.5, 0.5)],
        [(0.1, 0.1), (0.5, 0.5), (0.9, 0.9)],
        [(0.1, 0.1), (0.5, 0.5), (0.5, 0.1), (0.1, 0.5)],
        [(0.1, 0.1), (0.5, 0.1), (0.3, 0.1), (0.3, 0.5), (0.1, 0.5)],
        [(True, 0.1), (0.5, 0.1), (0.5, 0.5)],
        [(math.nan, 0.1), (0.5, 0.1), (0.5, 0.5)],
    ],
)
def test_validate_normalized_polygon_rejects_invalid_shapes(bad_polygon: list[object]) -> None:
    assert is_valid_simple_polygon(bad_polygon) is False  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        validate_normalized_polygon(bad_polygon)  # type: ignore[arg-type]


def test_filter_vehicle_detections_excludes_non_vehicles() -> None:
    box = NormalizedBBox(0.2, 0.2, 0.4, 0.6)
    dets = [
        VehicleDetection("person", 0.99, box),
        VehicleDetection("bicycle", 0.95, box),
        VehicleDetection("motorcycle", 0.95, box),
        VehicleDetection("shadow", 0.80, box),
        VehicleDetection("CAR", 0.82, box),
        VehicleDetection("truck", 0.78, box),
        VehicleDetection("Bus", 0.70, box),
    ]
    kept = filter_vehicle_detections(dets)
    assert [d.label.lower() for d in kept] == ["car", "truck", "bus"]

    zone = ZoneGeometry("slot-1", ((0.1, 0.1), (0.5, 0.1), (0.5, 0.7), (0.1, 0.7)))
    obs = evaluate_zones_occupancy([zone], [VehicleDetection("person", 0.99, box)])
    assert obs["slot-1"].occupied is False
    assert obs["slot-1"].coverage_ratio == 0.0
    assert obs["slot-1"].confidence is None


def test_perspective_roof_overlap_does_not_occupy_back_row_slot() -> None:
    front_slot = ZoneGeometry("front", ((0.2, 0.6), (0.8, 0.6), (0.8, 0.95), (0.2, 0.95)))
    back_slot = ZoneGeometry("back", ((0.2, 0.2), (0.8, 0.2), (0.8, 0.55), (0.2, 0.55)))
    tall_car = VehicleDetection("car", 0.92, NormalizedBBox(0.3, 0.25, 0.7, 0.90))

    obs = evaluate_zones_occupancy([front_slot, back_slot], [tall_car])
    assert obs["front"].occupied is True
    assert obs["front"].coverage_ratio == pytest.approx(1.0)
    assert obs["back"].occupied is False
    assert obs["back"].coverage_ratio == pytest.approx(0.0)


def test_bottom_band_threshold_boundaries_and_straddling_two_slots() -> None:
    slot_a = ZoneGeometry("slot-a", ((0.0, 0.5), (0.5, 0.5), (0.5, 0.9), (0.0, 0.9)))
    slot_b = ZoneGeometry("slot-b", ((0.5, 0.5), (1.0, 0.5), (1.0, 0.9), (0.5, 0.9)))

    # Bottom width is 0.40: 24.9% in slot-b means x2 = 0.5 + 0.0996 = 0.5996.
    car_249 = VehicleDetection("car", 0.85, NormalizedBBox(0.1996, 0.4, 0.5996, 0.8))
    obs_249 = evaluate_zones_occupancy([slot_a, slot_b], [car_249], bottom_band_ratio=0.25)
    assert obs_249["slot-a"].occupied is True
    assert obs_249["slot-b"].occupied is False
    assert obs_249["slot-b"].coverage_ratio == pytest.approx(0.249, abs=1e-6)

    # Exact 25.0% in slot-b (x1 = 0.20, x2 = 0.60, 0.10 / 0.40 = 0.25).
    car_250 = VehicleDetection("car", 0.88, NormalizedBBox(0.20, 0.4, 0.60, 0.8))
    obs_250 = evaluate_zones_occupancy([slot_a, slot_b], [car_250], bottom_band_ratio=0.25)
    assert obs_250["slot-a"].occupied is True
    assert obs_250["slot-a"].coverage_ratio == pytest.approx(0.75)
    assert obs_250["slot-b"].occupied is True
    assert obs_250["slot-b"].coverage_ratio == pytest.approx(0.25)
    assert obs_250["slot-b"].confidence == pytest.approx(0.88)


def test_concave_l_shaped_zone_coverage_uses_sutherland_hodgman() -> None:
    l_zone = (
        (0.2, 0.2),
        (0.8, 0.2),
        (0.8, 0.4),
        (0.4, 0.4),
        (0.4, 0.8),
        (0.2, 0.8),
    )
    # Bottom band covers x=[0.2, 0.8], y=[0.7, 0.8]; only left third [0.2, 0.4] overlaps L-leg.
    bbox = NormalizedBBox(0.2, 0.3, 0.8, 0.8)
    coverage = compute_bottom_band_coverage(bbox, l_zone, strip_height_ratio=0.20)
    assert coverage == pytest.approx(1.0 / 3.0, abs=1e-6)


def test_resolution_invariance_with_normalized_coordinates() -> None:
    def _normalize_bbox(px: tuple[int, int, int, int], w: int, h: int) -> NormalizedBBox:
        return NormalizedBBox(px[0] / w, px[1] / h, px[2] / w, px[3] / h)

    zone = ZoneGeometry("s1", ((0.2, 0.5), (0.6, 0.5), (0.6, 0.9), (0.2, 0.9)))
    det_720p = VehicleDetection("car", 0.9, _normalize_bbox((384, 360, 768, 576), 1280, 720))
    det_416 = VehicleDetection("car", 0.9, _normalize_bbox((1248, 1040, 2496, 1664), 4160, 2080))
    assert evaluate_zones_occupancy([zone], [det_720p]) == evaluate_zones_occupancy(
        [zone], [det_416]
    )


def test_find_occupying_vehicle_bboxes_uses_default_strip_ratio_and_filters_persons() -> None:
    assert DEFAULT_STRIP_HEIGHT_RATIO == pytest.approx(0.35)
    slot_b_poly = ((0.5, 0.5), (1.0, 0.5), (1.0, 0.9), (0.5, 0.9))

    car_249 = VehicleDetection("car", 0.85, NormalizedBBox(0.1996, 0.4, 0.5996, 0.8))
    car_250 = VehicleDetection("car", 0.88, NormalizedBBox(0.20, 0.4, 0.60, 0.8))
    person_inside = VehicleDetection("person", 0.99, NormalizedBBox(0.60, 0.55, 0.80, 0.85))
    low_conf_bus = VehicleDetection("bus", 0.15, NormalizedBBox(0.60, 0.55, 0.90, 0.85))

    below = find_occupying_vehicle_bboxes(
        slot_b_poly,
        [car_249, person_inside],
        bottom_band_ratio=0.25,
    )
    assert below == ()

    at_threshold = find_occupying_vehicle_bboxes(
        slot_b_poly,
        [car_249, car_250, person_inside, low_conf_bus],
        bottom_band_ratio=0.25,
        min_confidence=0.25,
    )
    assert at_threshold == (car_250.bbox,)

    # Exact min_confidence equality boundary must be included (>= min_confidence).
    exact_conf_car = VehicleDetection("car", 0.25, NormalizedBBox(0.60, 0.55, 0.90, 0.85))
    assert filter_vehicle_detections([exact_conf_car], min_confidence=0.25) == (exact_conf_car,)


def test_straddling_two_vertically_stacked_slots_marks_both_occupied() -> None:
    top_slot = ZoneGeometry("v-top", ((0.15, 0.40), (0.65, 0.40), (0.65, 0.70), (0.15, 0.70)))
    bot_slot = ZoneGeometry("v-bot", ((0.15, 0.70), (0.65, 0.70), (0.65, 0.95), (0.15, 0.95)))

    # Bottom 35% of y=[0.45, 0.77] spans [0.658, 0.77]: 37.5% in v-top and 62.5% in v-bot.
    straddling_car = VehicleDetection("car", 0.90, NormalizedBBox(0.20, 0.45, 0.60, 0.77))
    obs = evaluate_zones_occupancy([top_slot, bot_slot], [straddling_car], bottom_band_ratio=0.25)

    assert obs["v-top"].occupied is True
    assert obs["v-top"].coverage_ratio == pytest.approx(0.375, abs=1e-6)
    assert obs["v-bot"].occupied is True
    assert obs["v-bot"].coverage_ratio == pytest.approx(0.625, abs=1e-6)


def test_slanted_horizontal_slots_straddle_and_clean_empty_neighbor() -> None:
    left_slot = ZoneGeometry("h-left", ((0.18, 0.50), (0.48, 0.50), (0.52, 0.85), (0.22, 0.85)))
    right_slot = ZoneGeometry("h-right", ((0.48, 0.50), (0.78, 0.50), (0.82, 0.85), (0.52, 0.85)))

    straddling = VehicleDetection("car", 0.89, NormalizedBBox(0.35, 0.52, 0.65, 0.82))
    obs_straddle = evaluate_zones_occupancy(
        [left_slot, right_slot], [straddling], bottom_band_ratio=0.25
    )
    assert obs_straddle["h-left"].occupied is True
    assert obs_straddle["h-right"].occupied is True

    neat_left = VehicleDetection("car", 0.92, NormalizedBBox(0.22, 0.52, 0.49, 0.82))
    obs_neat = evaluate_zones_occupancy(
        [left_slot, right_slot], [neat_left], bottom_band_ratio=0.25
    )
    assert obs_neat["h-left"].occupied is True
    assert obs_neat["h-right"].occupied is False
    assert obs_neat["h-right"].coverage_ratio == pytest.approx(0.0, abs=1e-6)


def test_validation_guards_and_touching_edge_rejection() -> None:
    from apps.cv_worker.spatial import clip_polygon_to_rect, polygon_area

    assert polygon_area(((0.1, 0.1), (0.2, 0.2))) == 0.0

    # NormalizedBBox validation guards and width property
    box = NormalizedBBox(0.1, 0.2, 0.6, 0.8)
    assert box.width == pytest.approx(0.5)
    for args in (
        (math.nan, 0.2, 0.6, 0.8),
        (-0.1, 0.2, 0.6, 0.8),
        (0.1, 0.2, 1.1, 0.8),
        (0.6, 0.2, 0.6, 0.8),
        (0.1, 0.8, 0.6, 0.8),
    ):
        with pytest.raises(ValueError):
            NormalizedBBox(*args)

    # VehicleDetection and ZoneGeometry validation guards
    with pytest.raises(ValueError):
        VehicleDetection("   ", 0.9, box)
    with pytest.raises(ValueError):
        VehicleDetection("car", math.inf, box)
    with pytest.raises(ValueError):
        VehicleDetection("car", 1.2, box)
    with pytest.raises(ValueError):
        ZoneGeometry("   ", ((0.1, 0.1), (0.5, 0.1), (0.5, 0.5)))

    # Ratio and confidence validation guards
    with pytest.raises(ValueError):
        filter_vehicle_detections([], min_confidence=-0.1)
    with pytest.raises(ValueError):
        compute_bottom_band_coverage(box, ((0.1, 0.1), (0.5, 0.1), (0.5, 0.5)), 0.0)
    with pytest.raises(ValueError):
        compute_bottom_band_coverage(box, ((0.1, 0.1), (0.5, 0.1), (0.5, 0.5)), math.nan)

    # Malformed vertices and non-adjacent edges touching at a vertex (figure-8 pinch / T-junction)
    for bad in (
        "not-a-polygon",
        [(0.1, 0.1, 0.2), (0.4, 0.1), (0.4, 0.4)],
        [(0.1, 0.1), (0.1, 0.1), (0.4, 0.1), (0.4, 0.4)],
        # Vertex touches non-adjacent horizontal edge (T-junction)
        [(0.1, 0.1), (0.9, 0.1), (0.9, 0.5), (0.5, 0.1), (0.1, 0.5)],
        # Non-adjacent vertex touches start of first edge
        [(0.5, 0.1), (0.9, 0.1), (0.9, 0.5), (0.1, 0.5), (0.1, 0.1), (0.5, 0.1)],
    ):
        with pytest.raises(ValueError):
            validate_normalized_polygon(bad)  # type: ignore[arg-type]

    # Axis-aligned polygon clipped against exact-matching vertical/horizontal rect edges
    clipped = clip_polygon_to_rect(
        ((0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6)),
        (0.2, 0.2, 0.6, 0.6),
    )
    assert len(clipped) == 4
    assert clip_polygon_to_rect(
        ((0.0, 0.0), (0.1, 0.0), (0.1, 0.1)),
        (0.5, 0.5, 0.8, 0.8),
    ) == ()
