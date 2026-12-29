"""Isolated single-process CV worker coordinator with parent-PID guard."""

from __future__ import annotations

import logging
import math
import os
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from .detector import ExecutionProviderName, NullDetector, ObjectDetector, OnnxYoloDetector
from .event_codec import (
    MAX_BATCH_EVENTS,
    MAX_PENDING_EVENTS,
    utc_now_iso,
)
from .event_codec import (
    _build_engine_settings as _build_engine_settings,
)
from .event_codec import (
    _build_zone_definitions as _build_zone_definitions,
)
from .event_codec import (
    _cap_pending_events as _cap_pending_events,
)
from .event_codec import (
    _new_event_id as _new_event_id,
)
from .event_codec import (
    _step_result_to_events as _step_result_to_events,
)
from .ingestion import CameraStreamReader, mask_rtsp_uri
from .privacy import encode_jpeg_bounded
from .process_utils import (
    _get_win32_kernel32 as _get_win32_kernel32,
)
from .process_utils import (
    _get_win32_psapi as _get_win32_psapi,
)
from .process_utils import (
    get_process_rss_mb,
    is_process_alive,
)
from .reporter import WorkerReporter
from .runtime_config import (
    DEFAULT_CPU_MAX_FPS,
    mask_sensitive_text,
    resolve_worker_id,
    resolve_worker_max_fps,
)
from .runtime_config import (
    _configure_worker_logging as _configure_worker_logging,
)
from .runtime_config import (
    _fps_to_min_interval_sec as _fps_to_min_interval_sec,
)
from .runtime_config import (
    _resolve_effective_max_fps as _resolve_effective_max_fps,
)
from .runtime_config import (
    _WorkerSecretMaskingFormatter as _WorkerSecretMaskingFormatter,
)
from .state_engine import (
    CameraStateEngine,
    EngineSettings,
    ZoneDefinition,
)

__all__ = [
    "CVWorkerApp",
    "DEFAULT_CPU_MAX_FPS",
    "LOGGER",
    "MAX_BATCH_EVENTS",
    "MAX_PENDING_EVENTS",
    "REPO_ROOT",
    "ReaderFactory",
    "get_process_rss_mb",
    "is_process_alive",
    "main",
    "mask_sensitive_text",
    "resolve_worker_id",
    "resolve_worker_max_fps",
    "utc_now_iso",
]

REPO_ROOT = Path(__file__).resolve().parents[2]
LOGGER = logging.getLogger("smart_parking.cv_worker")

_STARTUP_BACKOFF_SEC = (0.2, 0.5, 1.0, 2.0)
_BATCH_RETRY_BACKOFF_SEC = (0.5, 1.0, 2.0, 5.0)
_UPLOAD_FAIL_WARN_INTERVAL_SEC = 5.0


@dataclass
class _CameraPipelineState:
    camera_id: str
    source_type: str
    source_uri: str
    loop_enabled: bool
    reader: CameraStreamReader
    engine: CameraStateEngine
    zones_by_id: dict[str, ZoneDefinition] = field(default_factory=dict)
    sequence_no: int = 0
    connectivity: str = "OFFLINE"
    stream_needed: bool = False
    last_frame_at: str | None = None
    last_heartbeat_mono: float = 0.0
    last_processed_mono: float | None = None
    last_infer_mono: float | None = None
    fps: float = 0.0
    inference_ms: float = 0.0
    pending_events: list[dict[str, Any]] = field(default_factory=list)
    retry_batch_id: str | None = None
    retry_sequence_no: int | None = None
    retry_event_ids: tuple[str, ...] = ()
    retry_after_mono: float = 0.0
    retry_backoff_idx: int = 0
    last_upload_warn_mono: float = 0.0


def _reset_retry_state(pipeline: _CameraPipelineState) -> None:
    pipeline.retry_batch_id = None
    pipeline.retry_sequence_no = None
    pipeline.retry_event_ids = ()
    pipeline.retry_after_mono = 0.0
    pipeline.retry_backoff_idx = 0


def _schedule_retry_backoff(pipeline: _CameraPipelineState, current_mono: float) -> None:
    delay = _BATCH_RETRY_BACKOFF_SEC[pipeline.retry_backoff_idx]
    pipeline.retry_backoff_idx = min(
        pipeline.retry_backoff_idx + 1,
        len(_BATCH_RETRY_BACKOFF_SEC) - 1,
    )
    pipeline.retry_after_mono = current_mono + delay


ReaderFactory = Callable[..., CameraStreamReader]


class CVWorkerApp:
    """Single-process coordinator sharing one detector session across active cameras."""

    def __init__(
        self,
        *,
        reporter: WorkerReporter,
        detector: ObjectDetector,
        parent_pid: int | None = None,
        heartbeat_interval_sec: float = 2.0,
        poll_interval_sec: float = 0.05,
        reader_factory: ReaderFactory | None = None,
        max_fps: float | None = None,
    ) -> None:
        self._reporter = reporter
        self._detector = detector
        self._parent_pid = parent_pid
        self._heartbeat_interval_sec = max(0.1, heartbeat_interval_sec)
        self._poll_interval_sec = max(0.005, poll_interval_sec)
        self._reader_factory = reader_factory or CameraStreamReader
        normalized_base_max_fps = (
            float(max_fps)
            if (max_fps is not None and math.isfinite(max_fps) and max_fps > 0.0)
            else None
        )
        self._base_max_fps: float | None = normalized_base_max_fps
        self._effective_max_fps: float | None = normalized_base_max_fps
        self._min_infer_interval_sec: float = _fps_to_min_interval_sec(normalized_base_max_fps)
        self._stop_event = threading.Event()
        self._config_version: int = 0
        self._settings = EngineSettings()
        self._pipelines: dict[str, _CameraPipelineState] = {}

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def stop(self) -> None:
        self._stop_event.set()

    def _create_reader(self, cam: dict[str, Any]) -> CameraStreamReader:
        return self._reader_factory(
            camera_id=str(cam["camera_id"]),
            source_type=cam["source_type"],
            source_uri=str(cam["source_uri"]),
            loop_enabled=bool(cam["loop_enabled"]),
            stop_event=self._stop_event,
        )

    def sync_config(self, now_mono: float | None = None, now_utc: str | None = None) -> None:
        """Fetch latest backend config and reconcile active camera readers and engines."""
        current_mono = time.monotonic() if now_mono is None else now_mono
        current_utc = utc_now_iso() if now_utc is None else now_utc
        config = self._reporter.fetch_config()
        new_config_version = int(config["config_version"])
        new_settings = _build_engine_settings(config["settings"])

        enabled_cameras: dict[str, dict[str, Any]] = {
            str(cam["camera_id"]): cam
            for cam in config.get("cameras", [])
            if bool(cam.get("enabled", False))
        }
        parsed_cameras: list[tuple[str, dict[str, Any], list[ZoneDefinition]]] = [
            (cam_id, cam, _build_zone_definitions(cam.get("zones", [])))
            for cam_id, cam in enabled_cameras.items()
        ]

        for cam_id in list(self._pipelines.keys()):
            if cam_id not in enabled_cameras:
                pipeline = self._pipelines.pop(cam_id)
                pipeline.reader.stop()

        for cam_id, cam, zones in parsed_cameras:
            source_type = str(cam["source_type"])
            source_uri = str(cam["source_uri"])
            loop_enabled = bool(cam["loop_enabled"])

            existing = self._pipelines.get(cam_id)
            if existing is None:
                reader = self._create_reader(cam)
                reader.start()
                engine = CameraStateEngine(
                    camera_id=cam_id,
                    settings=new_settings,
                    zones=zones,
                    violation_id_factory=lambda: f"vio-{uuid4().hex[:12]}",
                )
                self._pipelines[cam_id] = _CameraPipelineState(
                    camera_id=cam_id,
                    source_type=source_type,
                    source_uri=source_uri,
                    loop_enabled=loop_enabled,
                    reader=reader,
                    engine=engine,
                    zones_by_id={zone.zone_id: zone for zone in zones},
                    last_heartbeat_mono=current_mono - self._heartbeat_interval_sec,
                )
                continue

            source_changed = (
                existing.source_type != source_type or existing.source_uri != source_uri
            )
            if source_changed or existing.loop_enabled != loop_enabled:
                existing.reader.stop()
                new_reader = self._create_reader(cam)
                new_reader.start()
                existing.reader = new_reader
                existing.source_type = source_type
                existing.source_uri = source_uri
                existing.loop_enabled = loop_enabled

            existing.zones_by_id = {zone.zone_id: zone for zone in zones}
            if source_changed:
                offline_result = existing.engine.handle_camera_offline(current_mono, current_utc)
                was_online = existing.connectivity == "ONLINE"
                existing.engine = CameraStateEngine(
                    camera_id=cam_id,
                    settings=new_settings,
                    zones=zones,
                    violation_id_factory=lambda: f"vio-{uuid4().hex[:12]}",
                )
                existing.connectivity = "OFFLINE"
                existing.last_frame_at = None
                existing.last_processed_mono = None
                existing.last_infer_mono = None
                existing.fps = 0.0
                existing.pending_events.clear()
                _reset_retry_state(existing)
                if offline_result.slot_transitions or offline_result.violations_ended:
                    existing.pending_events.extend(
                        _step_result_to_events(offline_result, now_utc=current_utc)
                    )
                if was_online:
                    existing.pending_events.append(
                        {
                            "event_id": _new_event_id("con"),
                            "event_type": "CONNECTIVITY_CHANGE",
                            "occurred_at": current_utc,
                            "previous_connectivity": "ONLINE",
                            "new_connectivity": "OFFLINE",
                            "message": (
                                "Camera source changed; transitioned to OFFLINE for reconnection."
                            ),
                        }
                    )
            else:
                update_result = existing.engine.update_config(
                    new_settings,
                    zones,
                    current_mono,
                    current_utc,
                )
                if update_result.violations_ended or update_result.slot_transitions:
                    existing.pending_events.extend(
                        _step_result_to_events(update_result, now_utc=current_utc)
                    )

        self._settings = new_settings
        self._config_version = new_config_version
        raw_db_max_fps = config.get("settings", {}).get("worker_max_fps")
        next_max_fps = _resolve_effective_max_fps(raw_db_max_fps, self._base_max_fps)
        self._min_infer_interval_sec = _fps_to_min_interval_sec(next_max_fps)
        if next_max_fps != self._effective_max_fps:
            self._effective_max_fps = next_max_fps
            LOGGER.info(
                "Updated worker effective max_fps=%s (config_version=%d)",
                "unlimited" if next_max_fps is None else f"{next_max_fps:g}",
                new_config_version,
            )

    def _build_metrics(self, pipeline: _CameraPipelineState) -> dict[str, Any]:
        provider: ExecutionProviderName = self._detector.provider
        return {
            "fps": round(max(0.0, pipeline.fps), 3),
            "inference_ms": round(max(0.0, pipeline.inference_ms), 3),
            "provider": provider,
            "worker_rss_mb": get_process_rss_mb(),
            "last_frame_at": pipeline.last_frame_at,
        }

    def _process_camera(
        self,
        pipeline: _CameraPipelineState,
        current_mono: float,
        current_utc: str,
    ) -> bool:
        config_changed = False

        for sig in pipeline.reader.buffer.drain_signals():
            if sig.kind == "EOF_LOOP_RESET":
                reset_result = pipeline.engine.handle_eof_loop_reset(
                    current_mono,
                    sig.occurred_at,
                )
                pipeline.pending_events.extend(
                    _step_result_to_events(reset_result, now_utc=sig.occurred_at)
                )
                pipeline.pending_events.append(
                    {
                        "event_id": _new_event_id("eof"),
                        "event_type": "EOF_LOOP_RESET",
                        "occurred_at": sig.occurred_at,
                        "loop_count": int(sig.loop_count or 1),
                        "message": mask_rtsp_uri(sig.message),
                    }
                )
            elif sig.kind == "STREAM_ERROR":
                pipeline.pending_events.append(
                    {
                        "event_id": _new_event_id("err"),
                        "event_type": "STREAM_ERROR",
                        "occurred_at": sig.occurred_at,
                        "error_code": sig.error_code or "STREAM_READ_ERROR",
                        "message": mask_rtsp_uri(sig.message),
                    }
                )

        throttled = (
            self._min_infer_interval_sec > 0.0
            and pipeline.last_infer_mono is not None
            and (current_mono - pipeline.last_infer_mono) < self._min_infer_interval_sec
        )

        if not throttled:
            captured = pipeline.reader.buffer.pop_latest()
            if captured is not None:
                pipeline.last_infer_mono = current_mono
                detections = self._detector.detect(captured.frame_bgr)
                pipeline.inference_ms = float(detections.inference_ms)

                if pipeline.connectivity != "ONLINE":
                    prev_conn = pipeline.connectivity
                    pipeline.connectivity = "ONLINE"
                    pipeline.pending_events.append(
                        {
                            "event_id": _new_event_id("con"),
                            "event_type": "CONNECTIVITY_CHANGE",
                            "occurred_at": captured.captured_utc,
                            "previous_connectivity": prev_conn,
                            "new_connectivity": "ONLINE",
                            "message": "Camera stream connected and delivering frames.",
                        }
                    )

                pipeline.last_frame_at = captured.captured_utc
                if pipeline.last_processed_mono is not None:
                    dt = captured.captured_mono - pipeline.last_processed_mono
                    if dt > 1e-4:
                        inst_fps = 1.0 / dt
                        if pipeline.fps <= 0.0:
                            pipeline.fps = inst_fps
                        else:
                            pipeline.fps = 0.7 * pipeline.fps + 0.3 * inst_fps
                pipeline.last_processed_mono = captured.captured_mono

                step_result = pipeline.engine.process_frame_detections(
                    detections.vehicles,
                    captured.captured_mono,
                    captured.captured_utc,
                )
                pipeline.pending_events.extend(
                    _step_result_to_events(
                        step_result,
                        now_utc=captured.captured_utc,
                        frame_bgr=captured.frame_bgr,
                        vehicles=detections.vehicles,
                        persons=detections.persons,
                        zones_by_id=pipeline.zones_by_id,
                        bottom_band_ratio=self._settings.bottom_band_ratio,
                    )
                )

                if pipeline.stream_needed:
                    try:
                        jpeg_bytes = encode_jpeg_bounded(captured.frame_bgr, max_height=720)
                        uploaded = self._reporter.upload_frame(pipeline.camera_id, jpeg_bytes)
                        if not uploaded and (
                            pipeline.last_upload_warn_mono <= 0.0
                            or current_mono - pipeline.last_upload_warn_mono
                            >= _UPLOAD_FAIL_WARN_INTERVAL_SEC
                        ):
                            pipeline.last_upload_warn_mono = current_mono
                            LOGGER.warning(
                                "Upload frame returned non-2xx status for camera_id=%s",
                                pipeline.camera_id,
                            )
                    except Exception as exc:
                        LOGGER.warning(
                            "Failed to upload frame for camera_id=%s type=%s error=%s",
                            pipeline.camera_id,
                            type(exc).__name__,
                            mask_sensitive_text(str(exc)),
                        )
            elif pipeline.connectivity == "ONLINE":
                offline_result = pipeline.engine.check_offline_timeout(current_mono, current_utc)
                if offline_result is not None:
                    pipeline.connectivity = "OFFLINE"
                    pipeline.fps = 0.0
                    pipeline.pending_events.extend(
                        _step_result_to_events(offline_result, now_utc=current_utc)
                    )
                    pipeline.pending_events.append(
                        {
                            "event_id": _new_event_id("con"),
                            "event_type": "CONNECTIVITY_CHANGE",
                            "occurred_at": current_utc,
                            "previous_connectivity": "ONLINE",
                            "new_connectivity": "OFFLINE",
                            "message": "Camera frame timeout exceeded; transitioned to OFFLINE.",
                        }
                    )

        should_heartbeat = (
            current_mono - pipeline.last_heartbeat_mono >= self._heartbeat_interval_sec
        )
        if pipeline.pending_events:
            if current_mono < pipeline.retry_after_mono:
                pipeline.pending_events = _cap_pending_events(pipeline.pending_events)
            else:
                events_to_send = list(pipeline.pending_events)
                offset = 0
                total = len(events_to_send)
                cleared_all = True
                while offset < total:
                    retry_len = len(pipeline.retry_event_ids)
                    if (
                        pipeline.retry_batch_id is not None
                        and pipeline.retry_sequence_no is not None
                        and retry_len > 0
                        and (total - offset) >= retry_len
                        and tuple(
                            str(event.get("event_id", ""))
                            for event in events_to_send[offset : offset + retry_len]
                        )
                        == pipeline.retry_event_ids
                    ):
                        chunk = events_to_send[offset : offset + retry_len]
                        chunk_ids = pipeline.retry_event_ids
                        batch_id = pipeline.retry_batch_id
                        seq_no = pipeline.retry_sequence_no
                    else:
                        chunk = events_to_send[offset : offset + MAX_BATCH_EVENTS]
                        chunk_ids = tuple(str(event.get("event_id", "")) for event in chunk)
                        batch_id = f"bat-{uuid4().hex[:12]}"
                        pipeline.sequence_no += 1
                        seq_no = pipeline.sequence_no
                    try:
                        response = self._reporter.send_event_batch(
                            camera_id=pipeline.camera_id,
                            sequence_no=seq_no,
                            sent_at=current_utc,
                            metrics=self._build_metrics(pipeline),
                            events=chunk,
                            batch_id=batch_id,
                        )
                        pipeline.last_heartbeat_mono = current_mono
                        pipeline.stream_needed = bool(response.get("stream_needed", False))
                        resp_version = int(response.get("config_version", self._config_version))
                        if resp_version != self._config_version:
                            config_changed = True
                        _reset_retry_state(pipeline)
                        offset += len(chunk)
                    except httpx.HTTPStatusError as exc:
                        status = exc.response.status_code
                        if status == 404:
                            LOGGER.warning(
                                "Backend reported camera not found (404) for camera_id=%s; "
                                "clearing stale queue and triggering config sync: %s",
                                pipeline.camera_id,
                                mask_sensitive_text(str(exc)),
                            )
                            pipeline.pending_events.clear()
                            _reset_retry_state(pipeline)
                            config_changed = True
                            cleared_all = False
                            break
                        if status in (400, 413, 422):
                            LOGGER.error(
                                "Dropping permanently rejected worker batch (HTTP %d) "
                                "for camera_id=%s: %s",
                                status,
                                pipeline.camera_id,
                                mask_sensitive_text(str(exc)),
                            )
                            _reset_retry_state(pipeline)
                            offset += len(chunk)
                            continue
                        LOGGER.warning(
                            "Failed to send worker batch (HTTP %d) for camera_id=%s error=%s",
                            status,
                            pipeline.camera_id,
                            mask_sensitive_text(str(exc)),
                        )
                        pipeline.retry_batch_id = batch_id
                        pipeline.retry_sequence_no = seq_no
                        pipeline.retry_event_ids = chunk_ids
                        _schedule_retry_backoff(pipeline, current_mono)
                        pipeline.pending_events = _cap_pending_events(events_to_send[offset:])
                        cleared_all = False
                        break
                    except Exception as exc:
                        LOGGER.warning(
                            "Failed to send worker batch for camera_id=%s type=%s error=%s",
                            pipeline.camera_id,
                            type(exc).__name__,
                            mask_sensitive_text(str(exc)),
                        )
                        pipeline.retry_batch_id = batch_id
                        pipeline.retry_sequence_no = seq_no
                        pipeline.retry_event_ids = chunk_ids
                        _schedule_retry_backoff(pipeline, current_mono)
                        pipeline.pending_events = _cap_pending_events(events_to_send[offset:])
                        cleared_all = False
                        break
                if cleared_all:
                    pipeline.pending_events.clear()
        elif should_heartbeat and current_mono >= pipeline.retry_after_mono:
            pipeline.sequence_no += 1
            try:
                response = self._reporter.send_event_batch(
                    camera_id=pipeline.camera_id,
                    sequence_no=pipeline.sequence_no,
                    sent_at=current_utc,
                    metrics=self._build_metrics(pipeline),
                    events=[],
                    batch_id=f"bat-{uuid4().hex[:12]}",
                )
                pipeline.last_heartbeat_mono = current_mono
                pipeline.stream_needed = bool(response.get("stream_needed", False))
                resp_version = int(response.get("config_version", self._config_version))
                if resp_version != self._config_version:
                    config_changed = True
                _reset_retry_state(pipeline)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 404:
                    LOGGER.warning(
                        "Backend reported camera not found (404) on heartbeat for camera_id=%s; "
                        "triggering config sync: %s",
                        pipeline.camera_id,
                        mask_sensitive_text(str(exc)),
                    )
                    _reset_retry_state(pipeline)
                    config_changed = True
                else:
                    LOGGER.warning(
                        "Failed to send worker heartbeat (HTTP %d) for camera_id=%s error=%s",
                        status,
                        pipeline.camera_id,
                        mask_sensitive_text(str(exc)),
                    )
                    _schedule_retry_backoff(pipeline, current_mono)
            except Exception as exc:
                LOGGER.warning(
                    "Failed to send worker heartbeat for camera_id=%s type=%s error=%s",
                    pipeline.camera_id,
                    type(exc).__name__,
                    mask_sensitive_text(str(exc)),
                )
                _schedule_retry_backoff(pipeline, current_mono)

        return config_changed

    def process_once(self, now_mono: float | None = None, now_utc: str | None = None) -> bool:
        """Process one iteration across active cameras; returns True if config changed."""
        current_mono = time.monotonic() if now_mono is None else now_mono
        current_utc = utc_now_iso() if now_utc is None else now_utc
        config_changed = False

        for pipeline in list(self._pipelines.values()):
            try:
                if self._process_camera(pipeline, current_mono, current_utc):
                    config_changed = True
            except Exception as exc:
                pipeline.pending_events = _cap_pending_events(pipeline.pending_events)
                LOGGER.warning(
                    "Failed to process camera_id=%s type=%s error=%s",
                    pipeline.camera_id,
                    type(exc).__name__,
                    mask_sensitive_text(str(exc)),
                )

        return config_changed

    def run(self) -> int:
        """Main worker loop with startup retry, parent-PID guard, and deterministic cleanup."""
        try:
            synced = False
            backoff_idx = 0
            while not self._stop_event.is_set():
                if self._parent_pid is not None and not is_process_alive(self._parent_pid):
                    LOGGER.info("Parent process pid=%d exited; stopping worker", self._parent_pid)
                    self._stop_event.set()
                    return 0
                try:
                    self.sync_config()
                    synced = True
                    break
                except Exception as exc:
                    delay = _STARTUP_BACKOFF_SEC[backoff_idx]
                    backoff_idx = min(backoff_idx + 1, len(_STARTUP_BACKOFF_SEC) - 1)
                    LOGGER.warning(
                        "Initial sync_config failed type=%s; retrying in %.1fs",
                        type(exc).__name__,
                        delay,
                    )
                    self._stop_event.wait(delay)

            if not synced:
                return 0

            while not self._stop_event.is_set():
                if self._parent_pid is not None and not is_process_alive(self._parent_pid):
                    LOGGER.info("Parent process pid=%d exited; stopping worker", self._parent_pid)
                    self._stop_event.set()
                    break

                try:
                    config_changed = self.process_once()
                    if config_changed:
                        self.sync_config()
                except Exception as exc:
                    LOGGER.warning("Worker iteration error type=%s", type(exc).__name__)

                self._stop_event.wait(self._poll_interval_sec)
            return 0
        finally:
            for pipeline in list(self._pipelines.values()):
                pipeline.reader.stop()
            self._pipelines.clear()
            self._detector.close()
            self._reporter.close()


def _build_detector_from_env() -> ObjectDetector:
    model_raw = os.environ.get("APP_MODEL_PATH", "").strip()
    model_path = Path(model_raw) if model_raw else (REPO_ROOT / "models" / "yolo.onnx")
    input_size_raw = os.environ.get("APP_WORKER_INPUT_SIZE", "").strip()
    input_size: int | None = None
    if input_size_raw:
        try:
            input_size = max(128, int(input_size_raw))
        except ValueError:
            input_size = None

    if model_path.is_file():
        return OnnxYoloDetector(model_path=model_path, input_size=input_size)

    LOGGER.warning("ONNX model file not found at %s; falling back to NullDetector", model_path)
    return NullDetector(provider="CPU")


def main() -> int:
    """Entry point for the isolated CV worker process spawned by WorkerSupervisor."""
    backend_url = os.environ.get("APP_BACKEND_URL", "http://127.0.0.1:8000").strip()
    worker_token = os.environ.get("APP_WORKER_TOKEN", "").strip()
    _configure_worker_logging(worker_token=worker_token)
    worker_id = resolve_worker_id()
    parent_pid_raw = os.environ.get("APP_PARENT_PID", "").strip()
    parent_pid = int(parent_pid_raw) if parent_pid_raw.isdigit() else None

    if not worker_token:
        LOGGER.error("APP_WORKER_TOKEN is required to start cv_worker")
        return 1

    reporter = WorkerReporter(
        backend_url=backend_url,
        worker_token=worker_token,
        worker_id=worker_id,
    )
    detector = _build_detector_from_env()
    max_fps = resolve_worker_max_fps(detector.provider)
    LOGGER.info(
        "Starting cv_worker worker_id=%s provider=%s max_fps=%s",
        worker_id,
        detector.provider,
        "unlimited" if max_fps is None else f"{max_fps:g}",
    )
    app = CVWorkerApp(
        reporter=reporter,
        detector=detector,
        parent_pid=parent_pid,
        max_fps=max_fps,
    )

    def _handle_signal(_signum: int, _frame: Any) -> None:
        app.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
