"""DatabaseManager unit and integration tests for Slice 1 (SQLite WAL)."""

from __future__ import annotations

from pathlib import Path

from apps.backend.core.db import DatabaseManager
from apps.backend.core.time_utils import utc_now_iso


def test_initialize_is_idempotent_and_seeds_defaults(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db = DatabaseManager(db_path)

    assert db.check_ready() == (False, 0, 0)

    db.initialize()
    db.initialize()

    with db.connection() as conn:
        lot = conn.execute(
            "SELECT lot_id, name FROM parking_lots WHERE lot_id = ?",
            ("default-lot",),
        ).fetchone()
        settings = conn.execute(
            "SELECT id, ttl_days, snapshot_quota_mb FROM system_settings WHERE id = 1",
        ).fetchone()

    assert lot is not None
    assert lot["lot_id"] == "default-lot"
    assert settings is not None
    assert settings["id"] == 1
    assert settings["ttl_days"] == 14
    assert settings["snapshot_quota_mb"] == 500


def test_every_connection_enforces_required_pragmas(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "pragmas.db")
    db.initialize()

    for _ in range(2):
        conn = db.connect()
        try:
            fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
            busy = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
            mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
            sync = conn.execute("PRAGMA synchronous;").fetchone()[0]
        finally:
            conn.close()

        assert fk == 1
        assert busy == 5000
        assert mode == "wal"
        assert sync == 1


def test_check_ready_counts_active_and_online_cameras(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "cameras.db")
    db.initialize()

    assert db.check_ready() == (True, 0, 0)

    now = utc_now_iso()
    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO cameras (
                camera_id, lot_id, name, source_type, source_uri,
                enabled, connectivity, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "cam-1",
                "default-lot",
                "Gate A",
                "VIDEO_FILE",
                "sample.mp4",
                1,
                "ONLINE",
                now,
                now,
            ),
        )

    assert db.check_ready() == (True, 1, 1)

    with db.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO cameras (
                camera_id, lot_id, name, source_type, source_uri,
                enabled, connectivity, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "cam-2",
                "default-lot",
                "Gate B",
                "VIDEO_FILE",
                "sample2.mp4",
                1,
                "OFFLINE",
                now,
                now,
            ),
        )

    assert db.check_ready() == (True, 2, 1)


def test_checkpoint_and_close_succeeds(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "checkpoint.db")
    db.initialize()
    db.checkpoint_and_close()
    assert db.check_ready() == (True, 0, 0)


def test_initialize_migrates_legacy_db_missing_worker_max_fps_idempotently(
    tmp_path: Path,
) -> None:
    import sqlite3

    import pytest

    db_path = tmp_path / "legacy.db"
    now = utc_now_iso()

    # Create a legacy database whose system_settings table lacks worker_max_fps.
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            f"""
            PRAGMA foreign_keys = ON;
            CREATE TABLE parking_lots (
                lot_id      TEXT PRIMARY KEY CHECK (length(trim(lot_id)) > 0),
                name        TEXT NOT NULL CHECK (length(trim(name)) > 0),
                created_at  TEXT NOT NULL CHECK (length(trim(created_at)) > 0),
                updated_at  TEXT NOT NULL CHECK (length(trim(updated_at)) > 0)
            ) STRICT;
            CREATE TABLE system_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                ttl_days INTEGER NOT NULL DEFAULT 14 CHECK (ttl_days BETWEEN 7 AND 30),
                debounce_occupied_sec INTEGER NOT NULL DEFAULT 5 CHECK (debounce_occupied_sec >= 1),
                debounce_empty_sec INTEGER NOT NULL DEFAULT 3 CHECK (debounce_empty_sec >= 1),
                grace_period_sec INTEGER NOT NULL DEFAULT 5 CHECK (grace_period_sec >= 0),
                default_violation_threshold_sec INTEGER NOT NULL DEFAULT 60
                    CHECK (default_violation_threshold_sec >= 5),
                camera_offline_timeout_sec INTEGER NOT NULL DEFAULT 10
                    CHECK (camera_offline_timeout_sec >= 5),
                bottom_band_ratio REAL NOT NULL DEFAULT 0.25
                    CHECK (bottom_band_ratio > 0.0 AND bottom_band_ratio <= 1.0),
                snapshot_quota_mb INTEGER NOT NULL DEFAULT 500 CHECK (snapshot_quota_mb >= 50),
                config_version INTEGER NOT NULL DEFAULT 1 CHECK (config_version >= 1),
                lan_readonly_enabled INTEGER NOT NULL DEFAULT 0
                    CHECK (lan_readonly_enabled IN (0, 1)),
                updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0)
            ) STRICT;
            INSERT INTO parking_lots (lot_id, name, created_at, updated_at)
            VALUES ('default-lot', 'Legacy Lot', '{now}', '{now}');
            INSERT INTO system_settings (id, ttl_days, updated_at)
            VALUES (1, 21, '{now}');
            """
        )
        conn.commit()
    finally:
        conn.close()

    db = DatabaseManager(db_path)
    # First initialize migrates; second initialize must be a clean idempotent no-op.
    db.initialize()
    db.initialize()

    with db.connection() as check_conn:
        cols = {
            str(r["name"])
            for r in check_conn.execute("PRAGMA table_info(system_settings)").fetchall()
        }
        assert "worker_max_fps" in cols
        row = check_conn.execute(
            "SELECT ttl_days, worker_max_fps FROM system_settings WHERE id = 1"
        ).fetchone()
        assert row is not None
        assert row["ttl_days"] == 21
        assert row["worker_max_fps"] is None

        # Verify CHECK constraint added by migration rejects out-of-range values.
        with pytest.raises(sqlite3.IntegrityError):
            check_conn.execute("UPDATE system_settings SET worker_max_fps = 0.2 WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError):
            check_conn.execute("UPDATE system_settings SET worker_max_fps = 60.0 WHERE id = 1")
        check_conn.execute("UPDATE system_settings SET worker_max_fps = 2.5 WHERE id = 1")
        check_conn.execute("UPDATE system_settings SET worker_max_fps = 0.0 WHERE id = 1")
        check_conn.execute("UPDATE system_settings SET worker_max_fps = NULL WHERE id = 1")
