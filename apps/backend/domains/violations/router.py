"""FastAPI router for violations and anonymized evidence snapshots (FR-04)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse

from ...core.errors import AppError
from ...core.time_utils import validate_utc_timestamp
from .repository import ViolationRepository
from .schemas import (
    ViolationListResponse,
    ViolationResponse,
    ViolationStatus,
    ViolationStatusUpdateRequest,
)

UTC_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
router = APIRouter(prefix="/api/v1", tags=["Violations"])


def _repo(request: Request) -> ViolationRepository:
    return ViolationRepository(request.app.state.db, request.app.state.snapshot_storage)


def _validate_optional_utc_query(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    try:
        return validate_utc_timestamp(value)
    except ValueError as exc:
        raise AppError(
            status_code=422,
            error_code="VALIDATION_ERROR",
            message=f"Invalid UTC timestamp for query parameter '{field_name}'.",
            details=[{"field": field_name, "reason": str(exc)}],
        ) from exc


@router.get("/violations", operation_id="list_violations", response_model=ViolationListResponse)
def list_violations(
    request: Request,
    camera_id: Annotated[str | None, Query(min_length=1, pattern=r"\S")] = None,
    status: ViolationStatus | None = None,
    time_from: Annotated[str | None, Query(alias="from", pattern=UTC_PATTERN)] = None,
    time_to: Annotated[str | None, Query(alias="to", pattern=UTC_PATTERN)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, pattern=r"\S")] = None,
) -> dict[str, Any]:
    validated_from = _validate_optional_utc_query(time_from, "from")
    validated_to = _validate_optional_utc_query(time_to, "to")
    return _repo(request).list_violations(
        camera_id=camera_id.strip() if camera_id is not None else None,
        status=status,
        time_from=validated_from,
        time_to=validated_to,
        limit=limit,
        cursor=cursor.strip() if cursor is not None else None,
    )


@router.get(
    "/violations/{violation_id}",
    operation_id="get_violation",
    response_model=ViolationResponse,
)
def get_violation(
    request: Request,
    violation_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).get_violation(violation_id.strip())


@router.patch(
    "/violations/{violation_id}",
    operation_id="update_violation_status",
    response_model=ViolationResponse,
)
def update_violation_status(
    request: Request,
    violation_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    payload: ViolationStatusUpdateRequest,
) -> dict[str, Any]:
    return _repo(request).update_status(violation_id.strip(), payload.status)


@router.get("/snapshots/{snapshot_id}/image", operation_id="get_snapshot_image")
def get_snapshot_image(
    request: Request,
    snapshot_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> FileResponse:
    path = _repo(request).get_snapshot_image_path(snapshot_id.strip())
    return FileResponse(
        path=path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )
