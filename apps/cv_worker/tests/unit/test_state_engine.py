"""Pure deterministic unit tests for apps/cv_worker/state_engine.py (Slice 3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from apps.cv_worker.spatial import NormalizedBBox, VehicleDetection, ZoneOccupancyObservation
from apps.cv_worker.state_engine import (
    CameraStateEngine,
    EngineSettings,
    EngineStepResult,
    ZoneDefinition,
)

BASE_UTC = datetime(2026, 12, 24, 3, 0, 0, tzinfo=UTC)


def _utc_at(seconds: float) -> str:
    ts = BASE_UTC + timedelta(seconds=int(seconds))
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def _obs(zone_id: str, occupied: bool, confidence: float | None = 0.9) -> ZoneOccupancyObservation:
    return ZoneOccupancyObservation(
        zone_id=zone_id,
        occupied=occupied,
        coverage_ratio=0.8 if occupied else 0.0,
        confidence=confidence if occupied else None,
    )


def _step(
    engine: CameraStateEngine,
    t: float,
    **zone_states: bool | tuple[bool, float],
) -> EngineStepResult:
    observations: dict[str, ZoneOccupancyObservation] = {}
    for key, value in zone_states.items():
        zone_id = key.replace("_", "-")
        if isinstance(value, tuple):
            observations[zone_id] = _obs(zone_id, value[0], value[1])
        else:
            observations[zone_id] = _obs(zone_id, value)
    return engine.process_observations(observations, now_mono=t, now_utc=_utc_at(t))


def _default_zones() -> list[ZoneDefinition]:
    return [
        ZoneDefinition(
            zone_id="slot-1",
            label="A-01",
            zone_type="PARKING_SLOT",
            polygon=((0.0, 0.5), (0.5, 0.5), (0.5, 0.9), (0.0, 0.9)),
            violation_threshold_sec=None,
        ),
        ZoneDefinition(
            zone_id="slot-2",
            label="A-02",
            zone_type="PARKING_SLOT",
            polygon=((0.5, 0.5), (1.0, 0.5), (1.0, 0.9), (0.5, 0.9)),
            violation_threshold_sec=None,
        ),
        ZoneDefinition(
            zone_id="np-1",
            label="NoPark-1",
            zone_type="NO_PARKING",
            polygon=((0.1, 0.1), (0.4, 0.1), (0.4, 0.4), (0.1, 0.4)),
            violation_threshold_sec=60,
        ),
    ]


def test_determinism_produces_identical_outputs() -> None:
    def _run_scenario() -> list[EngineStepResult]:
        engine = CameraStateEngine("cam-1", EngineSettings(), _default_zones())
        steps = [(0.0, True), (5.0, True), (60.0, True), (65.1, False)]
        return [_step(engine, t, slot_1=occ, np_1=occ) for t, occ in steps]

    assert _run_scenario() == _run_scenario()


def test_parking_slot_debounce_br03() -> None:
    engine = CameraStateEngine("cam-1", EngineSettings(), _default_zones()[:1])
    assert engine.get_slot_statuses() == {"slot-1": "UNKNOWN"}

    assert _step(engine, 0.0, slot_1=True).slot_transitions == ()
    assert _step(engine, 4.9, slot_1=True).slot_transitions == ()
    assert engine.get_slot_statuses() == {"slot-1": "UNKNOWN"}

    step_occ = _step(engine, 5.0, slot_1=(True, 0.93))
    assert len(step_occ.slot_transitions) == 1
    assert step_occ.slot_transitions[0].status == "OCCUPIED"
    assert step_occ.slot_transitions[0].confidence == 0.93

    # Brief 1.5s dropout resets the EMPTY countdown.
    assert _step(engine, 10.0, slot_1=False).slot_transitions == ()
    assert _step(engine, 11.5, slot_1=False).slot_transitions == ()
    assert _step(engine, 12.0, slot_1=True).slot_transitions == ()
    assert engine.get_slot_statuses() == {"slot-1": "OCCUPIED"}

    # Full 3.0s empty debounce transitions to EMPTY at t=23.0 (not t=22.9).
    assert _step(engine, 20.0, slot_1=False).slot_transitions == ()
    assert _step(engine, 22.9, slot_1=False).slot_transitions == ()
    step_empty = _step(engine, 23.0, slot_1=False)
    assert len(step_empty.slot_transitions) == 1
    assert step_empty.slot_transitions[0].status == "EMPTY"
    assert step_empty.slot_transitions[0].confidence is None

    # Passing vehicle lasting 4.9s from EMPTY never flips to OCCUPIED.
    assert _step(engine, 30.0, slot_1=True).slot_transitions == ()
    assert _step(engine, 34.9, slot_1=True).slot_transitions == ()
    assert _step(engine, 35.0, slot_1=False).slot_transitions == ()
    assert engine.get_slot_statuses() == {"slot-1": "EMPTY"}


def test_no_parking_threshold_updates_and_grace_period_br04() -> None:
    engine = CameraStateEngine("cam-1", EngineSettings(), [_default_zones()[2]])

    # Brief occlusion <= 5.0s before T=60s preserves the dwell timer.
    assert _step(engine, 0.0, np_1=True).violations_opened == ()
    assert _step(engine, 30.0, np_1=True).violations_opened == ()
    assert _step(engine, 34.9, np_1=False).violations_opened == ()
    assert _step(engine, 35.0, np_1=True).violations_opened == ()
    assert _step(engine, 59.9, np_1=True).violations_opened == ()

    opened_step = _step(engine, 60.0, np_1=True)
    assert len(opened_step.violations_opened) == 1
    opened = opened_step.violations_opened[0]
    assert opened.started_at == _utc_at(0)
    assert opened.detected_at == _utc_at(60)
    assert opened.duration_sec == 60

    # Continuing presence emits update without duplicate open.
    updated_step = _step(engine, 75.0, np_1=True)
    assert updated_step.violations_opened == ()
    assert len(updated_step.violations_updated) == 1
    assert updated_step.violations_updated[0].violation_id == opened.violation_id
    assert updated_step.violations_updated[0].duration_sec == 75

    # Last seen at t=80.0; still open at 84.9 and 85.0; ends at 85.1 with duration=80.
    _step(engine, 80.0, np_1=True)
    assert _step(engine, 84.9, np_1=False).violations_ended == ()
    assert _step(engine, 85.0, np_1=False).violations_ended == ()
    ended_step = _step(engine, 85.1, np_1=False)
    assert len(ended_step.violations_ended) == 1
    ended = ended_step.violations_ended[0]
    assert ended.violation_id == opened.violation_id
    assert ended.termination_reason == "VEHICLE_LEFT"
    assert ended.ended_at == _utc_at(80)
    assert ended.duration_sec == 80
    assert engine.get_active_violation_ids() == {}


def test_no_parking_occlusion_over_grace_before_threshold_resets_timer() -> None:
    engine = CameraStateEngine("cam-1", EngineSettings(), [_default_zones()[2]])

    _step(engine, 0.0, np_1=True)
    _step(engine, 30.0, np_1=True)
    _step(engine, 35.1, np_1=False)
    _step(engine, 40.0, np_1=True)
    assert _step(engine, 65.0, np_1=True).violations_opened == ()


def test_camera_offline_timeout_sets_unknown_and_closes_violation_br05() -> None:
    engine = CameraStateEngine("cam-1", EngineSettings(), _default_zones())

    for t in (0.0, 5.0, 60.0, 72.0):
        _step(engine, t, slot_1=True, slot_2=False, np_1=True)

    assert engine.check_offline_timeout(82.0, _utc_at(82)) is None
    offline = engine.check_offline_timeout(82.1, _utc_at(82))
    assert offline is not None
    assert engine.get_slot_statuses() == {"slot-1": "UNKNOWN", "slot-2": "UNKNOWN"}
    assert len(offline.violations_ended) == 1
    ended = offline.violations_ended[0]
    assert ended.termination_reason == "CAMERA_OFFLINE"
    assert ended.ended_at == _utc_at(72)
    assert ended.duration_sec == 72


def test_eof_loop_reset_prevents_cross_loop_accumulation_fr01() -> None:
    zones = [_default_zones()[0], _default_zones()[2]]
    engine = CameraStateEngine("cam-1", EngineSettings(), zones)

    _step(engine, 0.0, slot_1=True, np_1=True)
    _step(engine, 40.0, slot_1=True, np_1=True)
    _step(engine, 44.0, slot_1=False)

    reset_step = engine.handle_eof_loop_reset(45.0, _utc_at(45))
    assert any(t.zone_id == "slot-1" and t.status == "UNKNOWN" for t in reset_step.slot_transitions)

    # New loop runs 25s (< 60s) and 1s slot debounce (< 5s): must NOT accumulate from prior loop.
    _step(engine, 46.0, slot_1=True, np_1=True)
    assert _step(engine, 71.0, slot_1=True, np_1=True).violations_opened == ()

    open_step = _step(engine, 106.0, np_1=True)
    assert len(open_step.violations_opened) == 1
    eof_close = engine.handle_eof_loop_reset(110.0, _utc_at(110))
    assert len(eof_close.violations_ended) == 1
    assert eof_close.violations_ended[0].ended_at == _utc_at(106)
    assert engine.get_active_violation_ids() == {}


def test_process_frame_detections_integrates_spatial_and_state_engine() -> None:
    engine = CameraStateEngine("cam-1", EngineSettings(), _default_zones()[:2])
    # Car straddles slot-1 (75%) and slot-2 (25%); person must be ignored.
    dets = [
        VehicleDetection("car", 0.91, NormalizedBBox(0.20, 0.4, 0.60, 0.8)),
        VehicleDetection("person", 0.99, NormalizedBBox(0.05, 0.4, 0.15, 0.8)),
    ]
    assert engine.process_frame_detections(dets, 0.0, _utc_at(0)).slot_transitions == ()
    step = engine.process_frame_detections(dets, 5.0, _utc_at(5))
    assert {t.zone_id: t.status for t in step.slot_transitions} == {
        "slot-1": "OCCUPIED",
        "slot-2": "OCCUPIED",
    }
    assert engine.get_slot_statuses() == {"slot-1": "OCCUPIED", "slot-2": "OCCUPIED"}


def test_eof_loop_reset_followed_by_stall_still_triggers_offline_timeout() -> None:
    engine = CameraStateEngine("cam-1", EngineSettings(), _default_zones()[:1])
    _step(engine, 0.0, slot_1=True)
    _step(engine, 5.0, slot_1=True)

    engine.handle_eof_loop_reset(10.0, _utc_at(10))

    assert engine.check_offline_timeout(20.0, _utc_at(20)) is None
    offline = engine.check_offline_timeout(20.1, _utc_at(20))
    assert offline is not None


def test_backward_ntp_clock_jump_clamps_violation_timestamps_monotonically() -> None:
    zone = _default_zones()[2]
    engine = CameraStateEngine("cam-1", EngineSettings(), [zone])

    started_utc = "2026-12-24T03:05:00Z"
    jumped_back_open_utc = "2026-12-24T03:04:00Z"
    jumped_back_last_seen_utc = "2026-12-24T03:03:30Z"
    jumped_back_end_utc = "2026-12-24T03:03:40Z"

    engine.process_observations({"np-1": _obs("np-1", True)}, now_mono=0.0, now_utc=started_utc)
    opened_step = engine.process_observations(
        {"np-1": _obs("np-1", True)},
        now_mono=60.0,
        now_utc=jumped_back_open_utc,
    )
    assert len(opened_step.violations_opened) == 1
    opened = opened_step.violations_opened[0]
    assert opened.started_at == started_utc
    assert opened.detected_at >= opened.started_at
    assert opened.detected_at == started_utc

    engine.process_observations(
        {"np-1": _obs("np-1", True)},
        now_mono=70.0,
        now_utc=jumped_back_last_seen_utc,
    )
    ended_step = engine.process_observations(
        {"np-1": _obs("np-1", False)},
        now_mono=76.0,
        now_utc=jumped_back_end_utc,
    )
    assert len(ended_step.violations_ended) == 1
    ended = ended_step.violations_ended[0]
    assert ended.ended_at >= opened.started_at
    assert ended.ended_at == started_utc

    engine.process_observations({"np-1": _obs("np-1", True)}, now_mono=100.0, now_utc=started_utc)
    opened2 = engine.process_observations(
        {"np-1": _obs("np-1", True)},
        now_mono=160.0,
        now_utc=jumped_back_open_utc,
    ).violations_opened[0]
    offline = engine.check_offline_timeout(175.0, jumped_back_end_utc)
    assert offline is not None
    assert len(offline.violations_ended) == 1
    assert offline.violations_ended[0].ended_at >= opened2.started_at


def test_update_config_closes_deleted_no_parking_and_preserves_unchanged_zones() -> None:
    zones = _default_zones()
    engine = CameraStateEngine("cam-1", EngineSettings(), zones)

    _step(engine, 0.0, slot_1=True, slot_2=False, np_1=True)
    _step(engine, 5.0, slot_1=True, slot_2=False, np_1=True)
    opened = _step(engine, 60.0, slot_1=True, slot_2=False, np_1=True).violations_opened[0]
    assert engine.get_slot_statuses() == {"slot-1": "OCCUPIED", "slot-2": "EMPTY"}
    assert engine.get_active_violation_ids() == {"np-1": opened.violation_id}

    update_result = engine.update_config(
        EngineSettings(),
        zones[:2],
        now_mono=65.0,
        now_utc=_utc_at(65),
    )
    assert update_result.slot_transitions == ()
    assert len(update_result.violations_ended) == 1
    ended = update_result.violations_ended[0]
    assert ended.violation_id == opened.violation_id
    assert ended.termination_reason == "VEHICLE_LEFT"
    assert ended.ended_at == _utc_at(60)
    assert engine.get_slot_statuses() == {"slot-1": "OCCUPIED", "slot-2": "EMPTY"}
    assert engine.get_active_violation_ids() == {}


def test_update_config_polygon_change_resets_slot_and_closes_no_parking() -> None:
    zones = _default_zones()
    engine = CameraStateEngine("cam-1", EngineSettings(), zones)

    _step(engine, 0.0, slot_1=True, slot_2=False, np_1=True)
    _step(engine, 5.0, slot_1=True, slot_2=False, np_1=True)
    opened = _step(engine, 60.0, slot_1=True, slot_2=False, np_1=True).violations_opened[0]

    moved_slot_1 = ZoneDefinition(
        zone_id="slot-1",
        label="A-01",
        zone_type="PARKING_SLOT",
        polygon=((0.05, 0.55), (0.45, 0.55), (0.45, 0.85), (0.05, 0.85)),
        violation_threshold_sec=None,
    )
    moved_np_1 = ZoneDefinition(
        zone_id="np-1",
        label="NoPark-1",
        zone_type="NO_PARKING",
        polygon=((0.15, 0.15), (0.45, 0.15), (0.45, 0.45), (0.15, 0.45)),
        violation_threshold_sec=30,
    )

    update_result = engine.update_config(
        EngineSettings(),
        [moved_slot_1, zones[1], moved_np_1],
        now_mono=65.0,
        now_utc=_utc_at(65),
    )
    assert len(update_result.slot_transitions) == 1
    assert update_result.slot_transitions[0].zone_id == "slot-1"
    assert update_result.slot_transitions[0].status == "UNKNOWN"
    assert update_result.slot_transitions[0].confidence is None
    assert len(update_result.violations_ended) == 1
    assert update_result.violations_ended[0].violation_id == opened.violation_id
    assert update_result.violations_ended[0].termination_reason == "VEHICLE_LEFT"
    assert engine.get_slot_statuses() == {"slot-1": "UNKNOWN", "slot-2": "EMPTY"}
    assert engine.get_active_violation_ids() == {}

    # New threshold (30s) starts fresh from t=70.0 after polygon move.
    _step(engine, 70.0, np_1=True)
    assert _step(engine, 99.0, np_1=True).violations_opened == ()
    reopened = _step(engine, 100.0, np_1=True).violations_opened
    assert len(reopened) == 1
    assert reopened[0].duration_sec == 30


def test_update_config_polygon_change_resets_pre_threshold_dwell_and_candidate_debounce() -> None:
    zones = [_default_zones()[0], _default_zones()[2]]
    engine = CameraStateEngine("cam-1", EngineSettings(), zones)

    # Accumulate 4s of OCCUPIED debounce (< 5s) and 40s of NO_PARKING dwell (< 60s).
    _step(engine, 0.0, slot_1=True, np_1=True)
    _step(engine, 4.0, slot_1=True, np_1=True)
    _step(engine, 40.0, np_1=True)
    assert engine.get_slot_statuses() == {"slot-1": "UNKNOWN"}

    moved_zones = [
        ZoneDefinition(
            zone_id="slot-1",
            label="A-01",
            zone_type="PARKING_SLOT",
            polygon=((0.05, 0.55), (0.45, 0.55), (0.45, 0.85), (0.05, 0.85)),
            violation_threshold_sec=None,
        ),
        ZoneDefinition(
            zone_id="np-1",
            label="NoPark-1",
            zone_type="NO_PARKING",
            polygon=((0.15, 0.15), (0.45, 0.15), (0.45, 0.45), (0.15, 0.45)),
            violation_threshold_sec=60,
        ),
    ]
    res = engine.update_config(EngineSettings(), moved_zones, now_mono=41.0, now_utc=_utc_at(41))
    assert res.slot_transitions == ()
    assert res.violations_ended == ()

    # Timers were cleared: 3s later slot still UNKNOWN and 25s later NO_PARKING not opened.
    _step(engine, 42.0, slot_1=True, np_1=True)
    assert _step(engine, 45.0, slot_1=True, np_1=True).slot_transitions == ()
    assert _step(engine, 67.0, slot_1=True, np_1=True).violations_opened == ()
