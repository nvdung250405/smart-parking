"""Pydantic request and response schemas for the zones domain."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ZoneType = Literal["PARKING_SLOT", "NO_PARKING"]
ZoneLabelStr = Annotated[str, Field(min_length=1, max_length=64, pattern=r"\S")]


class ZoneCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: ZoneLabelStr
    zone_type: ZoneType
    polygon: Any
    violation_threshold_sec: Any


class ZoneUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: ZoneLabelStr | None = None
    polygon: Any = None
    violation_threshold_sec: Any = None

    @model_validator(mode="after")
    def validate_patch_payload(self) -> ZoneUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")
        if "label" in self.model_fields_set and self.label is None:
            raise ValueError("label cannot be null.")
        return self


class ZoneResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: str
    camera_id: str
    label: str
    zone_type: ZoneType
    polygon: list[list[float]]
    violation_threshold_sec: int | None
    created_at: str
    updated_at: str


class ZoneListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ZoneResponse]
