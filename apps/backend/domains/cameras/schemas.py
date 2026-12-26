"""Pydantic request and response schemas for the cameras domain."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SourceType = Literal["RTSP", "VIDEO_FILE"]
CameraConnectivity = Literal["ONLINE", "OFFLINE"]
LotIdStr = Annotated[str, Field(min_length=1, max_length=64, pattern=r"\S")]
CameraNameStr = Annotated[str, Field(min_length=1, max_length=128, pattern=r"\S")]
SourceUriStr = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"\S")]


class CameraCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_id: LotIdStr = "default-lot"
    name: CameraNameStr
    source_type: SourceType
    source_uri: SourceUriStr
    loop_enabled: bool = True
    enabled: bool = True


class CameraUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: CameraNameStr | None = None
    source_type: SourceType | None = None
    source_uri: SourceUriStr | None = None
    loop_enabled: bool | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def validate_patch_payload(self) -> CameraUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class CameraResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: str
    lot_id: str
    name: str
    source_type: SourceType
    source_uri_masked: str
    loop_enabled: bool
    enabled: bool
    connectivity: CameraConnectivity
    last_frame_at: str | None
    last_heartbeat_at: str | None
    last_error_message: str | None
    created_at: str
    updated_at: str


class CameraListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CameraResponse]
