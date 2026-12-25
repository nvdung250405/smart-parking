"""FastAPI router for FR-05 read-only monitoring endpoints."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import StreamingResponse

from ...core.errors import AppError
from ...core.time_utils import utc_now_iso
from .repository import MonitoringRepository
from .schemas import CameraSlotsResponse, LotOccupancySummary, LotSlotsResponse, SlotStatus

router = APIRouter(prefix="/api/v1", tags=["Monitoring & External"])
_SSE_HEARTBEAT_INTERVAL_SEC = 15.0
_SSE_POLL_INTERVAL_SEC = 0.25


def _repo(request: Request) -> MonitoringRepository:
    return MonitoringRepository(request.app.state.db)


@router.get(
    "/lots/{lot_id}/summary",
    operation_id="get_lot_summary",
    response_model=LotOccupancySummary,
)
def get_lot_summary(
    request: Request,
    lot_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).get_lot_summary(lot_id.strip())


@router.get(
    "/lots/{lot_id}/slots",
    operation_id="list_lot_slots",
    response_model=LotSlotsResponse,
)
def list_lot_slots(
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
def list_camera_slots(
    request: Request,
    camera_id: Annotated[str, Path(min_length=1, pattern=r"\S")],
) -> dict[str, Any]:
    return _repo(request).list_camera_slots(camera_id.strip())


def _format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@router.get("/events/stream", operation_id="stream_monitoring_events")
async def stream_monitoring_events(
    request: Request,
    lot_id: Annotated[str, Query(min_length=1, pattern=r"\S")] = "default-lot",
    camera_id: Annotated[str | None, Query(min_length=1, pattern=r"\S")] = None,
) -> StreamingResponse:
    resolved_lot_id = lot_id.strip()
    resolved_camera_id = camera_id.strip() if camera_id is not None else None
    db = request.app.state.db

    def _verify_targets() -> None:
        with db.connection() as conn:
            lot_row = conn.execute(
                "SELECT 1 FROM parking_lots WHERE lot_id = ?",
                (resolved_lot_id,),
            ).fetchone()
            if lot_row is None:
                raise AppError(
                    status_code=404,
                    error_code="NOT_FOUND",
                    message="Parking lot not found.",
                )
            if resolved_camera_id is not None:
                cam_row = conn.execute(
                    "SELECT 1 FROM cameras WHERE camera_id = ? AND deleted_at IS NULL",
                    (resolved_camera_id,),
                ).fetchone()
                if cam_row is None:
                    raise AppError(
                        status_code=404,
                        error_code="NOT_FOUND",
                        message="Camera not found.",
                    )

    await asyncio.to_thread(_verify_targets)

    event_bus = request.app.state.event_bus
    shutdown_event = request.app.state.shutdown_event
    subscription = event_bus.open_subscription(
        lot_id=resolved_lot_id,
        camera_id=resolved_camera_id,
    )

    async def _generator() -> AsyncIterator[str]:
        queue = subscription.queue
        try:
            yield _format_sse("heartbeat", {"server_time": utc_now_iso()})
            last_heartbeat = time.monotonic()
            while not shutdown_event.is_set():
                if await request.is_disconnected():
                    break
                remaining = _SSE_HEARTBEAT_INTERVAL_SEC - (time.monotonic() - last_heartbeat)
                if remaining <= 0.0:
                    yield _format_sse("heartbeat", {"server_time": utc_now_iso()})
                    last_heartbeat = time.monotonic()
                    continue
                wait_sec = min(_SSE_POLL_INTERVAL_SEC, remaining)
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=wait_sec)
                except TimeoutError:
                    continue
                if item is None:
                    break
                event_name, data = item
                yield _format_sse(event_name, data)
        finally:
            event_bus.close_subscription(subscription)

    return StreamingResponse(
        _generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
