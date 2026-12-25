"""Source URI allowlist validation and RTSP password masking helpers."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from ...core.errors import AppError
from ...core.logging import mask_sensitive_text

ALLOWED_RTSP_SCHEMES = frozenset({"rtsp", "rtsps"})
ALLOWED_VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".avi"})


def _reject_uri(reason: str) -> AppError:
    return AppError(
        status_code=422,
        error_code="VALIDATION_ERROR",
        message="Invalid camera source URI.",
        details=[{"field": "source_uri", "reason": reason}],
    )


def _extract_basename(uri: str) -> str:
    return uri.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def validate_source_uri(source_type: str, source_uri: str) -> str:
    """Validate source_uri against strict RTSP or local video file allowlists."""
    cleaned = source_uri.strip()
    if not cleaned:
        raise _reject_uri("source_uri must not be empty.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise _reject_uri("source_uri must not contain control characters.")

    if source_type == "RTSP":
        if any(ch.isspace() for ch in cleaned):
            raise _reject_uri("RTSP source_uri must not contain whitespace.")
        try:
            parsed = urlsplit(cleaned)
        except ValueError as exc:
            raise _reject_uri("RTSP source_uri is malformed.") from exc
        if parsed.scheme.lower() not in ALLOWED_RTSP_SCHEMES:
            raise _reject_uri("RTSP source_uri must use rtsp:// or rtsps:// scheme.")
        if parsed.fragment or "#" in cleaned:
            raise _reject_uri("RTSP source_uri must not contain unescaped '#' fragments.")
        if not parsed.hostname:
            raise _reject_uri("RTSP source_uri must include a valid hostname.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise _reject_uri("RTSP source_uri contains an invalid port.") from exc
        if port is not None and not (1 <= port <= 65535):
            raise _reject_uri("RTSP source_uri port must be between 1 and 65535.")
        return cleaned

    if source_type == "VIDEO_FILE":
        if "://" in cleaned:
            raise _reject_uri("VIDEO_FILE source_uri must be a local file path without URL scheme.")
        basename = _extract_basename(cleaned)
        stem, ext = os.path.splitext(basename)
        if not stem or ext.lower() not in ALLOWED_VIDEO_EXTENSIONS:
            raise _reject_uri("VIDEO_FILE source_uri must end with .mp4, .mkv, or .avi.")
        return cleaned

    raise AppError(
        status_code=422,
        error_code="VALIDATION_ERROR",
        message="Unsupported camera source type.",
        details=[{"field": "source_type", "reason": "Must be RTSP or VIDEO_FILE."}],
    )


def mask_source_uri(source_type: str, source_uri: str) -> str:
    """Mask RTSP/RTSPS credentials before returning URIs through API responses."""
    if source_type == "RTSP":
        return mask_sensitive_text(source_uri)
    return source_uri
