"""Privacy-by-design snapshot storage with TTL expiration and FIFO quota cleanup."""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
from pathlib import Path
from uuid import uuid4

from .db import DatabaseManager
from .errors import AppError

MAX_JPEG_BYTES = 512 * 1024
_JPEG_MAGIC = b"\xff\xd8\xff"
_SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


def validate_and_decode_jpeg(image_base64: str, max_bytes: int = MAX_JPEG_BYTES) -> bytes:
    """Strictly decode base64 image payload and verify JPEG magic bytes and size."""
    try:
        raw = base64.b64decode(image_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AppError(
            status_code=422,
            error_code="VALIDATION_ERROR",
            message="Invalid base64 image payload.",
            details=[{"field": "snapshot.image_base64", "reason": "Must be valid base64."}],
        ) from exc

    if not raw:
        raise AppError(
            status_code=422,
            error_code="VALIDATION_ERROR",
            message="Snapshot image payload must not be empty.",
            details=[{"field": "snapshot.image_base64", "reason": "Decoded image is empty."}],
        )
    if len(raw) > max_bytes:
        raise AppError(
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
            message="Snapshot JPEG exceeds allowed size limit.",
        )
    if not raw.startswith(_JPEG_MAGIC):
        raise AppError(
            status_code=422,
            error_code="VALIDATION_ERROR",
            message="Snapshot image must be valid JPEG bytes.",
            details=[{"field": "snapshot.image_base64", "reason": "Missing JPEG header bytes."}],
        )
    return raw


class SnapshotStorage:
    """Manages anonymized snapshot JPEG files alongside SQLite TTL and FIFO rules."""

    def __init__(self, snapshots_dir: Path) -> None:
        self.snapshots_dir = Path(snapshots_dir)

    def _safe_target_path(self, snapshot_id: str) -> Path:
        if not snapshot_id or not _SAFE_ID_PATTERN.match(snapshot_id):
            raise AppError(
                status_code=422,
                error_code="VALIDATION_ERROR",
                message="Invalid snapshot identifier.",
                details=[{"field": "snapshot_id", "reason": "Contains disallowed characters."}],
            )
        root = self.snapshots_dir.resolve()
        candidate = (root / f"{snapshot_id}.jpg").resolve()
        if candidate.parent != root:
            raise AppError(
                status_code=422,
                error_code="VALIDATION_ERROR",
                message="Invalid snapshot identifier.",
            )
        return candidate

    def save_anonymized_snapshot(self, snapshot_id: str, jpeg_bytes: bytes) -> tuple[str, int]:
        """Write anonymized JPEG atomically under snapshots_dir/<snapshot_id>.jpg."""
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        dest = self._safe_target_path(snapshot_id)
        tmp = dest.with_name(f"{dest.stem}.{uuid4().hex[:8]}.jpg.tmp")
        tmp.write_bytes(jpeg_bytes)
        os.replace(tmp, dest)
        return (str(dest), len(jpeg_bytes))

    def resolve_active_path(self, file_path: str | None) -> Path | None:
        """Resolve an ACTIVE snapshot file path strictly within snapshots_dir."""
        if not file_path:
            return None
        try:
            root = self.snapshots_dir.resolve()
            candidate = Path(file_path).resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            return None
        return candidate if candidate.is_file() else None

    def delete_file(self, file_path: str | None) -> None:
        """Remove a snapshot file safely if it lives inside snapshots_dir."""
        if not file_path:
            return
        try:
            root = self.snapshots_dir.resolve()
            candidate = Path(file_path).resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            return
        candidate.unlink(missing_ok=True)

    def _sweep_temp_files(self) -> None:
        if not self.snapshots_dir.is_dir():
            return
        for tmp_file in self.snapshots_dir.glob("*.jpg.tmp"):
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                continue

    def sweep_orphan_files(self, db: DatabaseManager) -> int:
        """Delete *.jpg files on disk that do not match any ACTIVE snapshot row in SQLite."""
        self._sweep_temp_files()
        if not self.snapshots_dir.is_dir() or not db.db_path.is_file():
            return 0
        with db.connection() as conn:
            rows = conn.execute(
                """
                SELECT file_path
                FROM snapshots
                WHERE storage_status = 'ACTIVE' AND file_path IS NOT NULL
                """
            ).fetchall()

        active_paths: set[Path] = set()
        for row in rows:
            try:
                active_paths.add(Path(str(row["file_path"])).resolve())
            except OSError:
                continue

        removed = 0
        root = self.snapshots_dir.resolve()
        for jpg_file in root.glob("*.jpg"):
            try:
                resolved = jpg_file.resolve()
                resolved.relative_to(root)
            except (OSError, ValueError):
                continue
            if resolved not in active_paths:
                try:
                    resolved.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    continue
        return removed

    def enforce_ttl(self, db: DatabaseManager, now_utc: str) -> int:
        """Delete physical files of expired ACTIVE snapshots while preserving violations."""
        files_to_delete: list[str | None] = []
        with db.write_transaction() as conn:
            expired_rows = conn.execute(
                """
                SELECT snapshot_id, file_path
                FROM snapshots
                WHERE storage_status = 'ACTIVE' AND expires_at <= ?
                """,
                (now_utc,),
            ).fetchall()
            for row in expired_rows:
                files_to_delete.append(row["file_path"])
                conn.execute(
                    """
                    UPDATE snapshots
                    SET storage_status = 'DELETED_TTL',
                        file_path = NULL,
                        file_size_bytes = 0,
                        deleted_at = ?
                    WHERE snapshot_id = ?
                    """,
                    (now_utc, row["snapshot_id"]),
                )

        for file_path in files_to_delete:
            self.delete_file(file_path)
        self._sweep_temp_files()
        return len(files_to_delete)

    def enforce_quota(
        self,
        db: DatabaseManager,
        quota_mb: int,
        now_utc: str,
        logger: logging.Logger,
    ) -> int:
        """Evict oldest ACTIVE snapshots FIFO until total size fits within quota_mb."""
        max_bytes = max(0, quota_mb) * 1024 * 1024
        files_to_delete: list[str | None] = []
        with db.write_transaction() as conn:
            rows = conn.execute(
                """
                SELECT snapshot_id, file_path, file_size_bytes
                FROM snapshots
                WHERE storage_status = 'ACTIVE'
                ORDER BY captured_at ASC, snapshot_id ASC
                """
            ).fetchall()
            total_bytes = sum(int(row["file_size_bytes"]) for row in rows)
            if total_bytes > max_bytes:
                for row in rows:
                    if total_bytes <= max_bytes:
                        break
                    size = int(row["file_size_bytes"])
                    files_to_delete.append(row["file_path"])
                    conn.execute(
                        """
                        UPDATE snapshots
                        SET storage_status = 'DELETED_QUOTA',
                            file_path = NULL,
                            file_size_bytes = 0,
                            deleted_at = ?
                        WHERE snapshot_id = ?
                        """,
                        (now_utc, row["snapshot_id"]),
                    )
                    total_bytes -= size

        if not files_to_delete:
            self._sweep_temp_files()
            return 0

        for file_path in files_to_delete:
            self.delete_file(file_path)
        self._sweep_temp_files()

        logger.warning(
            "Snapshot quota exceeded (%d MB); evicted %d oldest snapshot(s) via FIFO",
            quota_mb,
            len(files_to_delete),
        )
        return len(files_to_delete)

    @staticmethod
    def get_storage_used_mb(db: DatabaseManager) -> float:
        """Return total ACTIVE snapshot storage size in MiB rounded to 3 decimals."""
        if not db.db_path.is_file():
            return 0.0
        with db.connection() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(file_size_bytes), 0) AS total_bytes
                FROM snapshots
                WHERE storage_status = 'ACTIVE'
                """
            ).fetchone()
        total_bytes = int(row["total_bytes"]) if row is not None else 0
        return round(total_bytes / (1024 * 1024), 3)
