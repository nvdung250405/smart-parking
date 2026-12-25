"""UTC timestamp helpers adhering to ISO-8601 contract format."""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now_iso() -> str:
    """Return current UTC timestamp rounded to whole seconds with 'Z' suffix."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
