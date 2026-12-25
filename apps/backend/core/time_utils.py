"""UTC timestamp helpers adhering to ISO-8601 contract format."""

from __future__ import annotations

import re
from datetime import UTC, datetime

_UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def utc_now_iso() -> str:
    """Return current UTC timestamp rounded to whole seconds with 'Z' suffix."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_utc_timestamp(value: str) -> str:
    """Validate strict ISO-8601 UTC format and calendar date/time validity."""
    if not isinstance(value, str) or not _UTC_ISO_RE.match(value):
        raise ValueError("Timestamp must match YYYY-MM-DDTHH:MM:SSZ.")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ValueError("Timestamp is not a valid calendar date/time.") from exc
    return value


def parse_utc_epoch(ts: str) -> float | None:
    """Parse canonical ISO-8601 UTC timestamp to POSIX seconds."""
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except (TypeError, ValueError):
        return None


def compute_duration_sec(started_at: str, ended_at: str, fallback: int) -> int:
    """Compute non-negative violation duration in whole seconds."""
    start_s = parse_utc_epoch(started_at)
    end_s = parse_utc_epoch(ended_at)
    if start_s is None or end_s is None:
        return max(0, fallback)
    return max(0, fallback, int(end_s - start_s))
