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
