"""FastAPI router for camera management endpoints (FR-01)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from ...core.errors import AppError
from .repository import CameraMutationEvents, CameraRepository
from .schemas import CameraCreateRequest, CameraListResponse, CameraResponse, CameraUpdateRequest

router = APIRouter(prefix="/api/v1/cameras", tags=["Cameras"])


def _repo(request: Request) -> CameraRepository:
    return CameraRepository(request.app.state.db)


def _publish_camera_events(request: Request, events: CameraMutationEvents) -> None:
    event_bus = request.app.state.event_bus
    if events.reset_slots_event is not None:
        event_bus.publish(
            "slot_states_updated",
            events.reset_slots_event,
            lot_id=events.lot_id,
            camera_id=events.camera_id,
        )
    for vio in events.closed_violations:
        event_bus.publish(
            "violation_ended",
            vio,
            lot_id=events.lot_id,
            camera_id=events.camera_id,
        )
    if events.connectivity_change is not None:
        event_bus.publish(
            "camera_connectivity_changed",
            events.connectivity_change,
            lot_id=events.lot_id,
            camera_id=events.camera_id,
        )


@router.get("", operation_id="list_cameras", response_model=CameraListResponse)
def list_cameras(
    request: Request,
    lot_id: Annotated[str, Query(min_length=1, pattern=r"\S")] = "default-lot",
    enabled: bool | None = None,
) -> dict[str, Any]:
    items = _repo(request).list_cameras(lot_id=lot_id.strip(), enabled=enabled)
    return {"items": items}


@router.post("", operation_id="create_camera", response_model=CameraResponse, status_code=201)
def create_camera(request: Request, payload: CameraCreateRequest) -> JSONResponse:
    created = _repo(request).create_camera(payload)
    request.app.state.supervisor.ensure_worker_state()
    return JSONResponse(
        status_code=201,
        content=created,
        headers={"Location": f"/api/v1/cameras/{created['camera_id']}"},
    )


@router.get("/{camera_id}", operation_id="get_camera", response_model=CameraResponse)
def get_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).get_camera(camera_id.strip())


@router.patch("/{camera_id}", operation_id="update_camera", response_model=CameraResponse)
def update_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    payload: CameraUpdateRequest,
) -> dict[str, Any]:
    cam_id = camera_id.strip()
    updated, events = _repo(request).update_camera(cam_id, payload)
    if events.clear_frame_buffer:
        request.app.state.frame_buffer.clear_camera(cam_id)
    _publish_camera_events(request, events)
    request.app.state.supervisor.ensure_worker_state()
    return updated


@router.delete("/{camera_id}", operation_id="delete_camera", status_code=204)
def delete_camera(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> Response:
    cam_id = camera_id.strip()
    events = _repo(request).delete_camera(cam_id)
    request.app.state.frame_buffer.clear_camera(cam_id)
    _publish_camera_events(request, events)
    request.app.state.supervisor.ensure_worker_state()
    return Response(status_code=204)


@router.get("/{camera_id}/snapshot", operation_id="get_camera_snapshot")
def get_camera_snapshot(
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
    camera = await asyncio.to_thread(_repo(request).get_camera, cam_id)
    if not camera["enabled"]:
        raise AppError(
            status_code=503,
            error_code="SERVICE_UNAVAILABLE",
            message="Camera is disabled.",
        )
    db = request.app.state.db
    frame_buffer = request.app.state.frame_buffer
    shutdown_event = request.app.state.shutdown_event
    frame_buffer.acquire_viewer_slot(cam_id)

    def _is_camera_active() -> bool:
        with db.connection() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM cameras
                WHERE camera_id = ? AND enabled = 1 AND deleted_at IS NULL
                """,
                (cam_id,),
            ).fetchone()
        return row is not None

    async def _generator() -> AsyncIterator[bytes]:
        last_seq = 0
        try:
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
                    if shutdown_event.is_set() or not await asyncio.to_thread(_is_camera_active):
                        break
                    continue
                last_seq, frame = next_entry
                yield _format_mjpeg_part(frame)
        finally:
            frame_buffer.release_viewer_slot(cam_id)

    return StreamingResponse(
        _generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )
