"""FastAPI router for camera management endpoints (FR-01)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from .repository import CameraRepository
from .schemas import CameraCreateRequest, CameraListResponse, CameraResponse, CameraUpdateRequest

router = APIRouter(prefix="/api/v1/cameras", tags=["Cameras"])


def _repo(request: Request) -> CameraRepository:
    return CameraRepository(request.app.state.db)


@router.get("", operation_id="list_cameras", response_model=CameraListResponse)
async def list_cameras(
    request: Request,
    lot_id: Annotated[str, Query(min_length=1, pattern=r"\S")] = "default-lot",
    enabled: bool | None = None,
) -> dict[str, Any]:
    items = _repo(request).list_cameras(lot_id=lot_id.strip(), enabled=enabled)
    return {"items": items}


@router.post("", operation_id="create_camera", response_model=CameraResponse, status_code=201)
async def create_camera(request: Request, payload: CameraCreateRequest) -> JSONResponse:
    created = _repo(request).create_camera(payload)
    return JSONResponse(
        status_code=201,
        content=created,
        headers={"Location": f"/api/v1/cameras/{created['camera_id']}"},
    )


@router.get("/{camera_id}", operation_id="get_camera", response_model=CameraResponse)
async def get_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).get_camera(camera_id.strip())


@router.patch("/{camera_id}", operation_id="update_camera", response_model=CameraResponse)
async def update_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    payload: CameraUpdateRequest,
) -> dict[str, Any]:
    return _repo(request).update_camera(camera_id.strip(), payload)


@router.delete("/{camera_id}", operation_id="delete_camera", status_code=204)
async def delete_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> Response:
    _repo(request).delete_camera(camera_id.strip())
    return Response(status_code=204)
