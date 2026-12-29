"""Runtime FPS policy, worker identity resolution, and secret-masking logging helpers."""

from __future__ import annotations

import logging
import math
import os
import re
import time
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from .detector import ExecutionProviderName
from .ingestion import mask_rtsp_uri

__all__ = [
    "DEFAULT_CPU_MAX_FPS",
    "mask_sensitive_text",
    "resolve_worker_id",
    "resolve_worker_max_fps",
]

DEFAULT_CPU_MAX_FPS = 1.5
_UNLIMITED_FPS_VALUES = frozenset({"0", "none", "off", "unlimited"})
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
