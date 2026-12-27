"""Property-based (invariant) tests for apps/cv_worker/state_engine.py."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from apps.cv_worker.spatial import ZoneOccupancyObservation
from apps.cv_worker.state_engine import (
    CameraStateEngine,
    EngineSettings,
    EngineStepResult,
    ZoneDefinition,
)

_HYPOTHESIS_SETTINGS = settings(max_examples=80, derandomize=True, deadline=None)
_BASE_UTC = datetime(2026, 12, 24, 3, 0, 0, tzinfo=UTC)

_POLY_SLOT = ((0.05, 0.1), (0.45, 0.1), (0.45, 0.45), (0.05, 0.45))
_POLY_SLOT_MOVED = ((0.08, 0.12), (0.48, 0.12), (0.48, 0.48), (0.08, 0.48))
_POLY_NP = ((0.55, 0.1), (0.95, 0.1), (0.95, 0.45), (0.55, 0.45))
_POLY_NP_MOVED = ((0.52, 0.15), (0.92, 0.15), (0.92, 0.5), (0.52, 0.5))


def _utc_from_offset(offset_sec: int) -> str:
    ts = _BASE_UTC + timedelta(seconds=offset_sec)
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_zones(*, moved: bool = False, threshold: int = 10) -> list[ZoneDefinition]:
    return [
        ZoneDefinition(
            zone_id="slot-1",
            label="A-01",
            zone_type="PARKING_SLOT",
            polygon=_POLY_SLOT_MOVED if moved else _POLY_SLOT,
            violation_threshold_sec=None,
        ),
        ZoneDefinition(
            zone_id="np-1",
            label="NP-01",
            zone_type="NO_PARKING",
            polygon=_POLY_NP_MOVED if moved else _POLY_NP,
            violation_threshold_sec=threshold,
        ),
    ]


def _make_obs(zone_id: str, occupied: bool) -> ZoneOccupancyObservation:
    return ZoneOccupancyObservation(
        zone_id=zone_id,
        occupied=occupied,
        coverage_ratio=0.75 if occupied else 0.0,
        confidence=0.9 if occupied else None,
    )


_STEP_ACTION_STRATEGY = st.one_of(
    st.tuples(
        st.just("obs"),
        st.floats(min_value=-1.5, max_value=12.0, allow_nan=False, allow_infinity=False),
        st.integers(min_value=-90, max_value=30),
        st.booleans(),
        st.booleans(),
    ),
    st.tuples(
        st.just("eof"),
        st.floats(min_value=0.1, max_value=5.0, allow_nan=False, allow_infinity=False),
        st.integers(min_value=-30, max_value=30),
    ),
    st.tuples(
        st.just("offline"),
        st.floats(min_value=0.5, max_value=15.0, allow_nan=False, allow_infinity=False),
        st.integers(min_value=-30, max_value=30),
        st.booleans(),
    ),
    st.tuples(
        st.just("config"),
        st.floats(min_value=0.1, max_value=5.0, allow_nan=False, allow_infinity=False),
        st.integers(min_value=-30, max_value=30),
        st.booleans(),
        st.integers(min_value=5, max_value=20),
    ),
)


def _apply_and_check_violation_invariants(
    result: EngineStepResult,
    open_violations: dict[str, tuple[str, str]],
    engine: CameraStateEngine,
) -> None:
    for opened in result.violations_opened:
        assert opened.zone_id not in open_violations, (
            f"BR-04 violated: duplicate VIOLATION_OPENED for zone {opened.zone_id}"
        )
        assert opened.duration_sec >= 0
        assert opened.detected_at >= opened.started_at
        open_violations[opened.zone_id] = (opened.violation_id, opened.started_at)

    for updated in result.violations_updated:
        assert updated.zone_id in open_violations
        active_id, _ = open_violations[updated.zone_id]
        assert updated.violation_id == active_id
        assert updated.duration_sec >= 0

    for ended in result.violations_ended:
        assert ended.zone_id in open_violations
        active_id, started_at = open_violations.pop(ended.zone_id)
        assert ended.violation_id == active_id
        assert ended.duration_sec >= 0
        assert ended.ended_at >= started_at

    assert engine.get_active_violation_ids() == {
        zone_id: vio_id for zone_id, (vio_id, _) in open_violations.items()
    }


@_HYPOTHESIS_SETTINGS
@given(actions=st.lists(_STEP_ACTION_STRATEGY, min_size=1, max_size=40))
def test_state_engine_random_action_sequence_preserves_br04_br05_fr01(
    actions: list[tuple[object, ...]],
) -> None:
    base_settings = EngineSettings(
        debounce_occupied_sec=3.0,
        debounce_empty_sec=2.0,
        grace_period_sec=2.0,
        default_violation_threshold_sec=10,
        camera_offline_timeout_sec=8.0,
        bottom_band_ratio=0.25,
    )
    engine = CameraStateEngine("cam-prop", base_settings, _make_zones(moved=False, threshold=10))
    open_violations: dict[str, tuple[str, str]] = {}

    now_mono = 100.0
    utc_offset = 1000

    for action in actions:
        kind = action[0]
        dt_mono = float(action[1])  # type: ignore[arg-type]
        dt_utc = int(action[2])  # type: ignore[arg-type]
        now_mono = max(0.0, now_mono + dt_mono)
        utc_offset += dt_utc
        now_utc = _utc_from_offset(utc_offset)

        if kind == "obs":
            slot_occ = bool(action[3])
            np_occ = bool(action[4])
            result = engine.process_observations(
                {
                    "slot-1": _make_obs("slot-1", slot_occ),
                    "np-1": _make_obs("np-1", np_occ),
                },
                now_mono=now_mono,
                now_utc=now_utc,
            )
            _apply_and_check_violation_invariants(result, open_violations, engine)

        elif kind == "eof":
            result = engine.handle_eof_loop_reset(now_mono=now_mono, now_utc=now_utc)
            _apply_and_check_violation_invariants(result, open_violations, engine)
            assert all(status == "UNKNOWN" for status in engine.get_slot_statuses().values())
            assert engine.get_active_violation_ids() == {}
            assert open_violations == {}

        elif kind == "offline":
            force_offline = bool(action[3])
            expected_open_before = set(open_violations.keys())
            if force_offline:
                offline_res: EngineStepResult | None = engine.handle_camera_offline(
                    now_mono=now_mono,
                    now_utc=now_utc,
                )
            else:
                offline_res = engine.check_offline_timeout(now_mono=now_mono, now_utc=now_utc)

            if offline_res is not None:
                _apply_and_check_violation_invariants(offline_res, open_violations, engine)
                # BR-05: all PARKING_SLOTs become UNKNOWN and open violations close CAMERA_OFFLINE.
                statuses = engine.get_slot_statuses()
                assert all(status == "UNKNOWN" for status in statuses.values())
                assert "EMPTY" not in statuses.values()
                assert engine.get_active_violation_ids() == {}
                assert {e.zone_id for e in offline_res.violations_ended} == expected_open_before
                assert all(
                    e.termination_reason == "CAMERA_OFFLINE" for e in offline_res.violations_ended
                )

        elif kind == "config":
            moved = bool(action[3])
            threshold = int(action[4])  # type: ignore[arg-type]
            new_settings = EngineSettings(
                debounce_occupied_sec=3.0,
                debounce_empty_sec=2.0,
                grace_period_sec=2.0,
                default_violation_threshold_sec=threshold,
                camera_offline_timeout_sec=8.0,
                bottom_band_ratio=0.25,
            )
            result = engine.update_config(
                new_settings,
                _make_zones(moved=moved, threshold=threshold),
                now_mono=now_mono,
                now_utc=now_utc,
            )
            _apply_and_check_violation_invariants(result, open_violations, engine)


@_HYPOTHESIS_SETTINGS
@given(
    threshold=st.integers(min_value=5, max_value=60),
    debounce_occ=st.floats(min_value=1.0, max_value=10.0, allow_nan=False),
    pre_frac=st.floats(min_value=0.1, max_value=0.95, allow_nan=False),
    post_frac=st.floats(min_value=0.1, max_value=0.95, allow_nan=False),
)
def test_eof_loop_reset_never_accumulates_dwell_or_debounce_across_boundary_fr01(
    threshold: int,
    debounce_occ: float,
    pre_frac: float,
    post_frac: float,
) -> None:
    cfg = EngineSettings(
        debounce_occupied_sec=debounce_occ,
        debounce_empty_sec=2.0,
        grace_period_sec=3.0,
        default_violation_threshold_sec=threshold,
        camera_offline_timeout_sec=10.0,
    )
    engine = CameraStateEngine("cam-eof", cfg, _make_zones(moved=False, threshold=threshold))

    pre_dwell = threshold * pre_frac
    post_dwell = threshold * post_frac
    pre_slot = debounce_occ * pre_frac
    post_slot = debounce_occ * post_frac

    # Accumulate partial dwell (< threshold) and partial slot debounce (< debounce_occ) before EOF.
    engine.process_observations(
        {"slot-1": _make_obs("slot-1", True), "np-1": _make_obs("np-1", True)},
        now_mono=0.0,
        now_utc=_utc_from_offset(0),
    )
    engine.process_observations(
        {"slot-1": _make_obs("slot-1", True), "np-1": _make_obs("np-1", True)},
        now_mono=min(pre_slot, pre_dwell),
        now_utc=_utc_from_offset(int(min(pre_slot, pre_dwell))),
    )
    engine.process_observations(
        {"np-1": _make_obs("np-1", True)},
        now_mono=pre_dwell,
        now_utc=_utc_from_offset(int(pre_dwell)),
    )
    assert engine.get_active_violation_ids() == {}

    eof_t = pre_dwell + 0.5
    engine.handle_eof_loop_reset(now_mono=eof_t, now_utc=_utc_from_offset(int(eof_t)))
    assert engine.get_slot_statuses() == {"slot-1": "UNKNOWN"}
    assert engine.get_active_violation_ids() == {}

    # Start a new loop: partial durations below thresholds must not carry over from prior loop.
    loop2_start = eof_t + 0.5
    engine.process_observations(
        {"slot-1": _make_obs("slot-1", True), "np-1": _make_obs("np-1", True)},
        now_mono=loop2_start,
        now_utc=_utc_from_offset(int(loop2_start)),
    )
    slot_check = engine.process_observations(
        {"slot-1": _make_obs("slot-1", True)},
        now_mono=loop2_start + post_slot,
        now_utc=_utc_from_offset(int(loop2_start + post_slot)),
    )
    assert slot_check.slot_transitions == ()

    np_check = engine.process_observations(
        {"np-1": _make_obs("np-1", True)},
        now_mono=loop2_start + post_dwell,
        now_utc=_utc_from_offset(int(loop2_start + post_dwell)),
    )
    assert np_check.violations_opened == ()
    assert engine.get_active_violation_ids() == {}
