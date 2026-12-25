"""FastAPI router for internal cv_worker channels (X-Worker-Token protected)."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Header, Path, Request, Response

from ...core.errors import AppError
from ...core.security import WORKER_TOKEN_HEADER
from ...core.snapshot_storage import MAX_JPEG_BYTES
from .schemas import WorkerConfigResponse, WorkerEventBatchRequest, WorkerEventBatchResponse
from .service import WorkerBridgeService

_JPEG_MAGIC = b"\xff\xd8\xff"
router = APIRouter(prefix="/__internal/worker", tags=["Internal Worker"])


def _verify_worker(request: Request, token: str | None) -> None:
    if not request.app.state.session_manager.verify_worker_token(token):
        raise AppError(
            status_code=401,
            error_code="UNAUTHORIZED",
            message="Invalid or missing worker token.",
        )


def _service(request: Request) -> WorkerBridgeService:
    return request.app.state.worker_bridge


@router.post(
    "/events",
    operation_id="ingest_worker_events",
    response_model=WorkerEventBatchResponse,
)
def ingest_worker_events(
    request: Request,
    payload: WorkerEventBatchRequest,
    x_worker_token: str | None = Header(default=None, alias=WORKER_TOKEN_HEADER),
) -> dict[str, Any]:
    _verify_worker(request, x_worker_token)
    return _service(request).ingest_batch(payload)


@router.get(
    "/config",
    operation_id="get_worker_config",
    response_model=WorkerConfigResponse,
)
def get_worker_config(
    request: Request,
    x_worker_token: str | None = Header(default=None, alias=WORKER_TOKEN_HEADER),
) -> dict[str, Any]:
    _verify_worker(request, x_worker_token)
    return _service(request).get_worker_config()


@router.put(
    "/cameras/{camera_id}/frame",
    operation_id="upload_worker_camera_frame",
    status_code=204,
)
async def upload_worker_camera_frame(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
    x_worker_token: str | None = Header(default=None, alias=WORKER_TOKEN_HEADER),
) -> Response:
    _verify_worker(request, x_worker_token)

    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "image/jpeg":
        raise AppError(
            status_code=415,
            error_code="UNSUPPORTED_MEDIA_TYPE",
            message="Content-Type must be image/jpeg.",
        )

    raw_content_length = request.headers.get("content-length")
    if raw_content_length is not None:
        try:
            declared_length = int(raw_content_length)
        except ValueError:
            declared_length = -1
        if declared_length > MAX_JPEG_BYTES:
            raise AppError(
                status_code=413,
                error_code="PAYLOAD_TOO_LARGE",
                message="Frame payload exceeds 512 KB limit.",
            )

    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > MAX_JPEG_BYTES:
            raise AppError(
                status_code=413,
                error_code="PAYLOAD_TOO_LARGE",
                message="Frame payload exceeds 512 KB limit.",
            )
    body = bytes(buf)
    if not body or not body.startswith(_JPEG_MAGIC):
        raise AppError(
            status_code=400,
            error_code="BAD_REQUEST",
            message="Frame body must be valid JPEG bytes.",
        )

    await asyncio.to_thread(_service(request).upload_camera_frame, camera_id.strip(), body)
    return Response(status_code=204)
