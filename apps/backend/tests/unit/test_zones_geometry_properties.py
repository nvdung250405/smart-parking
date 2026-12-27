"""Property-based (invariant) tests for apps/backend/domains/zones/geometry.py."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.backend.core.errors import AppError
from apps.backend.domains.zones.geometry import (
    MAX_POLYGON_VERTICES,
    validate_normalized_polygon,
)

_HYPOTHESIS_SETTINGS = settings(max_examples=80, derandomize=True, deadline=None)


@st.composite
def valid_convex_polygon_strategy(
    draw: st.DrawFn,
    *,
    min_vertices: int = 3,
    max_vertices: int = 12,
) -> list[list[float]]:
    """Generate a guaranteed simple convex polygon strictly inside [0.01, 0.99]."""
    cx = draw(st.floats(min_value=0.12, max_value=0.88, allow_nan=False))
    cy = draw(st.floats(min_value=0.12, max_value=0.88, allow_nan=False))
    max_r = min(cx - 0.01, 0.99 - cx, cy - 0.01, 0.99 - cy)
    radius = draw(st.floats(min_value=0.05, max_value=max(0.05, max_r), allow_nan=False))
    num_vertices = draw(st.integers(min_value=min_vertices, max_value=max_vertices))
    base_angle = draw(st.floats(min_value=0.0, max_value=2.0 * math.pi, allow_nan=False))
    step = (2.0 * math.pi) / num_vertices
    jitter_max = step * 0.2

    points: list[list[float]] = []
    for idx in range(num_vertices):
        jitter = draw(st.floats(min_value=-jitter_max, max_value=jitter_max, allow_nan=False))
        angle = base_angle + idx * step + jitter
        px = min(0.99, max(0.01, cx + radius * math.cos(angle)))
        py = min(0.99, max(0.01, cy + radius * math.sin(angle)))
        points.append([px, py])
    return points


@_HYPOTHESIS_SETTINGS
@given(
    polygon=valid_convex_polygon_strategy(),
    rotation=st.integers(min_value=0, max_value=20),
)
def test_convex_polygon_valid_and_invariant_under_reversal_and_rotation(
    polygon: list[list[float]],
    rotation: int,
) -> None:
    validated = validate_normalized_polygon(polygon)
    assert len(validated) == len(polygon)

    # Reversing vertex order (CW <-> CCW) preserves validity.
    reversed_poly = list(reversed(polygon))
    validated_rev = validate_normalized_polygon(reversed_poly)
    assert validated_rev == list(reversed(validated))

    # Cyclic rotation of vertex indices preserves validity.
    shift = rotation % len(polygon)
    rotated_poly = polygon[shift:] + polygon[:shift]
    validated_rot = validate_normalized_polygon(rotated_poly)
    assert validated_rot == validated[shift:] + validated[:shift]


@_HYPOTHESIS_SETTINGS
@given(
    polygon=valid_convex_polygon_strategy(min_vertices=3, max_vertices=6),
    bad_idx=st.integers(min_value=0, max_value=5),
    coord_axis=st.sampled_from((0, 1)),
    out_of_range=st.one_of(
        st.floats(min_value=-10.0, max_value=-1e-4, allow_nan=False),
        st.floats(min_value=1.0 + 1e-4, max_value=10.0, allow_nan=False),
    ),
)
def test_out_of_bounds_coordinates_always_rejected(
    polygon: list[list[float]],
    bad_idx: int,
    coord_axis: int,
    out_of_range: float,
) -> None:
    corrupted = [list(pt) for pt in polygon]
    target = bad_idx % len(corrupted)
    corrupted[target][coord_axis] = out_of_range

    with pytest.raises(AppError) as exc:
        validate_normalized_polygon(corrupted)
    assert exc.value.status_code == 422
    assert exc.value.error_code == "INVALID_POLYGON"


@_HYPOTHESIS_SETTINGS
@given(
    vertices=st.lists(
        st.lists(
            st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
            min_size=2,
            max_size=2,
        ),
        min_size=0,
        max_size=2,
    )
)
def test_fewer_than_three_vertices_always_rejected(vertices: list[list[float]]) -> None:
    with pytest.raises(AppError) as exc:
        validate_normalized_polygon(vertices)
    assert exc.value.status_code == 422
    assert exc.value.error_code == "INVALID_POLYGON"


@_HYPOTHESIS_SETTINGS
@given(quad=valid_convex_polygon_strategy(min_vertices=4, max_vertices=4))
def test_self_intersecting_figure_eight_quad_always_rejected(quad: list[list[float]]) -> None:
    # Swapping vertices 1 and 2 of any convex quad creates a self-intersecting bowtie (figure-8).
    bowtie = [quad[0], quad[2], quad[1], quad[3]]
    with pytest.raises(AppError) as exc:
        validate_normalized_polygon(bowtie)
    assert exc.value.status_code == 422
    assert exc.value.error_code == "INVALID_POLYGON"


@_HYPOTHESIS_SETTINGS
@given(
    excess=st.integers(min_value=1, max_value=8),
)
def test_exceeding_max_polygon_vertices_always_rejected(excess: int) -> None:
    count = MAX_POLYGON_VERTICES + excess
    poly = [
        [
            0.5 + 0.3 * math.cos(2.0 * math.pi * i / count),
            0.5 + 0.3 * math.sin(2.0 * math.pi * i / count),
        ]
        for i in range(count)
    ]
    with pytest.raises(AppError) as exc:
        validate_normalized_polygon(poly)
    assert exc.value.status_code == 422
    assert exc.value.error_code == "INVALID_POLYGON"
