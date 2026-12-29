"""Worker event serialization, queue bounding, and config-to-engine mapping helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import numpy as np

from .privacy import build_anonymized_snapshot_payload
from .spatial import (
    NormalizedBBox,
    VehicleDetection,
    find_occupying_vehicle_bboxes,
    validate_normalized_polygon,
)
from .state_engine import EngineSettings, EngineStepResult, ZoneDefinition

__all__ = ["MAX_BATCH_EVENTS", "MAX_PENDING_EVENTS", "utc_now_iso"]

MAX_BATCH_EVENTS = 100
MAX_PENDING_EVENTS = 500


def _cap_pending_events(
    events: list[dict[str, Any]],
    max_events: int = MAX_PENDING_EVENTS,
) -> list[dict[str, Any]]:
    """Bound queued events while evicting oldest VIOLATION_UPDATED heartbeats first."""
    if len(events) <= max_events:
        return list(events)
    excess = len(events) - max_events
    drop_indices: set[int] = set()
    for idx, event in enumerate(events):
        if excess <= 0:
            break
        if event.get("event_type") == "VIOLATION_UPDATED":
            drop_indices.add(idx)
            excess -= 1
    kept = [event for idx, event in enumerate(events) if idx not in drop_indices]
    if len(kept) > max_events:
        return kept[-max_events:]
    return kept


def utc_now_iso() -> str:
    """Return current UTC timestamp rounded to whole seconds with trailing 'Z'."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_event_id(prefix: str = "evt") -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def _build_engine_settings(raw: dict[str, Any]) -> EngineSettings:
    return EngineSettings(
        debounce_occupied_sec=float(raw["debounce_occupied_sec"]),
        debounce_empty_sec=float(raw["debounce_empty_sec"]),
        grace_period_sec=float(raw["grace_period_sec"]),
        default_violation_threshold_sec=int(raw["default_violation_threshold_sec"]),
        camera_offline_timeout_sec=float(raw["camera_offline_timeout_sec"]),
        bottom_band_ratio=float(raw["bottom_band_ratio"]),
    )


def _build_zone_definitions(raw_zones: list[dict[str, Any]]) -> list[ZoneDefinition]:
    zones: list[ZoneDefinition] = []
    for item in raw_zones:
        zones.append(
            ZoneDefinition(
                zone_id=str(item["zone_id"]),
                label=str(item["label"]),
                zone_type=item["zone_type"],
                polygon=validate_normalized_polygon(item["polygon"]),
                violation_threshold_sec=item["violation_threshold_sec"],
            )
        )
    return zones


def _step_result_to_events(
    result: EngineStepResult,
    *,
    now_utc: str,
    frame_bgr: np.ndarray | None = None,
    vehicles: Sequence[VehicleDetection] = (),
    persons: Sequence[NormalizedBBox] = (),
    zones_by_id: Mapping[str, ZoneDefinition] | None = None,
    bottom_band_ratio: float = 0.25,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if result.slot_transitions:
        events.append(
            {
                "event_id": _new_event_id("slt"),
                "event_type": "SLOT_STATES_SYNC",
                "occurred_at": now_utc,
                "slots": [
                    {
                        "zone_id": item.zone_id,
                        "status": item.status,
                        "confidence": item.confidence,
                        "updated_at": item.updated_at,
                    }
                    for item in result.slot_transitions
                ],
            }
        )

    for opened in result.violations_opened:
        if frame_bgr is None:
            continue
        snapshot_id = f"snp-{uuid4().hex[:12]}"
        zone = zones_by_id.get(opened.zone_id) if zones_by_id is not None else None
        violation_zone_polygon = zone.polygon if zone is not None else None
        violation_label = zone.label if zone is not None else None
        offending_bboxes: tuple[NormalizedBBox, ...] = ()
        if zone is not None and vehicles:
            offending_bboxes = find_occupying_vehicle_bboxes(
                zone.polygon,
                vehicles,
                bottom_band_ratio=bottom_band_ratio,
            )
        snapshot = build_anonymized_snapshot_payload(
            frame_bgr=frame_bgr,
            vehicles=vehicles,
            persons=persons,
            snapshot_id=snapshot_id,
            captured_at=now_utc,
            violation_zone_polygon=violation_zone_polygon,
            offending_bboxes=offending_bboxes,
            violation_label=violation_label,
        )
        events.append(
            {
                "event_id": _new_event_id("vio"),
                "event_type": "VIOLATION_OPENED",
                "occurred_at": now_utc,
                "violation_id": opened.violation_id,
                "zone_id": opened.zone_id,
                "started_at": opened.started_at,
                "detected_at": opened.detected_at,
                "duration_sec": opened.duration_sec,
                "snapshot": snapshot,
            }
        )

    for updated in result.violations_updated:
        events.append(
            {
                "event_id": _new_event_id("upd"),
                "event_type": "VIOLATION_UPDATED",
                "occurred_at": updated.occurred_at,
                "violation_id": updated.violation_id,
                "zone_id": updated.zone_id,
                "duration_sec": updated.duration_sec,
            }
        )

    for ended in result.violations_ended:
        events.append(
            {
                "event_id": _new_event_id("end"),
                "event_type": "VIOLATION_ENDED",
                "occurred_at": ended.occurred_at,
                "violation_id": ended.violation_id,
                "zone_id": ended.zone_id,
                "ended_at": ended.ended_at,
                "termination_reason": ended.termination_reason,
                "duration_sec": ended.duration_sec,
            }
        )

    return events
