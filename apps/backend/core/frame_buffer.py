"""In-memory RAM ring buffer (size=1) for MJPEG streams and reference snapshots."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .errors import AppError

DEFAULT_MAX_VIEWERS_PER_CAMERA = 16


@dataclass
class _FrameSlot:
    jpeg_bytes: bytes
    seq: int
    updated_at_mono: float


class FrameBuffer:
    """Thread-safe latest-frame cache tracking on-demand streaming interest."""

    def __init__(self, max_viewers_per_camera: int = DEFAULT_MAX_VIEWERS_PER_CAMERA) -> None:
        self._max_viewers_per_camera = max(1, max_viewers_per_camera)
        self._lock = threading.Lock()
        self._closed = False
        self._frames: dict[str, _FrameSlot] = {}
        self._seq_counters: dict[str, int] = {}
        self._viewers: dict[str, int] = {}
        self._snapshot_demand_until: dict[str, float] = {}
        self._waiters: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}

    def _notify_waiters(self, camera_id: str) -> None:
        waiters = self._waiters.get(camera_id)
        if not waiters:
            return
        alive: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        for loop, event in waiters:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(event.set)
                alive.append((loop, event))
            except RuntimeError:
                continue
        if alive:
            self._waiters[camera_id] = alive
        else:
            self._waiters.pop(camera_id, None)

    def put_frame(self, camera_id: str, jpeg_bytes: bytes) -> int:
        """Replace the cached JPEG frame for camera_id (ring buffer size=1)."""
        with self._lock:
            next_seq = self._seq_counters.get(camera_id, 0) + 1
            self._seq_counters[camera_id] = next_seq
            self._frames[camera_id] = _FrameSlot(
                jpeg_bytes=jpeg_bytes,
                seq=next_seq,
                updated_at_mono=time.monotonic(),
            )
            self._notify_waiters(camera_id)
            return next_seq

    def get_latest_frame(self, camera_id: str) -> bytes | None:
        with self._lock:
            slot = self._frames.get(camera_id)
            return slot.jpeg_bytes if slot is not None else None

    def get_latest_entry(self, camera_id: str) -> tuple[int, bytes] | None:
        with self._lock:
            slot = self._frames.get(camera_id)
            return (slot.seq, slot.jpeg_bytes) if slot is not None else None

    async def wait_for_next_frame(
        self,
        camera_id: str,
        last_seq: int,
        timeout_sec: float = 2.0,
    ) -> tuple[int, bytes] | None:
        """Await a frame newer than last_seq, returning None on timeout, clear, or close."""
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        with self._lock:
            if self._closed:
                return None
            slot = self._frames.get(camera_id)
            if slot is not None and slot.seq != last_seq:
                return (slot.seq, slot.jpeg_bytes)
            self._waiters.setdefault(camera_id, []).append((loop, event))

        try:
            await asyncio.wait_for(event.wait(), timeout=timeout_sec)
        except TimeoutError:
            return None
        finally:
            with self._lock:
                waiters = self._waiters.get(camera_id)
                if waiters:
                    self._waiters[camera_id] = [item for item in waiters if item[1] is not event]
                    if not self._waiters[camera_id]:
                        self._waiters.pop(camera_id, None)

        with self._lock:
            if self._closed:
                return None
            slot = self._frames.get(camera_id)
            if slot is not None and slot.seq != last_seq:
                return (slot.seq, slot.jpeg_bytes)
            return None

    def acquire_viewer_slot(self, camera_id: str) -> None:
        """Reserve an MJPEG viewer slot for camera_id or raise 503 if at capacity."""
        with self._lock:
            current = self._viewers.get(camera_id, 0)
            if current >= self._max_viewers_per_camera:
                raise AppError(
                    status_code=503,
                    error_code="SERVICE_UNAVAILABLE",
                    message="Too many concurrent video stream viewers for this camera.",
                )
            self._viewers[camera_id] = current + 1

    def release_viewer_slot(self, camera_id: str) -> None:
        """Release a previously reserved MJPEG viewer slot for camera_id."""
        with self._lock:
            remaining = self._viewers.get(camera_id, 1) - 1
            if remaining <= 0:
                self._viewers.pop(camera_id, None)
            else:
                self._viewers[camera_id] = remaining

    @contextmanager
    def acquire_viewer(self, camera_id: str) -> Iterator[None]:
        """Increment active MJPEG viewer count and guarantee release on exit."""
        self.acquire_viewer_slot(camera_id)
        try:
            yield
        finally:
            self.release_viewer_slot(camera_id)

    def get_viewer_count(self, camera_id: str) -> int:
        with self._lock:
            return self._viewers.get(camera_id, 0)

    def mark_snapshot_demand(self, camera_id: str, ttl_sec: float = 5.0) -> None:
        with self._lock:
            self._snapshot_demand_until[camera_id] = time.monotonic() + ttl_sec

    def is_stream_needed(self, camera_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if self._viewers.get(camera_id, 0) >= 1:
                return True
            deadline = self._snapshot_demand_until.get(camera_id)
            if deadline is not None:
                if now < deadline:
                    return True
                self._snapshot_demand_until.pop(camera_id, None)
            return False

    def clear_camera(self, camera_id: str) -> None:
        """Drop buffered frame and wake any waiting stream consumers."""
        with self._lock:
            self._frames.pop(camera_id, None)
            self._snapshot_demand_until.pop(camera_id, None)
            self._notify_waiters(camera_id)

    def close_all(self) -> None:
        """Mark buffer closed and wake all waiting MJPEG consumers immediately."""
        with self._lock:
            self._closed = True
            for camera_id in list(self._waiters):
                self._notify_waiters(camera_id)
