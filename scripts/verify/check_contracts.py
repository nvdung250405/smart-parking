from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402
    CONTRACTS_DIR,
    CheckResult,
    configure_stdio,
    print_result,
    print_section,
    summarize_and_exit,
)

SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def _expect_integrity_error(conn: sqlite3.Connection, label: str, sql: str, params: tuple = ()) -> None:
    try:
        conn.execute(sql, params)
    except sqlite3.IntegrityError:
        return
    raise AssertionError(f"Expected sqlite3.IntegrityError for: {label}")


def check_schema_sql() -> CheckResult:
    schema_path = CONTRACTS_DIR / "schema.sql"
    try:
        sql = schema_path.read_text(encoding="utf-8")
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            # 1) Idempotency: execute twice cleanly
            conn.executescript(sql)
            conn.executescript(sql)
            conn.execute("PRAGMA foreign_keys = ON;")

            # 2) Exact object counts: 8 tables, 2 views, 11 explicit indexes (3 unique + 8 non-unique)
            tables = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            views = {
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")
            }
            indexes = conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_autoindex_%'"
            ).fetchall()
            unique_indexes = [r["name"] for r in indexes if r["sql"] and "UNIQUE INDEX" in r["sql"].upper()]
            non_unique_indexes = [r["name"] for r in indexes if r["sql"] and "UNIQUE INDEX" not in r["sql"].upper()]

            assert len(tables) == 8, f"Expected 8 tables, got {len(tables)}: {sorted(tables)}"
            assert views == {"v_camera_occupancy_summary", "v_lot_occupancy_summary"}, f"Unexpected views: {views}"
            assert len(indexes) == 11, f"Expected 11 indexes, got {len(indexes)}"
            assert len(unique_indexes) == 3, f"Expected 3 unique indexes, got {len(unique_indexes)}"
            assert len(non_unique_indexes) == 8, f"Expected 8 non-unique indexes, got {len(non_unique_indexes)}"

            # 3) Seeds
            lots = conn.execute("SELECT lot_id, name FROM parking_lots").fetchall()
            settings = conn.execute("SELECT * FROM system_settings").fetchall()
            assert len(lots) == 1 and lots[0]["lot_id"] == "default-lot"
            assert len(settings) == 1
            s = settings[0]
            assert (s["id"], s["ttl_days"], s["snapshot_quota_mb"], s["config_version"]) == (1, 14, 500, 1)
            assert s["worker_max_fps"] is None

            ts = "2026-12-24T03:00:00Z"
            ts2 = "2026-12-24T03:05:00Z"
            poly = "[[0.1,0.1],[0.2,0.1],[0.2,0.2]]"

            conn.execute(
                "INSERT INTO cameras (camera_id, lot_id, name, source_type, source_uri, connectivity, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("cam-1", "default-lot", "Cam Cong Chinh", "RTSP", "rtsp://u:p@127.0.0.1/live", "ONLINE", ts, ts),
            )
            conn.execute(
                "INSERT INTO zones (zone_id, camera_id, label, zone_type, polygon_json, violation_threshold_sec, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("z-np-1", "cam-1", "Loi Thoat Hiem", "NO_PARKING", poly, 60, ts, ts),
            )
            conn.execute(
                "INSERT INTO violations (violation_id, camera_id, zone_id, camera_name_snapshot, zone_label_snapshot, "
                "started_at, detected_at, duration_sec, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("v-1", "cam-1", "z-np-1", "Cam Cong Chinh", "Loi Thoat Hiem", ts, ts, 60, "OPEN", ts, ts),
            )

            # 4) 7 CHECK constraints rejected
            _expect_integrity_error(
                conn,
                "snapshots.anonymized = 0",
                "INSERT INTO snapshots (snapshot_id, violation_id, captured_at, anonymized, expires_at, storage_status, file_path, file_size_bytes) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("s-bad", "v-1", ts, 0, "2027-01-07T03:00:00Z", "ACTIVE", "data/snapshots/s-bad.jpg", 1024),
            )
            _expect_integrity_error(
                conn,
                "system_settings.ttl_days = 3",
                "UPDATE system_settings SET ttl_days = 3 WHERE id = 1",
            )
            _expect_integrity_error(
                conn,
                "system_settings.worker_max_fps = 0.2",
                "UPDATE system_settings SET worker_max_fps = 0.2 WHERE id = 1",
            )
            _expect_integrity_error(
                conn,
                "system_settings.worker_max_fps = 60.0",
                "UPDATE system_settings SET worker_max_fps = 60.0 WHERE id = 1",
            )
            _expect_integrity_error(
                conn,
                "PARKING_SLOT with violation_threshold_sec = 60",
                "INSERT INTO zones (zone_id, camera_id, label, zone_type, polygon_json, violation_threshold_sec, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("z-bad-slot", "cam-1", "A99", "PARKING_SLOT", poly, 60, ts, ts),
            )
            _expect_integrity_error(
                conn,
                "NO_PARKING with violation_threshold_sec = 3",
                "INSERT INTO zones (zone_id, camera_id, label, zone_type, polygon_json, violation_threshold_sec, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("z-bad-np", "cam-1", "NP-Bad", "NO_PARKING", poly, 3, ts, ts),
            )
            _expect_integrity_error(
                conn,
                "violations ended_at != NULL with termination_reason = NULL",
                "INSERT INTO violations (violation_id, camera_id, zone_id, camera_name_snapshot, zone_label_snapshot, "
                "started_at, detected_at, ended_at, termination_reason, duration_sec, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("v-bad-term", "cam-1", "z-np-1", "Cam Cong Chinh", "Loi Thoat Hiem", ts, ts, ts2, None, 120, "OPEN", ts, ts),
            )
            _expect_integrity_error(
                conn,
                "violations status = RESOLVED with resolved_at = NULL",
                "UPDATE violations SET status = 'RESOLVED' WHERE violation_id = 'v-1'",
            )
            _expect_integrity_error(
                conn,
                "cameras deleted_at != NULL with enabled = 1",
                "UPDATE cameras SET deleted_at = ? WHERE camera_id = 'cam-1'",
                (ts,),
            )

            # 5) Partial unique index uq_violations_active_zone
            _expect_integrity_error(
                conn,
                "duplicate active violation on same zone_id",
                "INSERT INTO violations (violation_id, camera_id, zone_id, camera_name_snapshot, zone_label_snapshot, "
                "started_at, detected_at, duration_sec, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("v-dup", "cam-1", "z-np-1", "Cam Cong Chinh", "Loi Thoat Hiem", ts, ts, 60, "OPEN", ts, ts),
            )
            conn.execute(
                "UPDATE violations SET ended_at = ?, termination_reason = 'VEHICLE_LEFT', duration_sec = 90 "
                "WHERE violation_id = 'v-1'",
                ("2026-12-24T03:01:30Z",),
            )
            conn.execute(
                "INSERT INTO violations (violation_id, camera_id, zone_id, camera_name_snapshot, zone_label_snapshot, "
                "started_at, detected_at, duration_sec, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("v-2", "cam-1", "z-np-1", "Cam Cong Chinh", "Loi Thoat Hiem", ts2, ts2, 60, "OPEN", ts2, ts2),
            )

            # 6) Preserve violation history on soft-delete and hard-delete
            conn.execute("UPDATE zones SET deleted_at = ? WHERE zone_id = 'z-np-1'", (ts,))
            conn.execute("UPDATE cameras SET enabled = 0, connectivity = 'OFFLINE', deleted_at = ? WHERE camera_id = 'cam-1'", (ts,))
            v_soft = conn.execute(
                "SELECT camera_name_snapshot, zone_label_snapshot FROM violations WHERE violation_id = 'v-1'"
            ).fetchone()
            assert v_soft["camera_name_snapshot"] == "Cam Cong Chinh"
            assert v_soft["zone_label_snapshot"] == "Loi Thoat Hiem"

            conn.execute("DELETE FROM zones WHERE zone_id = 'z-np-1'")
            conn.execute("DELETE FROM cameras WHERE camera_id = 'cam-1'")
            v_hard = conn.execute(
                "SELECT camera_id, zone_id, camera_name_snapshot, zone_label_snapshot FROM violations WHERE violation_id = 'v-1'"
            ).fetchone()
            assert v_hard is not None and v_hard["camera_id"] is None and v_hard["zone_id"] is None
            assert v_hard["camera_name_snapshot"] == "Cam Cong Chinh"
            assert v_hard["zone_label_snapshot"] == "Loi Thoat Hiem"

            # 7) Views enforce BR-05 & return last_slot_updated_at
            conn.execute(
                "INSERT INTO cameras (camera_id, lot_id, name, source_type, source_uri, connectivity, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("cam-on", "default-lot", "Cam Online", "VIDEO_FILE", "clip1.mp4", "ONLINE", ts, ts),
            )
            conn.execute(
                "INSERT INTO cameras (camera_id, lot_id, name, source_type, source_uri, connectivity, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("cam-off", "default-lot", "Cam Offline", "VIDEO_FILE", "clip2.mp4", "OFFLINE", ts, ts),
            )
            conn.execute(
                "INSERT INTO zones (zone_id, camera_id, label, zone_type, polygon_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                ("s1", "cam-on", "A1", "PARKING_SLOT", poly, ts, ts),
            )
            conn.execute(
                "INSERT INTO zones (zone_id, camera_id, label, zone_type, polygon_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                ("s2", "cam-on", "A2", "PARKING_SLOT", poly, ts, ts),
            )
            conn.execute(
                "INSERT INTO zones (zone_id, camera_id, label, zone_type, polygon_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                ("s3", "cam-off", "B1", "PARKING_SLOT", poly, ts, ts),
            )
            conn.execute(
                "INSERT INTO slot_states (zone_id, status, confidence, updated_at) VALUES (?,?,?,?)",
                ("s1", "EMPTY", 0.95, ts2),
            )
            conn.execute(
                "INSERT INTO slot_states (zone_id, status, confidence, updated_at) VALUES (?,?,?,?)",
                ("s2", "OCCUPIED", 0.91, ts),
            )
            conn.execute(
                "INSERT INTO slot_states (zone_id, status, confidence, updated_at) VALUES (?,?,?,?)",
                ("s3", "EMPTY", 0.99, ts),
            )

            cam_off_row = conn.execute(
                "SELECT total_slots, empty_slots, occupied_slots, unknown_slots, last_slot_updated_at "
                "FROM v_camera_occupancy_summary WHERE camera_id = 'cam-off'"
            ).fetchone()
            assert (cam_off_row["total_slots"], cam_off_row["empty_slots"], cam_off_row["unknown_slots"]) == (1, 0, 1)
            assert cam_off_row["last_slot_updated_at"] == ts

            lot_row = conn.execute(
                "SELECT total_slots, empty_slots, occupied_slots, unknown_slots, last_slot_updated_at "
                "FROM v_lot_occupancy_summary WHERE lot_id = 'default-lot'"
            ).fetchone()
            assert (
                lot_row["total_slots"],
                lot_row["empty_slots"],
                lot_row["occupied_slots"],
                lot_row["unknown_slots"],
            ) == (3, 1, 1, 1)
            assert lot_row["last_slot_updated_at"] == ts2
        finally:
            conn.close()

        return CheckResult(
            "contracts.schema_sql",
            "PASS",
            "Idempotent, 8 tables/2 views/11 indexes, 7 CHECKs, partial unique, soft/hard delete & BR-05 views OK",
        )
    except Exception as exc:
        return CheckResult("contracts.schema_sql", "FAIL", str(exc))


def check_cv_pipeline_schema() -> CheckResult:
    schema_path = CONTRACTS_DIR / "cv-pipeline.schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        defs = schema.get("$defs", {})

        ref_count = 0

        def walk_refs(node: object) -> None:
            nonlocal ref_count
            if isinstance(node, dict):
                if "$ref" in node:
                    ref = node["$ref"]
                    assert isinstance(ref, str) and ref.startswith("#/$defs/"), f"Unexpected $ref: {ref}"
                    name = ref.split("/", 2)[-1]
                    assert name in defs, f"Unresolved $ref: {ref}"
                    ref_count += 1
                for val in node.values():
                    walk_refs(val)
            elif isinstance(node, list):
                for item in node:
                    walk_refs(item)

        walk_refs(schema)
        validator = Draft202012Validator(schema)

        ts = "2026-12-24T03:00:00Z"
        metrics = {
            "fps": 5.2,
            "inference_ms": 28.5,
            "provider": "CUDA",
            "worker_rss_mb": 412.0,
            "last_frame_at": ts,
        }
        base_settings = {
            "debounce_occupied_sec": 5,
            "debounce_empty_sec": 3,
            "grace_period_sec": 5,
            "default_violation_threshold_sec": 60,
            "camera_offline_timeout_sec": 10,
            "bottom_band_ratio": 0.25,
            "ttl_days": 14,
            "worker_max_fps": None,
        }

        def make_config(zones: list[dict], settings_override: dict | None = None) -> dict:
            settings_obj = dict(base_settings)
            if settings_override:
                settings_obj.update(settings_override)
            return {
                "schema_version": 1,
                "message_type": "WORKER_CONFIG_RESPONSE",
                "config_version": 1,
                "generated_at": ts,
                "settings": settings_obj,
                "cameras": [
                    {
                        "camera_id": "cam-1",
                        "lot_id": "default-lot",
                        "name": "Cam 1",
                        "source_type": "VIDEO_FILE",
                        "source_uri": "clips/lot.mp4",
                        "loop_enabled": True,
                        "enabled": True,
                        "zones": zones,
                    }
                ],
            }

        valid_payloads = [
            (
                "heartbeat",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_REQUEST",
                    "batch_id": "b-1",
                    "worker_id": "w-1",
                    "camera_id": "cam-1",
                    "sequence_no": 1,
                    "sent_at": ts,
                    "metrics": metrics,
                    "events": [],
                },
            ),
            (
                "multi-event batch",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_REQUEST",
                    "batch_id": "b-2",
                    "worker_id": "w-1",
                    "camera_id": "cam-1",
                    "sequence_no": 2,
                    "sent_at": ts,
                    "metrics": metrics,
                    "events": [
                        {
                            "event_id": "e1",
                            "event_type": "SLOT_STATES_SYNC",
                            "occurred_at": ts,
                            "slots": [
                                {"zone_id": "z1", "status": "OCCUPIED", "confidence": 0.92, "updated_at": ts}
                            ],
                        },
                        {
                            "event_id": "e2",
                            "event_type": "VIOLATION_OPENED",
                            "occurred_at": ts,
                            "violation_id": "v1",
                            "zone_id": "z-np1",
                            "started_at": ts,
                            "detected_at": ts,
                            "duration_sec": 60,
                            "snapshot": {
                                "snapshot_id": "s1",
                                "captured_at": ts,
                                "anonymized": True,
                                "mime_type": "image/jpeg",
                                "image_base64": "/9j/4AAQSkZJRg==",
                            },
                        },
                        {
                            "event_id": "e3",
                            "event_type": "VIOLATION_ENDED",
                            "occurred_at": ts,
                            "violation_id": "v1",
                            "zone_id": "z-np1",
                            "ended_at": ts,
                            "termination_reason": "CAMERA_OFFLINE",
                            "duration_sec": 75,
                        },
                        {
                            "event_id": "e4",
                            "event_type": "EOF_LOOP_RESET",
                            "occurred_at": ts,
                            "loop_count": 1,
                            "message": "Clip reached EOF\ntransient timers reset",
                        },
                    ],
                },
            ),
            (
                "batch response",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_RESPONSE",
                    "batch_id": "b-2",
                    "accepted": True,
                    "config_version": 3,
                    "stream_needed": True,
                    "server_time": ts,
                },
            ),
            (
                "config response",
                make_config(
                    [
                        {
                            "zone_id": "z1",
                            "label": "A1",
                            "zone_type": "PARKING_SLOT",
                            "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]],
                            "violation_threshold_sec": None,
                        },
                        {
                            "zone_id": "z2",
                            "label": "NP1",
                            "zone_type": "NO_PARKING",
                            "polygon": [[0.5, 0.5], [0.7, 0.5], [0.7, 0.8]],
                            "violation_threshold_sec": 60,
                        },
                    ]
                ),
            ),
            (
                "config response worker_max_fps=1.5",
                make_config([], {"worker_max_fps": 1.5}),
            ),
            (
                "config response worker_max_fps=0",
                make_config([], {"worker_max_fps": 0}),
            ),
        ]

        for label, payload in valid_payloads:
            errs = list(validator.iter_errors(payload))
            assert not errs, f"Valid payload '{label}' failed: {errs[0].message}"

        invalid_payloads = [
            (
                "anonymized=false",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_REQUEST",
                    "batch_id": "b-bad1",
                    "worker_id": "w-1",
                    "camera_id": "cam-1",
                    "sequence_no": 3,
                    "sent_at": ts,
                    "metrics": metrics,
                    "events": [
                        {
                            "event_id": "e2",
                            "event_type": "VIOLATION_OPENED",
                            "occurred_at": ts,
                            "violation_id": "v1",
                            "zone_id": "z-np1",
                            "started_at": ts,
                            "detected_at": ts,
                            "duration_sec": 60,
                            "snapshot": {
                                "snapshot_id": "s1",
                                "captured_at": ts,
                                "anonymized": False,
                                "mime_type": "image/jpeg",
                                "image_base64": "abc",
                            },
                        }
                    ],
                },
            ),
            (
                "polygon 2 vertices",
                make_config(
                    [
                        {
                            "zone_id": "z1",
                            "label": "A1",
                            "zone_type": "PARKING_SLOT",
                            "polygon": [[0.1, 0.1], [0.2, 0.2]],
                            "violation_threshold_sec": None,
                        }
                    ]
                ),
            ),
            (
                "polygon x=1.2",
                make_config(
                    [
                        {
                            "zone_id": "z1",
                            "label": "A1",
                            "zone_type": "PARKING_SLOT",
                            "polygon": [[1.2, 0.1], [0.2, 0.2], [0.3, 0.3]],
                            "violation_threshold_sec": None,
                        }
                    ]
                ),
            ),
            (
                "NO_PARKING threshold=null",
                make_config(
                    [
                        {
                            "zone_id": "z2",
                            "label": "NP1",
                            "zone_type": "NO_PARKING",
                            "polygon": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],
                            "violation_threshold_sec": None,
                        }
                    ]
                ),
            ),
            (
                "NO_PARKING threshold=3",
                make_config(
                    [
                        {
                            "zone_id": "z2",
                            "label": "NP1",
                            "zone_type": "NO_PARKING",
                            "polygon": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],
                            "violation_threshold_sec": 3,
                        }
                    ]
                ),
            ),
            (
                "PARKING_SLOT threshold=60",
                make_config(
                    [
                        {
                            "zone_id": "z1",
                            "label": "A1",
                            "zone_type": "PARKING_SLOT",
                            "polygon": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],
                            "violation_threshold_sec": 60,
                        }
                    ]
                ),
            ),
            (
                "UtcTimestamp fractional seconds",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_RESPONSE",
                    "batch_id": "b-2",
                    "accepted": True,
                    "config_version": 3,
                    "stream_needed": False,
                    "server_time": "2026-12-24T03:00:00.500Z",
                },
            ),
            (
                "UtcTimestamp +07:00 offset",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_RESPONSE",
                    "batch_id": "b-2",
                    "accepted": True,
                    "config_version": 3,
                    "stream_needed": False,
                    "server_time": "2026-12-24T03:00:00+07:00",
                },
            ),
            (
                "extra undeclared property",
                {
                    "schema_version": 1,
                    "message_type": "WORKER_EVENT_BATCH_RESPONSE",
                    "batch_id": "b-2",
                    "accepted": True,
                    "config_version": 3,
                    "stream_needed": False,
                    "server_time": ts,
                    "unexpected": True,
                },
            ),
            (
                "worker_max_fps=0.2 below minimum",
                make_config([], {"worker_max_fps": 0.2}),
            ),
            (
                "worker_max_fps=50 above maximum",
                make_config([], {"worker_max_fps": 50}),
            ),
        ]

        for label, payload in invalid_payloads:
            assert not validator.is_valid(payload), f"Invalid payload '{label}' was unexpectedly accepted"

        return CheckResult(
            "contracts.cv_pipeline_schema",
            "PASS",
            f"Draft 2020-12 OK, {len(defs)} $defs, {ref_count} $ref, {len(valid_payloads)} valid & {len(invalid_payloads)} invalid cases OK",
        )
    except Exception as exc:
        return CheckResult("contracts.cv_pipeline_schema", "FAIL", str(exc))


def _resolve_json_pointer(doc: dict, pointer: str) -> object:
    cur: object = doc
    for raw_seg in pointer.lstrip("/").split("/"):
        seg = raw_seg.replace("~1", "/").replace("~0", "~")
        assert isinstance(cur, dict) and seg in cur, f"Unresolved JSON pointer segment {seg!r} in {pointer}"
        cur = cur[seg]
    return cur


def check_openapi_yaml() -> CheckResult:
    oas_path = CONTRACTS_DIR / "openapi.yaml"
    cv_path = CONTRACTS_DIR / "cv-pipeline.schema.json"
    try:
        spec = yaml.safe_load(oas_path.read_text(encoding="utf-8"))
        cv_schema = json.loads(cv_path.read_text(encoding="utf-8"))

        assert spec["openapi"] == "3.1.0", f"Expected OpenAPI 3.1.0, got {spec['openapi']}"
        paths = spec["paths"]
        assert len(paths) == 23, f"Expected 23 paths, got {len(paths)}"

        seen_ops: set[str] = set()
        ops: list[tuple[str, str, dict]] = []
        for p, item in paths.items():
            for method, op in item.items():
                if method in HTTP_METHODS:
                    op_id = op["operationId"]
                    assert op_id not in seen_ops, f"Duplicate operationId: {op_id}"
                    assert SNAKE_CASE_RE.match(op_id), f"Non-snake_case operationId: {op_id}"
                    seen_ops.add(op_id)
                    ops.append((p, method, op))

        assert len(ops) == 31, f"Expected 31 operations, got {len(ops)}"

        int_refs = 0
        ext_refs = 0

        def walk_refs(node: object) -> None:
            nonlocal int_refs, ext_refs
            if isinstance(node, dict):
                if "$ref" in node:
                    r = node["$ref"]
                    if r.startswith("#/"):
                        _resolve_json_pointer(spec, r[1:])
                        int_refs += 1
                    elif r.startswith("./cv-pipeline.schema.json#/"):
                        _resolve_json_pointer(cv_schema, r.split("#", 1)[1])
                        ext_refs += 1
                    else:
                        raise AssertionError(f"Unexpected $ref: {r}")
                for val in node.values():
                    walk_refs(val)
            elif isinstance(node, list):
                for item in node:
                    walk_refs(item)

        walk_refs(spec)
        assert ext_refs == 3, f"Expected 3 relative $refs to cv-pipeline.schema.json, got {ext_refs}"

        # Policy checks across all 31 operations
        for p, method, op in ops:
            assert "security" in op, f"Missing explicit security on {method.upper()} {p}"
            assert op["responses"].get("500") == {
                "$ref": "#/components/responses/InternalServerError"
            }, f"Missing 500 ref on {method.upper()} {p}"
            sec = op["security"]
            if p.startswith("/api/v1/") and method in {"post", "put", "patch", "delete"}:
                assert {"SessionCookieAuth": []} in sec, f"Missing SessionCookieAuth on {method.upper()} {p}"
            if p.startswith("/__internal/worker/"):
                assert {"WorkerTokenAuth": []} in sec, f"Missing WorkerTokenAuth on {method.upper()} {p}"
            if p == "/__internal/shutdown" and method == "post":
                assert {"ShutdownTokenAuth": []} in sec, "Missing ShutdownTokenAuth on POST /__internal/shutdown"

        schemas = spec["components"]["schemas"]
        cam_props = schemas["CameraResponse"]["properties"]
        assert "source_uri" not in cam_props and "source_uri_masked" in cam_props

        multi_paths = (
            ("/api/v1/cameras/{camera_id}", "#/components/parameters/CameraIdParam"),
            ("/api/v1/cameras/{camera_id}/zones", "#/components/parameters/CameraIdParam"),
            ("/api/v1/zones/{zone_id}", "#/components/parameters/ZoneIdParam"),
            ("/api/v1/violations/{violation_id}", "#/components/parameters/ViolationIdParam"),
        )
        for p, expected_ref in multi_paths:
            item = paths[p]
            assert item.get("parameters") == [{"$ref": expected_ref}], f"Missing path-level param on {p}"
            for method, op in item.items():
                if method in HTTP_METHODS:
                    for param in op.get("parameters", []):
                        assert param.get("$ref") != expected_ref, f"Duplicate param on {method.upper()} {p}"

        def make_validator(name: str) -> Draft202012Validator:
            bundle = {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$ref": f"#/components/schemas/{name}",
                "components": {"schemas": schemas},
            }
            Draft202012Validator.check_schema(bundle)
            return Draft202012Validator(bundle)

        v_zone = make_validator("ZoneCreateRequest")
        assert v_zone.is_valid(
            {"label": "A1", "zone_type": "PARKING_SLOT", "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]], "violation_threshold_sec": None}
        )
        assert v_zone.is_valid(
            {"label": "NP1", "zone_type": "NO_PARKING", "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]], "violation_threshold_sec": 60}
        )
        assert not v_zone.is_valid(
            {"label": "NP1", "zone_type": "NO_PARKING", "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]], "violation_threshold_sec": None}
        )
        assert not v_zone.is_valid(
            {"label": "A1", "zone_type": "PARKING_SLOT", "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]], "violation_threshold_sec": 60}
        )

        v_cam = make_validator("CameraCreateRequest")
        assert v_cam.is_valid({"name": "Cam 1", "source_type": "RTSP", "source_uri": "rtsp://127.0.0.1/live"})
        assert not v_cam.is_valid({"name": "Cam 1", "source_type": "RTSP", "source_uri": "rtsp://127.0.0.1/live", "extra": 1})

        v_set = make_validator("SystemSettingsUpdateRequest")
        assert v_set.is_valid({"ttl_days": 14, "snapshot_quota_mb": 500})
        assert v_set.is_valid({"worker_max_fps": None})
        assert v_set.is_valid({"worker_max_fps": 0})
        assert v_set.is_valid({"worker_max_fps": 1.5})
        assert not v_set.is_valid({})
        assert not v_set.is_valid({"ttl_days": 3})
        assert not v_set.is_valid({"config_version": 99})
        assert not v_set.is_valid({"worker_max_fps": 0.2})
        assert not v_set.is_valid({"worker_max_fps": -1})
        assert not v_set.is_valid({"worker_max_fps": 31})

        v_err = make_validator("ErrorResponse")
        assert v_err.is_valid({"error_code": "NOT_FOUND", "message": "Not found", "details": [], "request_id": "r1"})
        assert not v_err.is_valid({"error_code": "NOT_FOUND", "message": "x", "details": []})

        return CheckResult(
            "contracts.openapi_yaml",
            "PASS",
            f"OpenAPI 3.1.0, 23 paths/31 ops, {int_refs} internal + {ext_refs} relative $refs, security & schemas OK",
        )
    except Exception as exc:
        return CheckResult("contracts.openapi_yaml", "FAIL", str(exc))


def run_checks() -> list[CheckResult]:
    return [
        check_schema_sql(),
        check_cv_pipeline_schema(),
        check_openapi_yaml(),
    ]


def main() -> int:
    configure_stdio()
    start = time.monotonic()
    print_section("Contracts Verification (docs/contracts/)")
    results = run_checks()
    for res in results:
        print_result(res)
    return summarize_and_exit(results, time.monotonic() - start)


if __name__ == "__main__":
    raise SystemExit(main())
