"""Pydantic schemas for system health and camera status logs (FR-06, NFR-08)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from ..violations.schemas import CursorPaginationMeta

CameraConnectivity = Literal["ONLINE", "OFFLINE"]
WorkerStatus = Literal["READY", "NO_CAMERAS", "DEGRADED"]
ExecutionProviderOrNone = Literal["CUDA", "OPENVINO", "CPU", "NONE"]
CameraLogEventType = Literal[
    "CONNECTIVITY_CHANGE",
    "STREAM_ERROR",
    "WORKER_RESTART",
    "EOF_LOOP_RESET",
]


class CameraHealthItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: str
    name: str
    enabled: bool
    connectivity: CameraConnectivity
    fps: float
    inference_ms: float
    last_frame_at: str | None
    last_heartbeat_at: str | None
    last_error_message: str | None


class SystemHealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_status: WorkerStatus
    worker_pid: int | None
    worker_rss_mb: float | None
    execution_provider: ExecutionProviderOrNone
    snapshot_storage_used_mb: float
    snapshot_quota_mb: int
    config_version: int
    server_time: str
    cameras: list[CameraHealthItem]


class CameraStatusLogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    log_id: int
    camera_id: str | None
    event_type: CameraLogEventType
    previous_connectivity: CameraConnectivity | None
    new_connectivity: CameraConnectivity | None
    message: str
    occurred_at: str


class CameraStatusLogListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CameraStatusLogItem]
    pagination: CursorPaginationMeta
