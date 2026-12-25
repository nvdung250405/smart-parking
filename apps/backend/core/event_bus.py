"""Bounded in-memory SSE pub/sub event bus safe across threads and asyncio."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from .errors import AppError

DEFAULT_QUEUE_MAXSIZE = 64
DEFAULT_MAX_SUBSCRIBERS = 32
SseMessage = tuple[str, dict[str, Any]]


@dataclass(frozen=True)
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[SseMessage | None]
    lot_id: str | None
    camera_id: str | None


def _enqueue_drop_oldest(
    queue: asyncio.Queue[SseMessage | None],
    item: SseMessage | None,
) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        pass


class EventBus:
    """Thread-safe bounded SSE broadcaster with lot_id and camera_id filters."""

    def __init__(
        self,
        maxsize: int = DEFAULT_QUEUE_MAXSIZE,
        max_subscribers: int = DEFAULT_MAX_SUBSCRIBERS,
    ) -> None:
        self._maxsize = maxsize
        self._max_subscribers = max(1, max_subscribers)
        self._lock = threading.Lock()
        self._subscribers: set[_Subscriber] = set()

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def open_subscription(
        self,
        *,
        lot_id: str | None = None,
        camera_id: str | None = None,
    ) -> _Subscriber:
        """Register a bounded subscriber queue or raise 503 if the limit is reached."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[SseMessage | None] = asyncio.Queue(maxsize=self._maxsize)
        sub = _Subscriber(loop=loop, queue=queue, lot_id=lot_id, camera_id=camera_id)
        with self._lock:
            if len(self._subscribers) >= self._max_subscribers:
                raise AppError(
                    status_code=503,
                    error_code="SERVICE_UNAVAILABLE",
                    message="Too many concurrent event stream subscribers.",
                )
            self._subscribers.add(sub)
        return sub

    def close_subscription(self, sub: _Subscriber) -> None:
        """Unregister a previously opened subscriber."""
        with self._lock:
            self._subscribers.discard(sub)

    @asynccontextmanager
    async def subscribe(
        self,
        *,
        lot_id: str | None = None,
        camera_id: str | None = None,
    ) -> AsyncIterator[asyncio.Queue[SseMessage | None]]:
        """Register a bounded queue for the caller's event loop and clean up on exit."""
        sub = self.open_subscription(lot_id=lot_id, camera_id=camera_id)
        try:
            yield sub.queue
        finally:
            self.close_subscription(sub)

    def publish(
        self,
        event_name: str,
        data: dict[str, Any],
        *,
        lot_id: str | None = None,
        camera_id: str | None = None,
    ) -> None:
        """Broadcast an SSE event to all matching subscribers without blocking."""
        item: SseMessage = (event_name, dict(data))
        with self._lock:
            subscribers = tuple(self._subscribers)

        for sub in subscribers:
            if sub.lot_id is not None and lot_id is not None and sub.lot_id != lot_id:
                continue
            if sub.camera_id is not None and camera_id is not None and sub.camera_id != camera_id:
                continue
            if sub.loop.is_closed():
                continue
            try:
                sub.loop.call_soon_threadsafe(_enqueue_drop_oldest, sub.queue, item)
            except RuntimeError:
                continue

    def close_all(self) -> None:
        """Signal all active subscribers to terminate cleanly without waiting for heartbeat."""
        with self._lock:
            subscribers = tuple(self._subscribers)

        for sub in subscribers:
            if sub.loop.is_closed():
                continue
            try:
                sub.loop.call_soon_threadsafe(_enqueue_drop_oldest, sub.queue, None)
            except RuntimeError:
                continue
