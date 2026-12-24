"""Pydantic response schemas for monitoring and FR-05 read-only endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

CameraConnectivity = Literal["ONLINE", "OFFLINE"]
SlotStatus = Literal["EMPTY", "OCCUPIED", "UNKNOWN"]


class CameraOccupancySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: str
    lot_id: str
    camera_name: str
    enabled: bool
    connectivity: CameraConnectivity
    last_frame_at: str | None
    total_slots: int
    empty_slots: int
    occupied_slots: int
    unknown_slots: int
    updated_at: str | None


class LotOccupancySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_id: str
    lot_name: str
    active_cameras: int
    online_cameras: int
    total_slots: int
    empty_slots: int
    occupied_slots: int
    unknown_slots: int
    updated_at: str | None
    cameras: list[CameraOccupancySummary]


class SlotStatusDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: str
    camera_id: str
    label: str
    polygon: list[list[float]]
    status: SlotStatus
    confidence: float | None
    camera_connectivity: CameraConnectivity
    updated_at: str | None


class LotSlotsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_id: str
    updated_at: str | None
    items: list[SlotStatusDetail]


class CameraSlotsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: str
    lot_id: str
    camera_name: str
    connectivity: CameraConnectivity
    last_frame_at: str | None
    updated_at: str | None
    summary: CameraOccupancySummary
    items: list[SlotStatusDetail]
