"""Pydantic schemas for violations and evidence snapshots (FR-04)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

ViolationStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]
ViolationStatusTarget = Literal["ACKNOWLEDGED", "RESOLVED"]
TerminationReason = Literal["VEHICLE_LEFT", "CAMERA_OFFLINE"]
SnapshotStorageStatus = Literal["ACTIVE", "DELETED_TTL", "DELETED_QUOTA"]


class CursorPaginationMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int
    next_cursor: str | None
    has_more: bool


class SnapshotMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    captured_at: str
    anonymized: Literal[True]
    expires_at: str
    storage_status: SnapshotStorageStatus
    image_url: str | None
    deleted_at: str | None


class ViolationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    violation_id: str
    camera_id: str | None
    zone_id: str | None
    camera_name_snapshot: str
    zone_label_snapshot: str
    started_at: str
    detected_at: str
    ended_at: str | None
    termination_reason: TerminationReason | None
    duration_sec: int
    status: ViolationStatus
    acknowledged_at: str | None
    resolved_at: str | None
    snapshot: SnapshotMeta | None


class ViolationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ViolationResponse]
    pagination: CursorPaginationMeta


class ViolationStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ViolationStatusTarget
