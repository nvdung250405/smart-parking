"""Pydantic request and response schemas for system_settings (FR-06)."""

from __future__ import annotations

import math
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _validate_finite_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Value must be a finite number.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError("Value must be finite.")
    return numeric


def _validate_worker_max_fps(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("worker_max_fps must be null, 0, or a finite number in [0.5, 30.0].")
    numeric = float(value)
    if not math.isfinite(numeric) or not (numeric == 0.0 or 0.5 <= numeric <= 30.0):
        raise ValueError("worker_max_fps must be null, 0, or a finite number in [0.5, 30.0].")
    return 0.0 if numeric == 0.0 else numeric


StrictFiniteRatio = Annotated[
    float,
    BeforeValidator(_validate_finite_number),
    Field(gt=0.0, le=1.0),
]

StrictWorkerMaxFps = Annotated[
    float | None,
    BeforeValidator(_validate_worker_max_fps),
]


class SystemSettingsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ttl_days: int
    debounce_occupied_sec: int
    debounce_empty_sec: int
    grace_period_sec: int
    default_violation_threshold_sec: int
    camera_offline_timeout_sec: int
    bottom_band_ratio: float
    snapshot_quota_mb: int
    worker_max_fps: float | None
    config_version: int
    lan_readonly_enabled: bool
    updated_at: str


class SystemSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ttl_days: Annotated[int, Field(strict=True, ge=7, le=30)] | None = None
    debounce_occupied_sec: Annotated[int, Field(strict=True, ge=1)] | None = None
    debounce_empty_sec: Annotated[int, Field(strict=True, ge=1)] | None = None
    grace_period_sec: Annotated[int, Field(strict=True, ge=0)] | None = None
    default_violation_threshold_sec: Annotated[int, Field(strict=True, ge=5)] | None = None
    camera_offline_timeout_sec: Annotated[int, Field(strict=True, ge=5)] | None = None
    bottom_band_ratio: StrictFiniteRatio | None = None
    snapshot_quota_mb: Annotated[int, Field(strict=True, ge=50)] | None = None
    worker_max_fps: StrictWorkerMaxFps = None
    lan_readonly_enabled: Annotated[bool, Field(strict=True)] | None = None

    @model_validator(mode="after")
    def validate_patch_payload(self) -> SystemSettingsUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")
        for field_name in self.model_fields_set:
            if field_name == "worker_max_fps":
                continue
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self
