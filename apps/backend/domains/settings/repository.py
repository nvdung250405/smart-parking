"""SQLite repository for global system_settings (single-row id = 1)."""

from __future__ import annotations

import sqlite3
from typing import Any

from ...core.db import DatabaseManager
from ...core.time_utils import utc_now_iso
from .schemas import SystemSettingsUpdateRequest

_SELECT_COLUMNS = """
    ttl_days,
    debounce_occupied_sec,
    debounce_empty_sec,
    grace_period_sec,
    default_violation_threshold_sec,
    camera_offline_timeout_sec,
    bottom_band_ratio,
    snapshot_quota_mb,
    worker_max_fps,
    config_version,
    lan_readonly_enabled,
    updated_at
"""


def _row_to_settings(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "ttl_days": int(row["ttl_days"]),
        "debounce_occupied_sec": int(row["debounce_occupied_sec"]),
        "debounce_empty_sec": int(row["debounce_empty_sec"]),
        "grace_period_sec": int(row["grace_period_sec"]),
        "default_violation_threshold_sec": int(row["default_violation_threshold_sec"]),
        "camera_offline_timeout_sec": int(row["camera_offline_timeout_sec"]),
        "bottom_band_ratio": float(row["bottom_band_ratio"]),
        "snapshot_quota_mb": int(row["snapshot_quota_mb"]),
        "worker_max_fps": (
            float(row["worker_max_fps"]) if row["worker_max_fps"] is not None else None
        ),
        "config_version": int(row["config_version"]),
        "lan_readonly_enabled": bool(row["lan_readonly_enabled"]),
        "updated_at": str(row["updated_at"]),
    }


class SettingsRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_settings(self) -> dict[str, Any]:
        with self._db.connection() as conn:
            # _SELECT_COLUMNS is a module-level static column list constant.
            row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM system_settings WHERE id = 1"  # nosec B608
            ).fetchone()
        if row is None:
            raise RuntimeError("Required system_settings row (id=1) is missing.")
        return _row_to_settings(row)

    def update_settings(self, payload: SystemSettingsUpdateRequest) -> dict[str, Any]:
        now = utc_now_iso()
        updates: dict[str, Any] = {}
        for field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if field_name == "lan_readonly_enabled":
                updates[field_name] = 1 if value else 0
            else:
                updates[field_name] = value

        # Column names originate strictly from validated SystemSettingsUpdateRequest fields.
        set_clauses = [f"{col} = ?" for col in updates]
        set_clauses.extend(["config_version = config_version + 1", "updated_at = ?"])
        params = [*updates.values(), now]

        with self._db.write_transaction() as conn:
            conn.execute(
                f"UPDATE system_settings SET {', '.join(set_clauses)} WHERE id = 1",  # nosec B608
                params,
            )
            # _SELECT_COLUMNS is a module-level static column list constant.
            row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM system_settings WHERE id = 1"  # nosec B608
            ).fetchone()
        if row is None:
            raise RuntimeError("Required system_settings row (id=1) is missing.")
        result = _row_to_settings(row)
        self._db.set_lan_readonly_cache(bool(result["lan_readonly_enabled"]))
        return result
