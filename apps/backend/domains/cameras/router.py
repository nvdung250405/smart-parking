"""FastAPI router for camera management endpoints (FR-01)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from ...core.errors import AppError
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
    request.app.state.supervisor.ensure_worker_state()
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
    cam_id = camera_id.strip()
    updated = _repo(request).update_camera(cam_id, payload)
    if updated["enabled"] is False:
        request.app.state.frame_buffer.clear_camera(cam_id)
    request.app.state.supervisor.ensure_worker_state()
    return updated


@router.delete("/{camera_id}", operation_id="delete_camera", status_code=204)
async def delete_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> Response:
    cam_id = camera_id.strip()
    _repo(request).delete_camera(cam_id)
    request.app.state.frame_buffer.clear_camera(cam_id)
    request.app.state.supervisor.ensure_worker_state()
    return Response(status_code=204)


@router.get("/{camera_id}/snapshot", operation_id="get_camera_snapshot")
async def get_camera_snapshot(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> Response:
    cam_id = camera_id.strip()
    camera = _repo(request).get_camera(cam_id)
    frame_buffer = request.app.state.frame_buffer
    frame_buffer.mark_snapshot_demand(cam_id)
    frame = frame_buffer.get_latest_frame(cam_id)
    if camera["connectivity"] != "ONLINE" or frame is None:
        raise AppError(
            status_code=503,
            error_code="CAMERA_OFFLINE_NO_FRAME",
            message="Camera is offline or has no reference frame yet.",
        )
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


def _format_mjpeg_part(jpeg_bytes: bytes) -> bytes:
    header = (
        f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg_bytes)}\r\n\r\n"
    ).encode("ascii")
    return header + jpeg_bytes + b"\r\n"


@router.get("/{camera_id}/stream", operation_id="stream_camera_mjpeg")
async def stream_camera_mjpeg(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> StreamingResponse:
    cam_id = camera_id.strip()
    camera = _repo(request).get_camera(cam_id)
    if not camera["enabled"]:
        raise AppError(
            status_code=503,
            error_code="SERVICE_UNAVAILABLE",
            message="Camera is disabled.",
        )
    frame_buffer = request.app.state.frame_buffer
    shutdown_event = request.app.state.shutdown_event

    async def _generator() -> AsyncIterator[bytes]:
        last_seq = 0
        with frame_buffer.acquire_viewer(cam_id):
            initial = frame_buffer.get_latest_entry(cam_id)
            if initial is not None:
                last_seq, frame = initial
                yield _format_mjpeg_part(frame)

            while not shutdown_event.is_set():
                if await request.is_disconnected():
                    break
                next_entry = await frame_buffer.wait_for_next_frame(
                    cam_id,
                    last_seq,
                    timeout_sec=1.0,
                )
                if next_entry is None:
                    continue
                last_seq, frame = next_entry
                yield _format_mjpeg_part(frame)

    return StreamingResponse(
        _generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )
