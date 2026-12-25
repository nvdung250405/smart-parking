"""Pure deterministic zone state machine module (AI Sandwich core)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from .spatial import (
    ALLOWED_VEHICLE_LABELS,
    DEFAULT_STRIP_HEIGHT_RATIO,
    NormalizedPolygon,
    VehicleDetection,
    ZoneGeometry,
    ZoneOccupancyObservation,
    evaluate_zones_occupancy,
    validate_normalized_polygon,
)

SlotStatus = Literal["EMPTY", "OCCUPIED", "UNKNOWN"]
ZoneType = Literal["PARKING_SLOT", "NO_PARKING"]
TerminationReason = Literal["VEHICLE_LEFT", "CAMERA_OFFLINE"]

_EPS = 1e-9


def _is_finite_number(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


@dataclass(frozen=True)
class EngineSettings:
    """Validated timing and geometry thresholds driving CameraStateEngine."""

    debounce_occupied_sec: float = 5.0
    debounce_empty_sec: float = 3.0
    grace_period_sec: float = 5.0
    default_violation_threshold_sec: int = 60
    camera_offline_timeout_sec: float = 10.0
    bottom_band_ratio: float = 0.25

    def __post_init__(self) -> None:
        if not _is_finite_number(self.debounce_occupied_sec) or self.debounce_occupied_sec < 1:
            raise ValueError("debounce_occupied_sec must be >= 1.")
        if not _is_finite_number(self.debounce_empty_sec) or self.debounce_empty_sec < 1:
            raise ValueError("debounce_empty_sec must be >= 1.")
        if not _is_finite_number(self.grace_period_sec) or self.grace_period_sec < 0:
            raise ValueError("grace_period_sec must be >= 0.")
        if (
            isinstance(self.default_violation_threshold_sec, bool)
            or not isinstance(self.default_violation_threshold_sec, int)
            or self.default_violation_threshold_sec < 5
        ):
            raise ValueError("default_violation_threshold_sec must be an integer >= 5.")
        if (
            not _is_finite_number(self.camera_offline_timeout_sec)
            or self.camera_offline_timeout_sec < 5
        ):
            raise ValueError("camera_offline_timeout_sec must be >= 5.")
        if not _is_finite_number(self.bottom_band_ratio) or not (
            0.0 < float(self.bottom_band_ratio) <= 1.0
        ):
            raise ValueError("bottom_band_ratio must be in (0.0, 1.0].")


@dataclass(frozen=True)
class ZoneDefinition:
    """Zone configuration mirroring WorkerZoneConfig contract invariants."""

    zone_id: str
    label: str
    zone_type: ZoneType
    polygon: NormalizedPolygon
    violation_threshold_sec: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.zone_id, str) or not self.zone_id.strip():
            raise ValueError("zone_id must be a non-empty string.")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("label must be a non-empty string.")
        object.__setattr__(self, "polygon", validate_normalized_polygon(self.polygon))

        if self.zone_type == "NO_PARKING":
            if (
                isinstance(self.violation_threshold_sec, bool)
                or not isinstance(self.violation_threshold_sec, int)
                or self.violation_threshold_sec < 5
            ):
                raise ValueError("NO_PARKING zones require integer violation_threshold_sec >= 5.")
        elif self.zone_type == "PARKING_SLOT":
            if self.violation_threshold_sec is not None:
                raise ValueError("PARKING_SLOT zones require violation_threshold_sec to be None.")
        else:
            raise ValueError(f"Unsupported zone_type: {self.zone_type}")


@dataclass(frozen=True)
class SlotStateTransition:
    zone_id: str
    status: SlotStatus
    confidence: float | None
    updated_at: str


@dataclass(frozen=True)
class ViolationOpenedAction:
    violation_id: str
    zone_id: str
    started_at: str
    detected_at: str
    duration_sec: int


@dataclass(frozen=True)
class ViolationUpdatedAction:
    violation_id: str
    zone_id: str
    duration_sec: int
    occurred_at: str


@dataclass(frozen=True)
class ViolationEndedAction:
    violation_id: str
    zone_id: str
    ended_at: str
    termination_reason: TerminationReason
    duration_sec: int
    occurred_at: str


@dataclass(frozen=True)
class EngineStepResult:
    slot_transitions: tuple[SlotStateTransition, ...] = ()
    violations_opened: tuple[ViolationOpenedAction, ...] = ()
    violations_updated: tuple[ViolationUpdatedAction, ...] = ()
    violations_ended: tuple[ViolationEndedAction, ...] = ()


@dataclass
class _SlotRuntime:
    status: SlotStatus = "UNKNOWN"
    confidence: float | None = None
    candidate_status: SlotStatus | None = None
    candidate_since_mono: float | None = None


@dataclass
class _NoParkingRuntime:
    presence_started_mono: float | None = None
    presence_started_utc: str | None = None
    last_seen_mono: float | None = None
    last_seen_utc: str | None = None
    active_violation_id: str | None = None
    last_reported_duration_sec: int | None = None

    def reset(self) -> None:
        self.presence_started_mono = None
        self.presence_started_utc = None
        self.last_seen_mono = None
        self.last_seen_utc = None
        self.active_violation_id = None
        self.last_reported_duration_sec = None


def _floor_duration(start_mono: float, end_mono: float) -> int:
    return max(0, int(math.floor(max(0.0, end_mono - start_mono) + _EPS)))


class CameraStateEngine:
    """Deterministic zone-level state machine decoupled from tracker IDs."""

    def __init__(
        self,
        camera_id: str,
        settings: EngineSettings,
        zones: Sequence[ZoneDefinition],
        violation_id_factory: Callable[[], str] | None = None,
    ) -> None:
        if not isinstance(camera_id, str) or not camera_id.strip():
            raise ValueError("camera_id must be a non-empty string.")
        self.camera_id = camera_id
        self._settings = settings
        self._violation_seq = 0
        self._custom_id_factory = violation_id_factory
        self._zones: dict[str, ZoneDefinition] = {z.zone_id: z for z in zones}
        self._slot_states: dict[str, _SlotRuntime] = {
            z.zone_id: _SlotRuntime() for z in zones if z.zone_type == "PARKING_SLOT"
        }
        self._no_parking_states: dict[str, _NoParkingRuntime] = {
            z.zone_id: _NoParkingRuntime() for z in zones if z.zone_type == "NO_PARKING"
        }
        self._last_frame_mono: float | None = None
        self._last_frame_utc: str | None = None

    def _next_violation_id(self) -> str:
        if self._custom_id_factory is not None:
            return self._custom_id_factory()
        self._violation_seq += 1
        return f"vio-{self.camera_id}-{self._violation_seq:06d}"

    def _close_violation(
        self,
        zone_id: str,
        state: _NoParkingRuntime,
        ended_mono: float,
        ended_utc: str,
        reason: TerminationReason,
        occurred_at: str,
    ) -> ViolationEndedAction | None:
        if state.active_violation_id is None or state.presence_started_mono is None:
            state.reset()
            return None
        clamped_ended_utc = (
            max(state.presence_started_utc, ended_utc)
            if state.presence_started_utc is not None
            else ended_utc
        )
        action = ViolationEndedAction(
            violation_id=state.active_violation_id,
            zone_id=zone_id,
            ended_at=clamped_ended_utc,
            termination_reason=reason,
            duration_sec=_floor_duration(state.presence_started_mono, ended_mono),
            occurred_at=occurred_at,
        )
        state.reset()
        return action

    def process_observations(
        self,
        observations: Mapping[str, ZoneOccupancyObservation],
        now_mono: float,
        now_utc: str,
    ) -> EngineStepResult:
        """Advance slot debounce and NO_PARKING dwell/grace timers using explicit timestamps."""
        self._last_frame_mono = now_mono
        self._last_frame_utc = now_utc

        slot_transitions: list[SlotStateTransition] = []
        violations_opened: list[ViolationOpenedAction] = []
        violations_updated: list[ViolationUpdatedAction] = []
        violations_ended: list[ViolationEndedAction] = []

        for zone_id, zone in self._zones.items():
            obs = observations.get(zone_id)
            if obs is None:
                continue

            if zone.zone_type == "PARKING_SLOT":
                transition = self._step_parking_slot(zone_id, obs, now_mono, now_utc)
                if transition is not None:
                    slot_transitions.append(transition)
            else:
                opened, updated, ended = self._step_no_parking(zone, obs, now_mono, now_utc)
                if opened is not None:
                    violations_opened.append(opened)
                if updated is not None:
                    violations_updated.append(updated)
                if ended is not None:
                    violations_ended.append(ended)

        return EngineStepResult(
            slot_transitions=tuple(slot_transitions),
            violations_opened=tuple(violations_opened),
            violations_updated=tuple(violations_updated),
            violations_ended=tuple(violations_ended),
        )

    def _step_parking_slot(
        self,
        zone_id: str,
        obs: ZoneOccupancyObservation,
        now_mono: float,
        now_utc: str,
    ) -> SlotStateTransition | None:
        state = self._slot_states[zone_id]
        target: SlotStatus = "OCCUPIED" if obs.occupied else "EMPTY"

        if state.status == target:
            state.candidate_status = None
            state.candidate_since_mono = None
            if target == "OCCUPIED":
                state.confidence = obs.confidence
            return None

        if state.candidate_status != target:
            state.candidate_status = target
            state.candidate_since_mono = now_mono

        since = state.candidate_since_mono if state.candidate_since_mono is not None else now_mono
        elapsed = now_mono - since
        debounce = (
            self._settings.debounce_occupied_sec
            if target == "OCCUPIED"
            else self._settings.debounce_empty_sec
        )
        if elapsed + _EPS >= debounce:
            state.status = target
            state.confidence = obs.confidence if target == "OCCUPIED" else None
            state.candidate_status = None
            state.candidate_since_mono = None
            return SlotStateTransition(
                zone_id=zone_id,
                status=state.status,
                confidence=state.confidence,
                updated_at=now_utc,
            )
        return None

    def _step_no_parking(
        self,
        zone: ZoneDefinition,
        obs: ZoneOccupancyObservation,
        now_mono: float,
        now_utc: str,
    ) -> tuple[
        ViolationOpenedAction | None,
        ViolationUpdatedAction | None,
        ViolationEndedAction | None,
    ]:
        state = self._no_parking_states[zone.zone_id]
        threshold = (
            zone.violation_threshold_sec
            if zone.violation_threshold_sec is not None
            else self._settings.default_violation_threshold_sec
        )

        if obs.occupied:
            if state.presence_started_mono is None:
                state.presence_started_mono = now_mono
                state.presence_started_utc = now_utc
            state.last_seen_mono = now_mono
            state.last_seen_utc = now_utc

            dwell_sec = max(0.0, now_mono - state.presence_started_mono)
            duration_sec = int(math.floor(dwell_sec + _EPS))

            if state.active_violation_id is None and dwell_sec + _EPS >= threshold:
                violation_id = self._next_violation_id()
                state.active_violation_id = violation_id
                state.last_reported_duration_sec = duration_sec
                started_at = state.presence_started_utc or now_utc
                detected_at = max(started_at, now_utc)
                return (
                    ViolationOpenedAction(
                        violation_id=violation_id,
                        zone_id=zone.zone_id,
                        started_at=started_at,
                        detected_at=detected_at,
                        duration_sec=duration_sec,
                    ),
                    None,
                    None,
                )

            if state.active_violation_id is not None and duration_sec > (
                state.last_reported_duration_sec or 0
            ):
                state.last_reported_duration_sec = duration_sec
                return (
                    None,
                    ViolationUpdatedAction(
                        violation_id=state.active_violation_id,
                        zone_id=zone.zone_id,
                        duration_sec=duration_sec,
                        occurred_at=now_utc,
                    ),
                    None,
                )
            return (None, None, None)

        if state.presence_started_mono is None or state.last_seen_mono is None:
            return (None, None, None)

        absent_sec = max(0.0, now_mono - state.last_seen_mono)
        if absent_sec <= self._settings.grace_period_sec + _EPS:
            return (None, None, None)

        # End at last_seen_* so grace period is never added to violation duration_sec (BR-04).
        ended_utc = state.last_seen_utc or now_utc
        ended_action = self._close_violation(
            zone_id=zone.zone_id,
            state=state,
            ended_mono=state.last_seen_mono,
            ended_utc=ended_utc,
            reason="VEHICLE_LEFT",
            occurred_at=now_utc,
        )
        return (None, None, ended_action)

    def process_frame_detections(
        self,
        detections: Sequence[VehicleDetection],
        now_mono: float,
        now_utc: str,
        allowed_labels: frozenset[str] = ALLOWED_VEHICLE_LABELS,
        min_confidence: float = 0.0,
        strip_height_ratio: float = DEFAULT_STRIP_HEIGHT_RATIO,
    ) -> EngineStepResult:
        """Evaluate raw vehicle detections with spatial.py and advance the state machine."""
        geometries = tuple(
            ZoneGeometry(zone_id=zone.zone_id, polygon=zone.polygon)
            for zone in self._zones.values()
        )
        observations = evaluate_zones_occupancy(
            zones=geometries,
            detections=detections,
            bottom_band_ratio=self._settings.bottom_band_ratio,
            allowed_labels=allowed_labels,
            min_confidence=min_confidence,
            strip_height_ratio=strip_height_ratio,
        )
        return self.process_observations(observations, now_mono=now_mono, now_utc=now_utc)

    def handle_camera_offline(self, now_mono: float, now_utc: str) -> EngineStepResult:
        """Transition all slots to UNKNOWN and close open violations as CAMERA_OFFLINE (BR-05)."""
        slot_transitions: list[SlotStateTransition] = []
        for zone_id, state in self._slot_states.items():
            state.candidate_status = None
            state.candidate_since_mono = None
            if state.status != "UNKNOWN" or state.confidence is not None:
                state.status = "UNKNOWN"
                state.confidence = None
                slot_transitions.append(
                    SlotStateTransition(
                        zone_id=zone_id,
                        status="UNKNOWN",
                        confidence=None,
                        updated_at=now_utc,
                    )
                )

        violations_ended: list[ViolationEndedAction] = []
        for zone_id, np_state in self._no_parking_states.items():
            ended_utc = self._last_frame_utc or np_state.last_seen_utc or now_utc
            ended_mono = (
                self._last_frame_mono
                if self._last_frame_mono is not None
                else (np_state.last_seen_mono if np_state.last_seen_mono is not None else now_mono)
            )
            action = self._close_violation(
                zone_id=zone_id,
                state=np_state,
                ended_mono=ended_mono,
                ended_utc=ended_utc,
                reason="CAMERA_OFFLINE",
                occurred_at=now_utc,
            )
            if action is not None:
                violations_ended.append(action)

        return EngineStepResult(
            slot_transitions=tuple(slot_transitions),
            violations_ended=tuple(violations_ended),
        )

    def check_offline_timeout(self, now_mono: float, now_utc: str) -> EngineStepResult | None:
        """Trigger CAMERA_OFFLINE transition when elapsed silence exceeds configured timeout."""
        if self._last_frame_mono is None:
            return None
        if now_mono - self._last_frame_mono > self._settings.camera_offline_timeout_sec + _EPS:
            return self.handle_camera_offline(now_mono=now_mono, now_utc=now_utc)
        return None

    def handle_eof_loop_reset(self, now_mono: float, now_utc: str) -> EngineStepResult:
        """Reset all temporary timers across VIDEO_FILE EOF boundaries (FR-01)."""
        slot_transitions: list[SlotStateTransition] = []
        for zone_id, state in self._slot_states.items():
            state.candidate_status = None
            state.candidate_since_mono = None
            if state.status != "UNKNOWN" or state.confidence is not None:
                state.status = "UNKNOWN"
                state.confidence = None
                slot_transitions.append(
                    SlotStateTransition(
                        zone_id=zone_id,
                        status="UNKNOWN",
                        confidence=None,
                        updated_at=now_utc,
                    )
                )

        violations_ended: list[ViolationEndedAction] = []
        for zone_id, np_state in self._no_parking_states.items():
            ended_utc = np_state.last_seen_utc or self._last_frame_utc or now_utc
            ended_mono = (
                np_state.last_seen_mono
                if np_state.last_seen_mono is not None
                else (self._last_frame_mono if self._last_frame_mono is not None else now_mono)
            )
            action = self._close_violation(
                zone_id=zone_id,
                state=np_state,
                ended_mono=ended_mono,
                ended_utc=ended_utc,
                reason="VEHICLE_LEFT",
                occurred_at=now_utc,
            )
            if action is not None:
                violations_ended.append(action)

        self._last_frame_mono = now_mono
        self._last_frame_utc = now_utc
        return EngineStepResult(
            slot_transitions=tuple(slot_transitions),
            violations_ended=tuple(violations_ended),
        )

    def update_config(
        self,
        settings: EngineSettings,
        zones: Sequence[ZoneDefinition],
        now_mono: float,
        now_utc: str,
    ) -> EngineStepResult:
        """Apply updated runtime settings and zones while preserving unchanged zone states."""
        self._settings = settings
        new_zones = {z.zone_id: z for z in zones}
        slot_transitions: list[SlotStateTransition] = []
        violations_ended: list[ViolationEndedAction] = []

        for zone_id, old_zone in list(self._zones.items()):
            new_zone = new_zones.get(zone_id)
            if new_zone is None or new_zone.zone_type != old_zone.zone_type:
                if old_zone.zone_type == "NO_PARKING":
                    np_state = self._no_parking_states.pop(zone_id)
                    ended_utc = np_state.last_seen_utc or self._last_frame_utc or now_utc
                    ended_mono = (
                        np_state.last_seen_mono
                        if np_state.last_seen_mono is not None
                        else (
                            self._last_frame_mono if self._last_frame_mono is not None else now_mono
                        )
                    )
                    action = self._close_violation(
                        zone_id=zone_id,
                        state=np_state,
                        ended_mono=ended_mono,
                        ended_utc=ended_utc,
                        reason="VEHICLE_LEFT",
                        occurred_at=now_utc,
                    )
                    if action is not None:
                        violations_ended.append(action)
                else:
                    self._slot_states.pop(zone_id, None)
            elif new_zone.polygon != old_zone.polygon:
                if old_zone.zone_type == "PARKING_SLOT":
                    slot_state = self._slot_states[zone_id]
                    slot_state.candidate_status = None
                    slot_state.candidate_since_mono = None
                    if slot_state.status != "UNKNOWN" or slot_state.confidence is not None:
                        slot_state.status = "UNKNOWN"
                        slot_state.confidence = None
                        slot_transitions.append(
                            SlotStateTransition(
                                zone_id=zone_id,
                                status="UNKNOWN",
                                confidence=None,
                                updated_at=now_utc,
                            )
                        )
                else:
                    np_state = self._no_parking_states[zone_id]
                    ended_utc = np_state.last_seen_utc or self._last_frame_utc or now_utc
                    ended_mono = (
                        np_state.last_seen_mono
                        if np_state.last_seen_mono is not None
                        else (
                            self._last_frame_mono if self._last_frame_mono is not None else now_mono
                        )
                    )
                    action = self._close_violation(
                        zone_id=zone_id,
                        state=np_state,
                        ended_mono=ended_mono,
                        ended_utc=ended_utc,
                        reason="VEHICLE_LEFT",
                        occurred_at=now_utc,
                    )
                    if action is not None:
                        violations_ended.append(action)

        for zone_id, zone in new_zones.items():
            if zone.zone_type == "PARKING_SLOT":
                self._slot_states.setdefault(zone_id, _SlotRuntime())
            else:
                self._no_parking_states.setdefault(zone_id, _NoParkingRuntime())

        self._zones = new_zones
        return EngineStepResult(
            slot_transitions=tuple(slot_transitions),
            violations_ended=tuple(violations_ended),
        )

    def get_slot_statuses(self) -> dict[str, SlotStatus]:
        """Return a snapshot of current PARKING_SLOT statuses."""
        return {zone_id: state.status for zone_id, state in self._slot_states.items()}

    def get_active_violation_ids(self) -> dict[str, str]:
        """Return zone_id -> violation_id for currently open NO_PARKING violations."""
        return {
            zone_id: state.active_violation_id
            for zone_id, state in self._no_parking_states.items()
            if state.active_violation_id is not None
        }
