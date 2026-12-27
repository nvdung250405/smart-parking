"""Strict Pydantic models matching docs/contracts/cv-pipeline.schema.json."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from ...core.time_utils import validate_utc_timestamp

UTC_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
NonEmptyStr = Annotated[str, Field(min_length=1, pattern=r"\S")]
UtcTimestamp = Annotated[
    str,
    Field(pattern=UTC_PATTERN),
    AfterValidator(validate_utc_timestamp),
]


def _finite_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Value must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("Value must be finite.")
    return num


FiniteNonNegativeFloat = Annotated[float, BeforeValidator(_finite_number), Field(ge=0.0)]
FiniteConfidence = Annotated[float, BeforeValidator(_finite_number), Field(ge=0.0, le=1.0)]
StrictIntGe0 = Annotated[int, Field(strict=True, ge=0)]
StrictIntGe1 = Annotated[int, Field(strict=True, ge=1)]


class CameraRuntimeMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fps: FiniteNonNegativeFloat
    inference_ms: FiniteNonNegativeFloat
    provider: Literal["CUDA", "OPENVINO", "CPU"]
    worker_rss_mb: FiniteNonNegativeFloat
    last_frame_at: UtcTimestamp | None


class AnonymizedSnapshotPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: NonEmptyStr
    captured_at: UtcTimestamp
    anonymized: Literal[True]
    mime_type: Literal["image/jpeg"]
    image_base64: Annotated[str, Field(min_length=1, max_length=700000)]


class SlotStateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: NonEmptyStr
    status: Literal["EMPTY", "OCCUPIED", "UNKNOWN"]
    confidence: FiniteConfidence | None
    updated_at: UtcTimestamp


class SlotStatesSyncEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["SLOT_STATES_SYNC"]
    occurred_at: UtcTimestamp
    slots: Annotated[list[SlotStateItem], Field(min_length=1)]


class ViolationOpenedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["VIOLATION_OPENED"]
    occurred_at: UtcTimestamp
    violation_id: NonEmptyStr
    zone_id: NonEmptyStr
    started_at: UtcTimestamp
    detected_at: UtcTimestamp
    duration_sec: StrictIntGe0
    snapshot: AnonymizedSnapshotPayload

    @model_validator(mode="after")
    def validate_timestamps(self) -> ViolationOpenedEvent:
        if self.detected_at < self.started_at:
            raise ValueError("detected_at must be greater than or equal to started_at.")
        return self


class ViolationUpdatedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["VIOLATION_UPDATED"]
    occurred_at: UtcTimestamp
    violation_id: NonEmptyStr
    zone_id: NonEmptyStr
    duration_sec: StrictIntGe0


class ViolationEndedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["VIOLATION_ENDED"]
    occurred_at: UtcTimestamp
    violation_id: NonEmptyStr
    zone_id: NonEmptyStr
    ended_at: UtcTimestamp
    termination_reason: Literal["VEHICLE_LEFT", "CAMERA_OFFLINE"]
    duration_sec: StrictIntGe0


class ConnectivityChangeEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["CONNECTIVITY_CHANGE"]
    occurred_at: UtcTimestamp
    previous_connectivity: Literal["ONLINE", "OFFLINE"] | None
    new_connectivity: Literal["ONLINE", "OFFLINE"]
    message: str


class StreamErrorEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["STREAM_ERROR"]
    occurred_at: UtcTimestamp
    error_code: NonEmptyStr
    message: str


class EofLoopResetEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: NonEmptyStr
    event_type: Literal["EOF_LOOP_RESET"]
    occurred_at: UtcTimestamp
    loop_count: StrictIntGe1
    message: str


WorkerDomainEvent = Annotated[
    SlotStatesSyncEvent
    | ViolationOpenedEvent
    | ViolationUpdatedEvent
    | ViolationEndedEvent
    | ConnectivityChangeEvent
    | StreamErrorEvent
    | EofLoopResetEvent,
    Field(discriminator="event_type"),
]


class WorkerEventBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    message_type: Literal["WORKER_EVENT_BATCH_REQUEST"]
    batch_id: NonEmptyStr
    worker_id: NonEmptyStr
    camera_id: NonEmptyStr
    sequence_no: StrictIntGe1
    sent_at: UtcTimestamp
    metrics: CameraRuntimeMetrics
    events: Annotated[list[WorkerDomainEvent], Field(max_length=100)]


class WorkerEventBatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    message_type: Literal["WORKER_EVENT_BATCH_RESPONSE"]
    batch_id: str
    accepted: Literal[True]
    config_version: int
    stream_needed: bool
    server_time: str


class WorkerRuntimeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    debounce_occupied_sec: int
    debounce_empty_sec: int
    grace_period_sec: int
    default_violation_threshold_sec: int
    camera_offline_timeout_sec: int
    bottom_band_ratio: float
    ttl_days: int
    worker_max_fps: float | None = None


class WorkerZoneConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: str
    label: str
    zone_type: Literal["PARKING_SLOT", "NO_PARKING"]
    polygon: list[list[float]]
    violation_threshold_sec: int | None

    @model_validator(mode="after")
    def validate_threshold(self) -> WorkerZoneConfig:
        if self.zone_type == "NO_PARKING":
            if self.violation_threshold_sec is None or self.violation_threshold_sec < 5:
                raise ValueError("NO_PARKING requires violation_threshold_sec >= 5.")
        elif self.violation_threshold_sec is not None:
            raise ValueError("PARKING_SLOT requires violation_threshold_sec to be null.")
        return self


class WorkerCameraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: str
    lot_id: str
    name: str
    source_type: Literal["RTSP", "VIDEO_FILE"]
    source_uri: str
    loop_enabled: bool
    enabled: bool
    zones: list[WorkerZoneConfig]


class WorkerConfigResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    message_type: Literal["WORKER_CONFIG_RESPONSE"]
    config_version: int
    generated_at: str
    settings: WorkerRuntimeSettings
    cameras: list[WorkerCameraConfig]
