"""FastAPI router for FR-05 read-only monitoring endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request

from .repository import MonitoringRepository
from .schemas import CameraSlotsResponse, LotOccupancySummary, LotSlotsResponse, SlotStatus

router = APIRouter(prefix="/api/v1", tags=["Monitoring & External"])


def _repo(request: Request) -> MonitoringRepository:
    return MonitoringRepository(request.app.state.db)


@router.get(
    "/lots/{lot_id}/summary",
    operation_id="get_lot_summary",
    response_model=LotOccupancySummary,
)
async def get_lot_summary(
    request: Request,
    lot_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).get_lot_summary(lot_id.strip())


@router.get(
    "/lots/{lot_id}/slots",
    operation_id="list_lot_slots",
    response_model=LotSlotsResponse,
)
async def list_lot_slots(
    request: Request,
    lot_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    camera_id: Annotated[str | None, Query(min_length=1, pattern=r"\S")] = None,
    status: SlotStatus | None = None,
) -> dict[str, Any]:
    return _repo(request).list_lot_slots(
        lot_id.strip(),
        camera_id=camera_id.strip() if camera_id is not None else None,
        status=status,
    )


@router.get(
    "/cameras/{camera_id}/slots",
    operation_id="list_camera_slots",
    response_model=CameraSlotsResponse,
)
async def list_camera_slots(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).list_camera_slots(camera_id.strip())
