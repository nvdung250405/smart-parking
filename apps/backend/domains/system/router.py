"""FastAPI router for system health and status logs (FR-06, NFR-08)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from .repository import SystemRepository
from .schemas import CameraLogEventType, CameraStatusLogListResponse, SystemHealthResponse

router = APIRouter(prefix="/api/v1/system", tags=["System Health & Settings"])


def _repo(request: Request) -> SystemRepository:
    return SystemRepository(
        request.app.state.db,
        request.app.state.supervisor,
        request.app.state.snapshot_storage,
    )


@router.get("/health", operation_id="get_system_health", response_model=SystemHealthResponse)
async def get_system_health(request: Request) -> dict[str, Any]:
    return _repo(request).get_system_health()


@router.get("/logs", operation_id="list_system_logs", response_model=CameraStatusLogListResponse)
async def list_system_logs(
    request: Request,
    camera_id: Annotated[str | None, Query(min_length=1, pattern=r"\S")] = None,
    event_type: CameraLogEventType | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, pattern=r"\S")] = None,
) -> dict[str, Any]:
    return _repo(request).list_system_logs(
        camera_id=camera_id.strip() if camera_id is not None else None,
        event_type=event_type,
        limit=limit,
        cursor=cursor.strip() if cursor is not None else None,
    )
