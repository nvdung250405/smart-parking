"""Single-Writer SQLite WAL database manager."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import DEFAULT_SCHEMA_PATH


class DatabaseManager:
    """Manages SQLite connections with mandatory PRAGMAs and serialized writes."""

    def __init__(self, db_path: Path, schema_path: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.schema_path = Path(schema_path) if schema_path is not None else DEFAULT_SCHEMA_PATH
        self._write_lock = threading.RLock()
        self._lan_readonly_cache: bool | None = None
        self._offline_timeout_cache: float | None = None
        self._camera_enabled_cache: dict[str, bool] | None = None

    def connect(self) -> sqlite3.Connection:
        """Open a new SQLite connection enforcing FK constraints, busy_timeout, and sync."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA temp_store = MEMORY;")
            conn.execute("PRAGMA cache_size = -8000;")
        except Exception:
            conn.close()
            raise
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a short-lived connection and close it cleanly on exit."""
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize write access via RLock and wrap statements in BEGIN IMMEDIATE."""
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                yield conn
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            finally:
                conn.close()

    @staticmethod
    def _ensure_migrations(conn: sqlite3.Connection) -> None:
        """Apply idempotent additive migrations for pre-existing databases."""
        columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(system_settings)").fetchall()
        }
        if columns and "worker_max_fps" not in columns:
            conn.execute(
                """
                ALTER TABLE system_settings
                ADD COLUMN worker_max_fps REAL DEFAULT NULL
                CHECK (
                    worker_max_fps IS NULL
                    OR worker_max_fps = 0.0
                    OR (worker_max_fps >= 0.5 AND worker_max_fps <= 30.0)
                );
                """
            )

    def initialize(self) -> None:
        """Apply schema.sql idempotently and verify required default seed rows."""
        schema_sql = self.schema_path.read_text(encoding="utf-8")
        with self._write_lock:
            with self.connection() as conn:
                conn.execute("PRAGMA journal_mode = WAL;")
                self._ensure_migrations(conn)
                conn.executescript(schema_sql)
                # Re-assert per-connection PRAGMAs after executescript.
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA foreign_keys = ON;")
                conn.execute("PRAGMA busy_timeout = 5000;")
                self._ensure_migrations(conn)
                lot_row = conn.execute(
                    "SELECT 1 FROM parking_lots WHERE lot_id = ?",
                    ("default-lot",),
                ).fetchone()
                settings_row = conn.execute(
                    """
                    SELECT lan_readonly_enabled, camera_offline_timeout_sec
                    FROM system_settings
                    WHERE id = 1
                    """,
                ).fetchone()
                if lot_row is None or settings_row is None:
                    raise RuntimeError("Required SQLite seed rows are missing after initialize()")
                self._lan_readonly_cache = bool(settings_row["lan_readonly_enabled"])
                self._offline_timeout_cache = float(settings_row["camera_offline_timeout_sec"])
                self._camera_enabled_cache = None

    def check_ready(self) -> tuple[bool, int, int]:
        """Verify database reachability and return (ready, active_cameras, online_cameras)."""
        if not self.db_path.is_file():
            return (False, 0, 0)
        try:
            with self.connection() as conn:
                conn.execute("SELECT 1").fetchone()
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS active_cameras,
                        COALESCE(
                            SUM(CASE WHEN connectivity = 'ONLINE' THEN 1 ELSE 0 END),
                            0
                        ) AS online_cameras
                    FROM cameras
                    WHERE deleted_at IS NULL AND enabled = 1
                    """
                ).fetchone()
                if row is None:
                    return (False, 0, 0)
                return (True, int(row["active_cameras"]), int(row["online_cameras"]))
        except (sqlite3.Error, OSError):
            return (False, 0, 0)

    @staticmethod
    def bump_config_version(conn: sqlite3.Connection, updated_at: str) -> int:
        """Increment global config_version inside an active write transaction."""
        row = conn.execute(
            """
            UPDATE system_settings
            SET config_version = config_version + 1,
                updated_at = ?
            WHERE id = 1
            RETURNING config_version
            """,
            (updated_at,),
        ).fetchone()
        if row is None:
            raise RuntimeError("Required system_settings row (id=1) is missing")
        return int(row["config_version"])

    def invalidate_runtime_caches(self) -> None:
        """Clear in-memory runtime caches derived from system_settings and cameras."""
        with self._write_lock:
            self._lan_readonly_cache = None
            self._offline_timeout_cache = None
            self._camera_enabled_cache = None

    def invalidate_camera_cache(self) -> None:
        """Clear in-memory camera enabled map after camera CRUD mutations."""
        with self._write_lock:
            self._camera_enabled_cache = None

    def set_lan_readonly_cache(self, enabled: bool) -> None:
        """Update in-memory cache of lan_readonly_enabled and invalidate settings caches."""
        with self._write_lock:
            self._lan_readonly_cache = bool(enabled)
            self._offline_timeout_cache = None

    def get_offline_timeout_sec(self) -> float:
        """Return cached camera_offline_timeout_sec from system_settings."""
        with self._write_lock:
            if self._offline_timeout_cache is not None:
                return self._offline_timeout_cache
        if not self.db_path.is_file():
            return 10.0
        try:
            with self.connection() as conn:
                row = conn.execute(
                    "SELECT camera_offline_timeout_sec FROM system_settings WHERE id = 1"
                ).fetchone()
            timeout_sec = float(row["camera_offline_timeout_sec"]) if row is not None else 10.0
            with self._write_lock:
                self._offline_timeout_cache = timeout_sec
            return timeout_sec
        except (sqlite3.Error, OSError):
            return 10.0

    def is_camera_enabled(self, camera_id: str) -> bool | None:
        """Return cached enabled flag for active (non-deleted) camera, or None if missing."""
        with self._write_lock:
            if self._camera_enabled_cache is not None:
                return self._camera_enabled_cache.get(camera_id)
        if not self.db_path.is_file():
            return None
        try:
            with self.connection() as conn:
                rows = conn.execute(
                    "SELECT camera_id, enabled FROM cameras WHERE deleted_at IS NULL"
                ).fetchall()
            mapping = {str(r["camera_id"]): bool(r["enabled"]) for r in rows}
            with self._write_lock:
                self._camera_enabled_cache = mapping
            return mapping.get(camera_id)
        except (sqlite3.Error, OSError):
            return None

    def is_lan_readonly_enabled(self) -> bool:
        """Return whether LAN read-only mode (FR-05) is currently enabled."""
        with self._write_lock:
            if self._lan_readonly_cache is not None:
                return self._lan_readonly_cache
        if not self.db_path.is_file():
            return False
        try:
            with self.connection() as conn:
                row = conn.execute(
                    "SELECT lan_readonly_enabled FROM system_settings WHERE id = 1"
                ).fetchone()
                enabled = bool(row["lan_readonly_enabled"]) if row is not None else False
            with self._write_lock:
                self._lan_readonly_cache = enabled
            return enabled
        except (sqlite3.Error, OSError):
            return False

    def checkpoint_and_close(self) -> None:
        """Checkpoint and truncate WAL file safely during shutdown."""
        with self._write_lock:
            if not self.db_path.is_file():
                return
            with self.connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
