"""FastAPI router for zone management endpoints (FR-02)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Request, Response
from fastapi.responses import JSONResponse

from .repository import ZoneRepository
from .schemas import ZoneCreateRequest, ZoneListResponse, ZoneResponse, ZoneType, ZoneUpdateRequest

router = APIRouter(prefix="/api/v1", tags=["Zones"])


def _repo(request: Request) -> ZoneRepository:
    return ZoneRepository(request.app.state.db)


@router.get(
    "/cameras/{camera_id}/zones",
    operation_id="list_camera_zones",
    response_model=ZoneListResponse,
)
def list_camera_zones(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    zone_type: ZoneType | None = None,
) -> dict[str, Any]:
    items = _repo(request).list_camera_zones(camera_id.strip(), zone_type=zone_type)
    return {"items": items}


@router.post(
    "/cameras/{camera_id}/zones",
    operation_id="create_camera_zone",
    response_model=ZoneResponse,
    status_code=201,
)
def create_camera_zone(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    payload: ZoneCreateRequest,
) -> JSONResponse:
    created = _repo(request).create_camera_zone(camera_id.strip(), payload)
    return JSONResponse(
        status_code=201,
        content=created,
        headers={"Location": f"/api/v1/zones/{created['zone_id']}"},
    )


@router.get("/zones/{zone_id}", operation_id="get_zone", response_model=ZoneResponse)
def get_zone(
    request: Request,
    zone_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).get_zone(zone_id.strip())


@router.patch("/zones/{zone_id}", operation_id="update_zone", response_model=ZoneResponse)
def update_zone(
    request: Request,
    zone_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    payload: ZoneUpdateRequest,
) -> dict[str, Any]:
    result = _repo(request).update_zone(zone_id.strip(), payload)
    event_bus = request.app.state.event_bus
    if result.reset_slots_event is not None:
        event_bus.publish(
            "slot_states_updated",
            result.reset_slots_event,
            lot_id=result.lot_id,
            camera_id=result.camera_id,
        )
    for vio in result.closed_violations:
        event_bus.publish(
            "violation_ended",
            vio,
            lot_id=result.lot_id,
            camera_id=result.camera_id,
        )
    return result.zone


@router.delete("/zones/{zone_id}", operation_id="delete_zone", status_code=204)
def delete_zone(
    request: Request,
    zone_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> Response:
    result = _repo(request).delete_zone(zone_id.strip())
    for vio in result.closed_violations:
        request.app.state.event_bus.publish(
            "violation_ended",
            vio,
            lot_id=result.lot_id,
            camera_id=result.camera_id,
        )
    return Response(status_code=204)
