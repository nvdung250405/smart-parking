"""Zero-disk video/RTSP ingestion with size-1 latest-frame buffering."""

from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import cv2
import numpy as np

LOGGER = logging.getLogger("smart_parking.cv_worker.ingestion")

_RTSP_CREDENTIAL_PATTERN = re.compile(r"(?i)(rtsps?://[^:/?#\s]+):([^\s/?]+)@")
_SIGNAL_QUEUE_MAXLEN = 64
_STOP_POLL_SLICE_SEC = 0.05
_RTSP_OPEN_TIMEOUT_MS = 5000
_RTSP_READ_TIMEOUT_MS = 5000
_MAX_CATCHUP_SKIP_FRAMES = 8
_DEFAULT_DECODE_THREADS = 2


def _resolve_decode_threads() -> int:
    raw = os.environ.get("APP_WORKER_DECODE_THREADS", "").strip()
    if raw:
        try:
            threads = int(raw)
            if threads >= 1:
                return threads
        except ValueError:
            pass
    return _DEFAULT_DECODE_THREADS


def mask_rtsp_uri(text: str) -> str:
    """Mask passwords in rtsp:// and rtsps:// URIs while preserving other text."""
    return _RTSP_CREDENTIAL_PATTERN.sub(r"\1:***@", text)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _release_capture(cap: Any) -> None:
    if cap is None:
        return
    try:
        cap.release()
    except Exception:
        pass


def _resolve_frame_interval_sec(cap: Any) -> float:
    if cap is None or not hasattr(cap, "get"):
        return 0.0
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS))
    except Exception:
        return 0.0
    if not math.isfinite(fps) or fps <= 0.0:
        return 0.0
    return min(1.0, max(1.0 / 60.0, 1.0 / fps))


@dataclass(frozen=True)
class CapturedFrame:
    """Single decoded BGR frame captured in RAM."""

    camera_id: str
    frame_bgr: np.ndarray
    captured_mono: float
    captured_utc: str
    frame_seq: int


@dataclass(frozen=True)
class ReaderSignal:
    """Lifecycle or stream-health signal emitted by a CameraStreamReader."""

    kind: Literal["EOF_LOOP_RESET", "STREAM_ERROR"]
    occurred_at: str
    message: str
    error_code: str | None = None
    loop_count: int | None = None


class LatestFrameBuffer:
    """Thread-safe size-1 drop-oldest frame slot with bounded signal queue."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame: CapturedFrame | None = None
        self._dropped_count: int = 0
        self._signals: deque[ReaderSignal] = deque(maxlen=_SIGNAL_QUEUE_MAXLEN)

    def put(self, frame: CapturedFrame) -> None:
        with self._lock:
            if self._frame is not None:
                self._dropped_count += 1
            self._frame = frame

    def pop_latest(self) -> CapturedFrame | None:
        with self._lock:
            frame = self._frame
            self._frame = None
            return frame

    def push_signal(self, signal: ReaderSignal) -> None:
        with self._lock:
            self._signals.append(signal)

    def push_signal_and_clear_frame(self, signal: ReaderSignal) -> None:
        with self._lock:
            self._frame = None
            self._signals.append(signal)

    def drain_signals(self) -> list[ReaderSignal]:
        with self._lock:
            items = list(self._signals)
            self._signals.clear()
            return items

    @property
    def dropped_count(self) -> int:
        with self._lock:
            return self._dropped_count

    def clear(self) -> None:
        with self._lock:
            self._frame = None
            self._signals.clear()


class CameraStreamReader:
    """Background daemon reader for a single RTSP or VIDEO_FILE source."""

    def __init__(
        self,
        *,
        camera_id: str,
        source_type: Literal["RTSP", "VIDEO_FILE"],
        source_uri: str,
        loop_enabled: bool,
        stop_event: threading.Event | None = None,
        capture_factory: Callable[[str], Any] | None = None,
        backoff_schedule_sec: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0, 15.0),
    ) -> None:
        self.camera_id = camera_id
        self.source_type = source_type
        self.loop_enabled = loop_enabled
        self.buffer = LatestFrameBuffer()
        self._source_uri = source_uri
        self._external_stop = stop_event
        self._local_stop = threading.Event()
        self._capture_factory = capture_factory
        self._backoff_schedule = backoff_schedule_sec if backoff_schedule_sec else (1.0,)
        self._state_lock = threading.Lock()
        self._loop_count = 0
        self._last_error: str | None = None
        self._thread: threading.Thread | None = None
        if self.source_type == "RTSP":
            os.environ.setdefault(
                "OPENCV_FFMPEG_CAPTURE_OPTIONS",
                "rtsp_transport;tcp|timeout;5000000|rw_timeout;5000000",
            )

    def start(self) -> None:
        if self.is_alive():
            return
        self._local_stop.clear()
        thread = threading.Thread(
            target=self._run,
            name=f"cam-reader-{self.camera_id}",
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def stop(self, timeout_sec: float = 3.0) -> None:
        self._local_stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout_sec)

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def loop_count(self) -> int:
        with self._state_lock:
            return self._loop_count

    @property
    def last_error(self) -> str | None:
        with self._state_lock:
            return self._last_error

    def _should_stop(self) -> bool:
        if self._local_stop.is_set():
            return True
        return self._external_stop is not None and self._external_stop.is_set()

    def _wait_with_stop(self, delay_sec: float) -> bool:
        if delay_sec <= 0.0:
            return self._should_stop()
        if self._external_stop is None:
            return self._local_stop.wait(delay_sec)
        deadline = time.monotonic() + delay_sec
        while not self._should_stop():
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                return self._should_stop()
            self._local_stop.wait(min(remaining, _STOP_POLL_SLICE_SEC))
        return True

    def _open_capture(self) -> Any:
        if self._capture_factory is not None:
            return self._capture_factory(self._source_uri)
        params: list[int] = []
        if hasattr(cv2, "CAP_PROP_N_THREADS"):
            params.extend([cv2.CAP_PROP_N_THREADS, _resolve_decode_threads()])
        if (
            self.source_type == "RTSP"
            and hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC")
            and hasattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC")
        ):
            params.extend(
                [
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                    _RTSP_OPEN_TIMEOUT_MS,
                    cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                    _RTSP_READ_TIMEOUT_MS,
                ]
            )
        ffmpeg_backend = getattr(cv2, "CAP_FFMPEG", None)
        if ffmpeg_backend is not None and params:
            try:
                return cv2.VideoCapture(self._source_uri, ffmpeg_backend, params)
            except TypeError:
                pass
        if ffmpeg_backend is not None:
            try:
                return cv2.VideoCapture(self._source_uri, ffmpeg_backend)
            except TypeError:
                pass
        return cv2.VideoCapture(self._source_uri)

    def _record_error(self, error_code: str, raw_message: str) -> None:
        safe_msg = mask_rtsp_uri(raw_message)
        with self._state_lock:
            self._last_error = safe_msg
        self.buffer.push_signal(
            ReaderSignal(
                kind="STREAM_ERROR",
                occurred_at=_utc_now_iso(),
                error_code=error_code,
                message=safe_msg,
            )
        )
        LOGGER.warning(
            "camera_id=%s error_code=%s message=%s",
            self.camera_id,
            error_code,
            safe_msg,
        )

    def _emit_loop_reset(self) -> int:
        with self._state_lock:
            self._loop_count += 1
            current_loop = self._loop_count
        self.buffer.push_signal_and_clear_frame(
            ReaderSignal(
                kind="EOF_LOOP_RESET",
                occurred_at=_utc_now_iso(),
                message=f"Reached EOF on video source; reset counters (loop {current_loop}).",
                loop_count=current_loop,
            )
        )
        return current_loop

    def _push_frame(self, frame_bgr: np.ndarray, frame_seq: int) -> None:
        self.buffer.put(
            CapturedFrame(
                camera_id=self.camera_id,
                frame_bgr=frame_bgr,
                captured_mono=time.monotonic(),
                captured_utc=_utc_now_iso(),
                frame_seq=frame_seq,
            )
        )

    def _try_seek_start(self, cap: Any) -> bool:
        try:
            return bool(cap.set(cv2.CAP_PROP_POS_FRAMES, 0))
        except Exception:
            return False

    def _pace_video_frame(
        self,
        cap: Any,
        frame_interval: float,
        next_frame_mono: float,
        can_grab: bool,
    ) -> tuple[float, bool, bool]:
        """Pace VIDEO_FILE playback using monotonic deadlines with cap.grab() catch-up."""
        if frame_interval <= 0.0:
            return (next_frame_mono, False, False)

        next_frame_mono += frame_interval
        remaining = next_frame_mono - time.monotonic()
        if remaining > 0.0:
            if self._wait_with_stop(remaining):
                return (next_frame_mono, True, False)
            return (next_frame_mono, False, False)

        if -remaining >= frame_interval and can_grab:
            behind_frames = int((-remaining) // frame_interval)
            skip_frames = min(_MAX_CATCHUP_SKIP_FRAMES, behind_frames)
            for _ in range(skip_frames):
                if self._should_stop():
                    return (next_frame_mono, True, False)
                if not cap.grab():
                    return (next_frame_mono, False, True)
                next_frame_mono += frame_interval
            if behind_frames > _MAX_CATCHUP_SKIP_FRAMES or (
                time.monotonic() - next_frame_mono >= frame_interval
            ):
                next_frame_mono = time.monotonic()
        elif -remaining >= frame_interval:
            next_frame_mono = time.monotonic()
        return (next_frame_mono, False, False)

    def _run(self) -> None:
        backoff_idx = 0
        frame_seq = 0
        safe_uri = mask_rtsp_uri(self._source_uri)

        while not self._should_stop():
            cap: Any = None
            need_backoff = False
            stop_loop = False

            try:
                cap = self._open_capture()
                if cap is None or not cap.isOpened():
                    self._record_error(
                        "STREAM_OPEN_FAILED",
                        f"Failed to open stream source: {safe_uri}",
                    )
                    need_backoff = True
                else:
                    frames_read_in_cycle = 0
                    frame_interval = (
                        _resolve_frame_interval_sec(cap)
                        if self.source_type == "VIDEO_FILE"
                        else 0.0
                    )
                    can_grab = hasattr(cap, "grab") and hasattr(cap, "retrieve")
                    next_frame_mono = time.monotonic()
                    eof_during_catchup = False
                    while not self._should_stop():
                        if eof_during_catchup:
                            ok, frame = False, None
                            eof_during_catchup = False
                        else:
                            ok, frame = cap.read()
                        if ok and frame is not None:
                            backoff_idx = 0
                            frame_seq += 1
                            frames_read_in_cycle += 1
                            self._push_frame(frame, frame_seq)
                            next_frame_mono, stop_loop, eof_during_catchup = self._pace_video_frame(
                                cap,
                                frame_interval,
                                next_frame_mono,
                                can_grab,
                            )
                            if stop_loop:
                                break
                            continue

                        if self.source_type == "VIDEO_FILE":
                            if not self.loop_enabled:
                                stop_loop = True
                                break
                            if frames_read_in_cycle > 0:
                                self._emit_loop_reset()
                                frames_read_in_cycle = 0
                                if self._try_seek_start(cap):
                                    next_frame_mono = time.monotonic()
                                    next_ok, next_frame = cap.read()
                                    if next_ok and next_frame is not None:
                                        backoff_idx = 0
                                        frame_seq += 1
                                        frames_read_in_cycle += 1
                                        self._push_frame(next_frame, frame_seq)
                                        (
                                            next_frame_mono,
                                            stop_loop,
                                            eof_during_catchup,
                                        ) = self._pace_video_frame(
                                            cap,
                                            frame_interval,
                                            next_frame_mono,
                                            can_grab,
                                        )
                                        if stop_loop:
                                            break
                                        continue
                                break
                            self._record_error(
                                "STREAM_READ_ERROR",
                                f"Failed to read frame from video source: {safe_uri}",
                            )
                            need_backoff = True
                            break

                        self._record_error(
                            "STREAM_READ_ERROR",
                            f"Failed to read frame from stream source: {safe_uri}",
                        )
                        need_backoff = True
                        break
            except Exception as exc:
                self._record_error(
                    "STREAM_READ_ERROR",
                    f"Stream error on {safe_uri}: {type(exc).__name__}: {exc}",
                )
                need_backoff = True
            finally:
                _release_capture(cap)

            if stop_loop or self._should_stop():
                break

            if need_backoff:
                delay = self._backoff_schedule[backoff_idx]
                backoff_idx = min(backoff_idx + 1, len(self._backoff_schedule) - 1)
                self._wait_with_stop(delay)
