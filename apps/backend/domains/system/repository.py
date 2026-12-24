"""SQLite repository for system health aggregation and camera status logs."""

from __future__ import annotations

import base64
import json
from typing import Any

from ...core.db import DatabaseManager
from ...core.errors import AppError
from ...core.snapshot_storage import SnapshotStorage
from ...core.supervisor import WorkerSupervisor
from ...core.time_utils import utc_now_iso


def encode_log_cursor(occurred_at: str, log_id: int) -> str:
    raw = json.dumps([occurred_at, log_id], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_log_cursor(cursor: str) -> tuple[str, int]:
    padded = cursor + "=" * ((4 - len(cursor) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if (
            isinstance(payload, list)
            and len(payload) == 2
            and isinstance(payload[0], str)
            and payload[0].strip()
            and not isinstance(payload[1], bool)
            and isinstance(payload[1], int)
            and payload[1] >= 1
        ):
            return (payload[0], payload[1])
    except Exception:
        pass
    raise AppError(
        status_code=400,
        error_code="BAD_REQUEST",
        message="Invalid pagination cursor.",
        details=[{"field": "cursor", "reason": "Malformed cursor token."}],
    )


class SystemRepository:
    def __init__(
        self,
        db: DatabaseManager,
        supervisor: WorkerSupervisor,
        snapshot_storage: SnapshotStorage,
    ) -> None:
        self._db = db
        self._supervisor = supervisor
        self._snapshot_storage = snapshot_storage

    def get_system_health(self) -> dict[str, Any]:
        with self._db.connection() as conn:
            settings_row = conn.execute(
                "SELECT snapshot_quota_mb, config_version FROM system_settings WHERE id = 1"
            ).fetchone()
            camera_rows = conn.execute(
                """
                SELECT camera_id, name, enabled, connectivity,
                       last_frame_at, last_heartbeat_at, last_error_message
                FROM cameras
                WHERE deleted_at IS NULL
                ORDER BY created_at ASC, camera_id ASC
                """
            ).fetchall()

        quota_mb = int(settings_row["snapshot_quota_mb"]) if settings_row is not None else 500
        config_version = int(settings_row["config_version"]) if settings_row is not None else 1
        active_cameras = sum(1 for row in camera_rows if int(row["enabled"]) == 1)
        runtime = self._supervisor.get_runtime_snapshot()

        cameras: list[dict[str, Any]] = []
        for row in camera_rows:
            cam_id = str(row["camera_id"])
            fps, inference_ms = self._supervisor.get_camera_metrics(cam_id)
            cameras.append(
                {
                    "camera_id": cam_id,
                    "name": str(row["name"]),
                    "enabled": bool(row["enabled"]),
                    "connectivity": str(row["connectivity"]),
                    "fps": fps,
                    "inference_ms": inference_ms,
                    "last_frame_at": row["last_frame_at"],
                    "last_heartbeat_at": row["last_heartbeat_at"],
                    "last_error_message": row["last_error_message"],
                }
            )

        return {
            "worker_status": self._supervisor.get_worker_status(active_cameras),
            "worker_pid": runtime["worker_pid"],
            "worker_rss_mb": runtime["worker_rss_mb"],
            "execution_provider": runtime["execution_provider"],
            "snapshot_storage_used_mb": self._snapshot_storage.get_storage_used_mb(self._db),
            "snapshot_quota_mb": quota_mb,
            "config_version": config_version,
            "server_time": utc_now_iso(),
            "cameras": cameras,
        }

    def list_system_logs(
        self,
        *,
        camera_id: str | None = None,
        event_type: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        conditions: list[str] = []
        params: list[Any] = []
        if camera_id is not None:
            conditions.append("camera_id = ?")
            params.append(camera_id)
        if event_type is not None:
            conditions.append("event_type = ?")
            params.append(event_type)
        if cursor is not None:
            c_occurred_at, c_log_id = decode_log_cursor(cursor)
            conditions.append("(occurred_at < ? OR (occurred_at = ? AND log_id < ?))")
            params.extend([c_occurred_at, c_occurred_at, c_log_id])

        sql = """
            SELECT log_id, camera_id, event_type, previous_connectivity,
                   new_connectivity, message, occurred_at
            FROM camera_status_logs
        """
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY occurred_at DESC, log_id DESC LIMIT ?"
        params.append(limit + 1)

        with self._db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        items = [
            {
                "log_id": int(row["log_id"]),
                "camera_id": row["camera_id"],
                "event_type": str(row["event_type"]),
                "previous_connectivity": row["previous_connectivity"],
                "new_connectivity": row["new_connectivity"],
                "message": str(row["message"]),
                "occurred_at": str(row["occurred_at"]),
            }
            for row in page_rows
        ]
        next_cursor = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_log_cursor(last["occurred_at"], last["log_id"])

        return {
            "items": items,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_more": has_more,
            },
        }
