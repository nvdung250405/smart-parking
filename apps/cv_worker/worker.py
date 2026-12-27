"""Isolated single-process CV worker coordinator with parent-PID guard."""

from __future__ import annotations

import ctypes
import logging
import math
import os
import re
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import numpy as np

from .detector import ExecutionProviderName, NullDetector, ObjectDetector, OnnxYoloDetector
from .ingestion import CameraStreamReader, mask_rtsp_uri
from .privacy import build_anonymized_snapshot_payload, encode_jpeg_bounded
from .reporter import WorkerReporter
from .spatial import (
    NormalizedBBox,
    VehicleDetection,
    find_occupying_vehicle_bboxes,
    validate_normalized_polygon,
)
from .state_engine import (
    CameraStateEngine,
    EngineSettings,
    EngineStepResult,
    ZoneDefinition,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
LOGGER = logging.getLogger("smart_parking.cv_worker")

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_STARTUP_BACKOFF_SEC = (0.2, 0.5, 1.0, 2.0)
_BATCH_RETRY_BACKOFF_SEC = (0.5, 1.0, 2.0, 5.0)
_UPLOAD_FAIL_WARN_INTERVAL_SEC = 5.0
MAX_BATCH_EVENTS = 100
MAX_PENDING_EVENTS = 500
DEFAULT_CPU_MAX_FPS = 1.5
_UNLIMITED_FPS_VALUES = frozenset({"0", "none", "off", "unlimited"})
_WIN32_DLL_LOCK = threading.Lock()
_WIN32_KERNEL32: Any = None
_WIN32_PSAPI: Any = None
_TOKEN_HEADER_PATTERN = re.compile(
    r"(?i)(x-worker-token|x-shutdown-token|x-api-key|authorization|app_worker_token)"
    r"(\s*[:=]\s*)(\S+)"
)
_TOKEN_QUERY_PATTERN = re.compile(r"(?i)([?&](?:t|token|api_key)=)[^&\s]+")


def mask_sensitive_text(text: str) -> str:
    """Mask RTSP credentials and internal auth tokens before logging."""
    masked = mask_rtsp_uri(text)
    masked = _TOKEN_HEADER_PATTERN.sub(r"\1\2***", masked)
    masked = _TOKEN_QUERY_PATTERN.sub(r"\1***", masked)
    return masked


def resolve_worker_id(env: Mapping[str, str] | None = None) -> str:
    """Resolve non-empty worker ID from environment or generate a random fallback."""
    source = os.environ if env is None else env
    return source.get("APP_WORKER_ID", "").strip() or f"wrk-{uuid4().hex[:8]}"


def resolve_worker_max_fps(
    provider: ExecutionProviderName,
    env: Mapping[str, str] | None = None,
) -> float | None:
    """Resolve per-camera max inference FPS from APP_WORKER_MAX_FPS or provider default."""
    source = os.environ if env is None else env
    raw_val = source.get("APP_WORKER_MAX_FPS")
    if raw_val is None:
        for key, value in source.items():
            if key.upper() == "APP_WORKER_MAX_FPS":
                raw_val = value
                break
    cleaned = (raw_val or "").strip().lower()
    if cleaned in _UNLIMITED_FPS_VALUES:
        return None
    if cleaned:
        try:
            parsed = float(cleaned)
        except ValueError:
            parsed = float("nan")
        if math.isfinite(parsed):
            return None if parsed <= 0.0 else parsed
    return DEFAULT_CPU_MAX_FPS if provider == "CPU" else None


def _fps_to_min_interval_sec(max_fps: float | None) -> float:
    """Convert positive finite max_fps into minimum interval seconds, else 0.0."""
    if max_fps is not None and math.isfinite(max_fps) and max_fps > 0.0:
        return 1.0 / float(max_fps)
    return 0.0


def _resolve_effective_max_fps(
    db_worker_max_fps: Any,
    base_max_fps: float | None,
) -> float | None:
    """Resolve runtime max_fps with precedence: SQLite/UI (!= None) > env/provider base."""
    if db_worker_max_fps is None or isinstance(db_worker_max_fps, bool):
        return base_max_fps
    try:
        val = float(db_worker_max_fps)
    except (TypeError, ValueError):
        return base_max_fps
    if not math.isfinite(val):
        return base_max_fps
    return None if val <= 0.0 else val


def _cap_pending_events(
    events: list[dict[str, Any]],
    max_events: int = MAX_PENDING_EVENTS,
) -> list[dict[str, Any]]:
    """Bound queued events while evicting oldest VIOLATION_UPDATED heartbeats first."""
    if len(events) <= max_events:
        return list(events)
    excess = len(events) - max_events
    drop_indices: set[int] = set()
    for idx, event in enumerate(events):
        if excess <= 0:
            break
        if event.get("event_type") == "VIOLATION_UPDATED":
            drop_indices.add(idx)
            excess -= 1
    kept = [event for idx, event in enumerate(events) if idx not in drop_indices]
    if len(kept) > max_events:
        return kept[-max_events:]
    return kept


def utc_now_iso() -> str:
    """Return current UTC timestamp rounded to whole seconds with trailing 'Z'."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _get_win32_kernel32() -> Any:
    if sys.platform != "win32":
        raise RuntimeError("_get_win32_kernel32 is only supported on Windows.")
    global _WIN32_KERNEL32
    if _WIN32_KERNEL32 is not None:
        return _WIN32_KERNEL32
    with _WIN32_DLL_LOCK:
        if _WIN32_KERNEL32 is None:
            from ctypes import wintypes

            dll = ctypes.WinDLL("kernel32", use_last_error=True)
            dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            dll.OpenProcess.restype = wintypes.HANDLE
            dll.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            dll.GetExitCodeProcess.restype = wintypes.BOOL
            dll.CloseHandle.argtypes = [wintypes.HANDLE]
            dll.CloseHandle.restype = wintypes.BOOL
            dll.GetCurrentProcess.argtypes = []
            dll.GetCurrentProcess.restype = wintypes.HANDLE
            _WIN32_KERNEL32 = dll
    return _WIN32_KERNEL32


def _get_win32_psapi() -> Any:
    if sys.platform != "win32":
        raise RuntimeError("_get_win32_psapi is only supported on Windows.")
    global _WIN32_PSAPI
    if _WIN32_PSAPI is not None:
        return _WIN32_PSAPI
    with _WIN32_DLL_LOCK:
        if _WIN32_PSAPI is None:
            from ctypes import wintypes

            dll = ctypes.WinDLL("psapi", use_last_error=True)
            dll.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            dll.GetProcessMemoryInfo.restype = wintypes.BOOL
            _WIN32_PSAPI = dll
    return _WIN32_PSAPI


def is_process_alive(pid: int) -> bool:
    """Return True iff the given OS process ID is currently running."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        from ctypes import wintypes

        kernel32 = _get_win32_kernel32()
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok) and int(exit_code.value) == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def get_process_rss_mb() -> float:
    """Return resident set size (RSS) of the current worker process in MiB."""
    try:
        if sys.platform == "win32":
            kernel32 = _get_win32_kernel32()
            psapi = _get_win32_psapi()

            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / (1024 * 1024), 3)
            return 0.0

        status_path = Path("/proc/self/status")
        if status_path.is_file():
            for line in status_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(float(parts[1]) / 1024.0, 3)

        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
        return round(float(usage) / divisor, 3)
    except Exception:
        return 0.0


def _new_event_id(prefix: str = "evt") -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def _build_engine_settings(raw: dict[str, Any]) -> EngineSettings:
    return EngineSettings(
        debounce_occupied_sec=float(raw["debounce_occupied_sec"]),
        debounce_empty_sec=float(raw["debounce_empty_sec"]),
        grace_period_sec=float(raw["grace_period_sec"]),
        default_violation_threshold_sec=int(raw["default_violation_threshold_sec"]),
        camera_offline_timeout_sec=float(raw["camera_offline_timeout_sec"]),
        bottom_band_ratio=float(raw["bottom_band_ratio"]),
    )


def _build_zone_definitions(raw_zones: list[dict[str, Any]]) -> list[ZoneDefinition]:
    zones: list[ZoneDefinition] = []
    for item in raw_zones:
        zones.append(
            ZoneDefinition(
                zone_id=str(item["zone_id"]),
                label=str(item["label"]),
                zone_type=item["zone_type"],
                polygon=validate_normalized_polygon(item["polygon"]),
                violation_threshold_sec=item["violation_threshold_sec"],
            )
        )
    return zones


def _step_result_to_events(
    result: EngineStepResult,
    *,
    now_utc: str,
    frame_bgr: np.ndarray | None = None,
    vehicles: Sequence[VehicleDetection] = (),
    persons: Sequence[NormalizedBBox] = (),
    zones_by_id: Mapping[str, ZoneDefinition] | None = None,
    bottom_band_ratio: float = 0.25,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if result.slot_transitions:
        events.append(
            {
                "event_id": _new_event_id("slt"),
                "event_type": "SLOT_STATES_SYNC",
                "occurred_at": now_utc,
                "slots": [
                    {
                        "zone_id": item.zone_id,
                        "status": item.status,
                        "confidence": item.confidence,
                        "updated_at": item.updated_at,
                    }
                    for item in result.slot_transitions
                ],
            }
        )

    for opened in result.violations_opened:
        if frame_bgr is None:
            continue
        snapshot_id = f"snp-{uuid4().hex[:12]}"
        zone = zones_by_id.get(opened.zone_id) if zones_by_id is not None else None
        violation_zone_polygon = zone.polygon if zone is not None else None
        violation_label = zone.label if zone is not None else None
        offending_bboxes: tuple[NormalizedBBox, ...] = ()
        if zone is not None and vehicles:
            offending_bboxes = find_occupying_vehicle_bboxes(
                zone.polygon,
                vehicles,
                bottom_band_ratio=bottom_band_ratio,
            )
        snapshot = build_anonymized_snapshot_payload(
            frame_bgr=frame_bgr,
            vehicles=vehicles,
            persons=persons,
            snapshot_id=snapshot_id,
            captured_at=now_utc,
            violation_zone_polygon=violation_zone_polygon,
            offending_bboxes=offending_bboxes,
            violation_label=violation_label,
        )
        events.append(
            {
                "event_id": _new_event_id("vio"),
                "event_type": "VIOLATION_OPENED",
                "occurred_at": now_utc,
                "violation_id": opened.violation_id,
                "zone_id": opened.zone_id,
                "started_at": opened.started_at,
                "detected_at": opened.detected_at,
                "duration_sec": opened.duration_sec,
                "snapshot": snapshot,
            }
        )

    for updated in result.violations_updated:
        events.append(
            {
                "event_id": _new_event_id("upd"),
                "event_type": "VIOLATION_UPDATED",
                "occurred_at": updated.occurred_at,
                "violation_id": updated.violation_id,
                "zone_id": updated.zone_id,
                "duration_sec": updated.duration_sec,
            }
        )

    for ended in result.violations_ended:
        events.append(
            {
                "event_id": _new_event_id("end"),
                "event_type": "VIOLATION_ENDED",
                "occurred_at": ended.occurred_at,
                "violation_id": ended.violation_id,
                "zone_id": ended.zone_id,
                "ended_at": ended.ended_at,
                "termination_reason": ended.termination_reason,
                "duration_sec": ended.duration_sec,
            }
        )

    return events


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


class _WorkerSecretMaskingFormatter(logging.Formatter):
    """Logging formatter that redacts RTSP credentials and worker tokens from all log output."""

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = None,
        *,
        worker_token: str = "",
    ) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self.converter = time.gmtime
        self._worker_token = worker_token.strip()

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        masked = mask_sensitive_text(rendered)
        if self._worker_token:
            masked = masked.replace(self._worker_token, "***")
        return masked


def _configure_worker_logging(worker_token: str = "") -> logging.Handler:
    handler = logging.StreamHandler()
    handler.setFormatter(
        _WorkerSecretMaskingFormatter(
            fmt="%(asctime)sZ %(levelname)s %(name)s %(message)s",
            worker_token=worker_token,
        )
    )
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(handler)
    return handler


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
