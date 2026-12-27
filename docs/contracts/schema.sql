-- ============================================================================
-- Smart Parking (Chủ đề 12) — Embedded SQLite Schema Contract
-- Target Engine : SQLite 3.39+ (bundled with Python 3.11/3.12), Single-Writer at backend/
-- Traceability  : docs/spec.md (BR-01..BR-07, FR-01..FR-06, NFR-01..NFR-08)
--                 docs/architecture.md & docs/adr/0001..0005
-- Properties    : Idempotent (safe to re-run), STRICT tables, BCNF + explicit FK rules
-- ============================================================================

-- Lưu ý vận hành (backend/core/db):
--   1) foreign_keys = ON và busy_timeout = 5000 là PRAGMA theo phiên kết nối
--      (per-connection) nên backend/core/db BẮT BUỘC thực thi trên MỌI connection mới.
--   2) Mọi mốc thời gian ISO-8601 UTC phải chuẩn hóa hậu tố 'Z' cùng độ chính xác
--      (ví dụ 'YYYY-MM-DDTHH:MM:SSZ') để so sánh chuỗi trong CHECK và ORDER BY chính xác.
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
PRAGMA foreign_keys = ON;
PRAGMA synchronous = NORMAL;

-- ----------------------------------------------------------------------------
-- 1. parking_lots
--    Chủ thể bãi đỗ xe (MVP khởi tạo sẵn 1 bãi mặc định 'default-lot').
--    Không lưu cột tính toán (total_slots, camera_ids); dùng SQL VIEW để tổng hợp.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS parking_lots (
    lot_id      TEXT PRIMARY KEY CHECK (length(trim(lot_id)) > 0),
    name        TEXT NOT NULL CHECK (length(trim(name)) > 0),
    created_at  TEXT NOT NULL CHECK (length(trim(created_at)) > 0), -- ISO-8601 UTC
    updated_at  TEXT NOT NULL CHECK (length(trim(updated_at)) > 0)  -- ISO-8601 UTC
) STRICT;

-- ----------------------------------------------------------------------------
-- 2. system_settings
--    Bảng cấu hình toàn cục đơn dòng (id = 1) cho FR-06, đồng bộ config_version
--    xuống cv_worker/ và hạn mức dung lượng đĩa 500 MB (ADR-0004).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_settings (
    id                              INTEGER PRIMARY KEY CHECK (id = 1),
    ttl_days                        INTEGER NOT NULL DEFAULT 14   CHECK (ttl_days BETWEEN 7 AND 30),
    debounce_occupied_sec           INTEGER NOT NULL DEFAULT 5    CHECK (debounce_occupied_sec >= 1),
    debounce_empty_sec              INTEGER NOT NULL DEFAULT 3    CHECK (debounce_empty_sec >= 1),
    grace_period_sec                INTEGER NOT NULL DEFAULT 5    CHECK (grace_period_sec >= 0),
    default_violation_threshold_sec INTEGER NOT NULL DEFAULT 60   CHECK (default_violation_threshold_sec >= 5),
    camera_offline_timeout_sec      INTEGER NOT NULL DEFAULT 10   CHECK (camera_offline_timeout_sec >= 5),
    bottom_band_ratio               REAL    NOT NULL DEFAULT 0.25 CHECK (bottom_band_ratio > 0.0 AND bottom_band_ratio <= 1.0),
    snapshot_quota_mb               INTEGER NOT NULL DEFAULT 500  CHECK (snapshot_quota_mb >= 50),
    worker_max_fps                  REAL    DEFAULT NULL CHECK (worker_max_fps IS NULL OR worker_max_fps = 0.0 OR (worker_max_fps >= 0.5 AND worker_max_fps <= 30.0)),
    config_version                  INTEGER NOT NULL DEFAULT 1    CHECK (config_version >= 1),
    lan_readonly_enabled            INTEGER NOT NULL DEFAULT 0    CHECK (lan_readonly_enabled IN (0, 1)),
    updated_at                      TEXT    NOT NULL CHECK (length(trim(updated_at)) > 0)
) STRICT;

-- ----------------------------------------------------------------------------
-- 3. cameras
--    Nguồn video cố định (RTSP / VIDEO_FILE) gắn với parking_lots (FR-01, BR-05).
--    Lưu ý bảo mật (STRIDE / NFR-06): source_uri lưu đầy đủ để backend/ truyền
--    cho cv_worker/ nội bộ; mọi API đọc, log và thông báo lỗi BẮT BUỘC mask
--    mật khẩu RTSP trước khi trả ra ngoài.
--    Hỗ trợ soft-delete qua deleted_at để bảo toàn lịch sử violations.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cameras (
    camera_id           TEXT    PRIMARY KEY CHECK (length(trim(camera_id)) > 0),
    lot_id              TEXT    NOT NULL REFERENCES parking_lots(lot_id) ON DELETE RESTRICT,
    name                TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    source_type         TEXT    NOT NULL CHECK (source_type IN ('RTSP', 'VIDEO_FILE')),
    source_uri          TEXT    NOT NULL CHECK (length(trim(source_uri)) > 0),
    loop_enabled        INTEGER NOT NULL DEFAULT 1 CHECK (loop_enabled IN (0, 1)),
    enabled             INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    connectivity        TEXT    NOT NULL DEFAULT 'OFFLINE' CHECK (connectivity IN ('ONLINE', 'OFFLINE')),
    last_frame_at       TEXT,   -- ISO-8601 UTC; mốc khung hình hợp lệ gần nhất
    last_heartbeat_at   TEXT,   -- ISO-8601 UTC; dùng cho Heartbeat Watchdog tại backend/
    last_error_message  TEXT,   -- Đã mask thông tin nhạy cảm trước khi lưu
    created_at          TEXT    NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at          TEXT    NOT NULL CHECK (length(trim(updated_at)) > 0),
    deleted_at          TEXT,   -- NULL = đang hoạt động; NOT NULL = đã soft-delete

    CHECK (deleted_at IS NULL OR (enabled = 0 AND connectivity = 'OFFLINE'))
) STRICT;

-- ----------------------------------------------------------------------------
-- 4. zones
--    Đa giác ô đỗ (PARKING_SLOT) và vùng cấm (NO_PARKING) theo tọa độ chuẩn hóa
--    [0..1] lưu trong polygon_json (FR-02, BR-01, BR-02, BR-04, BR-07).
--    Hỗ trợ soft-delete qua deleted_at để bảo toàn lịch sử violations.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS zones (
    zone_id                 TEXT    PRIMARY KEY CHECK (length(trim(zone_id)) > 0),
    camera_id               TEXT    NOT NULL REFERENCES cameras(camera_id) ON DELETE RESTRICT,
    label                   TEXT    NOT NULL CHECK (length(trim(label)) > 0),
    zone_type               TEXT    NOT NULL CHECK (zone_type IN ('PARKING_SLOT', 'NO_PARKING')),
    polygon_json            TEXT    NOT NULL CHECK (
                                        json_valid(polygon_json)
                                        AND json_type(polygon_json) = 'array'
                                        AND json_array_length(polygon_json) >= 3
                                    ),
    violation_threshold_sec INTEGER,
    created_at              TEXT    NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at              TEXT    NOT NULL CHECK (length(trim(updated_at)) > 0),
    deleted_at              TEXT,

    CHECK (
        (zone_type = 'NO_PARKING' AND violation_threshold_sec IS NOT NULL AND violation_threshold_sec >= 5)
        OR
        (zone_type = 'PARKING_SLOT' AND violation_threshold_sec IS NULL)
    )
) STRICT;

-- ----------------------------------------------------------------------------
-- 5. slot_states
--    Trạng thái hiện hành (1-1) của mỗi zone loại PARKING_SLOT (BR-03, BR-05).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS slot_states (
    zone_id     TEXT PRIMARY KEY CHECK (length(trim(zone_id)) > 0)
                     REFERENCES zones(zone_id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (status IN ('EMPTY', 'OCCUPIED', 'UNKNOWN')),
    confidence  REAL CHECK (confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)),
    updated_at  TEXT NOT NULL CHECK (length(trim(updated_at)) > 0)
) STRICT;

-- ----------------------------------------------------------------------------
-- 6. violations
--    Lịch sử sự kiện xe đỗ sai trong vùng NO_PARKING >= T giây (BR-04, FR-04).
--    Phi chuẩn hóa có chủ đích: camera_name_snapshot và zone_label_snapshot
--    bảo toàn lịch sử bất biến ngay cả khi Camera/Zone bị sửa tên hoặc xóa
--    (kết hợp soft-delete ở bảng cha và ON DELETE SET NULL phòng thủ nhiều lớp).
--    Tách biệt ended_at/termination_reason (hệ thống chốt) khỏi status (Operator).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS violations (
    violation_id         TEXT    PRIMARY KEY CHECK (length(trim(violation_id)) > 0),
    camera_id            TEXT    REFERENCES cameras(camera_id) ON DELETE SET NULL,
    zone_id              TEXT    REFERENCES zones(zone_id)     ON DELETE SET NULL,
    camera_name_snapshot TEXT    NOT NULL CHECK (length(trim(camera_name_snapshot)) > 0),
    zone_label_snapshot  TEXT    NOT NULL CHECK (length(trim(zone_label_snapshot)) > 0),
    started_at           TEXT    NOT NULL CHECK (length(trim(started_at)) > 0),
    detected_at          TEXT    NOT NULL CHECK (length(trim(detected_at)) > 0),
    ended_at             TEXT,
    termination_reason   TEXT    CHECK (termination_reason IS NULL OR termination_reason IN ('VEHICLE_LEFT', 'CAMERA_OFFLINE')),
    duration_sec         INTEGER NOT NULL DEFAULT 0 CHECK (duration_sec >= 0),
    status               TEXT    NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')),
    acknowledged_at      TEXT,
    resolved_at          TEXT,
    created_at           TEXT    NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at           TEXT    NOT NULL CHECK (length(trim(updated_at)) > 0),

    CHECK (detected_at >= started_at),
    CHECK (
        (ended_at IS NULL AND termination_reason IS NULL)
        OR
        (ended_at IS NOT NULL AND termination_reason IS NOT NULL AND ended_at >= started_at)
    ),
    CHECK (
        (status = 'OPEN' AND acknowledged_at IS NULL AND resolved_at IS NULL)
        OR
        (status = 'ACKNOWLEDGED' AND acknowledged_at IS NOT NULL AND resolved_at IS NULL)
        OR
        (status = 'RESOLVED' AND resolved_at IS NOT NULL AND (acknowledged_at IS NULL OR resolved_at >= acknowledged_at))
    )
) STRICT;

-- ----------------------------------------------------------------------------
-- 7. snapshots
--    Ảnh bằng chứng (quan hệ 1-(0..1) với violations) đã che mờ trước khi ghi
--    đĩa (anonymized = 1) và quản lý vòng đời xóa theo TTL hoặc hạn mức FIFO
--    (BR-06, NFR-07, ADR-0004).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id     TEXT    PRIMARY KEY CHECK (length(trim(snapshot_id)) > 0),
    violation_id    TEXT    NOT NULL UNIQUE REFERENCES violations(violation_id) ON DELETE CASCADE,
    captured_at     TEXT    NOT NULL CHECK (length(trim(captured_at)) > 0),
    anonymized      INTEGER NOT NULL CHECK (anonymized = 1),
    expires_at      TEXT    NOT NULL CHECK (length(trim(expires_at)) > 0 AND expires_at >= captured_at),
    storage_status  TEXT    NOT NULL DEFAULT 'ACTIVE' CHECK (storage_status IN ('ACTIVE', 'DELETED_TTL', 'DELETED_QUOTA')),
    file_path       TEXT,
    file_size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (file_size_bytes >= 0),
    deleted_at      TEXT,

    CHECK (
        (storage_status = 'ACTIVE'
            AND file_path IS NOT NULL
            AND length(trim(file_path)) > 0
            AND deleted_at IS NULL)
        OR
        (storage_status IN ('DELETED_TTL', 'DELETED_QUOTA')
            AND file_path IS NULL
            AND deleted_at IS NOT NULL
            AND length(trim(deleted_at)) > 0)
    )
) STRICT;

-- ----------------------------------------------------------------------------
-- 8. camera_status_logs
--    Nhật ký chuyển trạng thái kết nối camera, lỗi luồng và sự kiện supervisor
--    phục vụ Camera & System Health (FR-06, NFR-08).
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS camera_status_logs (
    log_id                INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id             TEXT    REFERENCES cameras(camera_id) ON DELETE SET NULL,
    event_type            TEXT    NOT NULL CHECK (event_type IN ('CONNECTIVITY_CHANGE', 'STREAM_ERROR', 'WORKER_RESTART', 'EOF_LOOP_RESET')),
    previous_connectivity TEXT    CHECK (previous_connectivity IS NULL OR previous_connectivity IN ('ONLINE', 'OFFLINE')),
    new_connectivity      TEXT    CHECK (new_connectivity IS NULL OR new_connectivity IN ('ONLINE', 'OFFLINE')),
    message               TEXT    NOT NULL DEFAULT '',
    occurred_at           TEXT    NOT NULL CHECK (length(trim(occurred_at)) > 0)
) STRICT;

-- ============================================================================
-- STRUCTURAL BUSINESS RULES (PARTIAL UNIQUE INDEXES)
-- ============================================================================

-- Chống trùng tên camera đang hoạt động trong cùng bãi đỗ
CREATE UNIQUE INDEX IF NOT EXISTS uq_cameras_active_lot_name
    ON cameras (lot_id, name)
    WHERE deleted_at IS NULL;

-- Chống trùng nhãn vùng đang hoạt động trong cùng camera (FR-02)
CREATE UNIQUE INDEX IF NOT EXISTS uq_zones_active_camera_label
    ON zones (camera_id, label)
    WHERE deleted_at IS NULL;

-- Chống tạo trùng bản ghi Violation đang diễn ra cho cùng 1 đợt dừng trong 1 vùng cấm (BR-04)
CREATE UNIQUE INDEX IF NOT EXISTS uq_violations_active_zone
    ON violations (zone_id)
    WHERE ended_at IS NULL AND zone_id IS NOT NULL;

-- ============================================================================
-- PHYSICAL INDEXES (QUERY & BACKGROUND JOB OPTIMIZATION)
-- ============================================================================

-- Liệt kê camera đang hoạt động theo bãi
CREATE INDEX IF NOT EXISTS idx_cameras_lot_active
    ON cameras (lot_id, enabled)
    WHERE deleted_at IS NULL;

-- Truy vấn danh sách vùng đang hoạt động theo camera & loại vùng
CREATE INDEX IF NOT EXISTS idx_zones_camera_type_active
    ON zones (camera_id, zone_type)
    WHERE deleted_at IS NULL;

-- Danh sách lịch sử vi phạm mặc định & lọc khoảng thời gian (FR-04)
CREATE INDEX IF NOT EXISTS idx_violations_started
    ON violations (started_at DESC, violation_id DESC);

-- Phân trang & lọc lịch sử vi phạm theo trạng thái xử lý (FR-04)
CREATE INDEX IF NOT EXISTS idx_violations_status_started
    ON violations (status, started_at DESC);

-- Phân trang & lọc lịch sử vi phạm theo camera (FR-04)
CREATE INDEX IF NOT EXISTS idx_violations_camera_started
    ON violations (camera_id, started_at DESC);

-- Tác vụ nền dọn ảnh quá hạn TTL (BR-06, NFR-07)
CREATE INDEX IF NOT EXISTS idx_snapshots_ttl_cleanup
    ON snapshots (expires_at ASC)
    WHERE storage_status = 'ACTIVE';

-- Tác vụ nền dọn ảnh FIFO khi vượt hạn mức dung lượng 500 MB (ADR-0004)
CREATE INDEX IF NOT EXISTS idx_snapshots_quota_fifo
    ON snapshots (captured_at ASC)
    WHERE storage_status = 'ACTIVE';

-- Tra cứu nhật ký sức khỏe theo camera (FR-06, NFR-08)
CREATE INDEX IF NOT EXISTS idx_camera_status_logs_camera_time
    ON camera_status_logs (camera_id, occurred_at DESC);

-- ============================================================================
-- READ-ONLY VIEWS (DERIVED OCCUPANCY METRICS — ENFORCING BR-05)
-- ============================================================================

-- Tổng hợp chỗ trống/đã đỗ/UNKNOWN theo từng camera đang hoạt động.
-- Bất biến BR-05: nếu camera đang OFFLINE, bị tắt (enabled = 0), hoặc chưa có
-- bản ghi slot_states thì toàn bộ ô đỗ của camera đó được tính vào unknown_slots
-- (tuyệt đối không gộp vào empty_slots).
CREATE VIEW IF NOT EXISTS v_camera_occupancy_summary AS
SELECT
    c.camera_id,
    c.lot_id,
    c.name AS camera_name,
    c.enabled,
    c.connectivity,
    c.last_frame_at,
    COUNT(z.zone_id) AS total_slots,
    COALESCE(SUM(
        CASE
            WHEN z.zone_id IS NOT NULL AND c.enabled = 1 AND c.connectivity = 'ONLINE' AND ss.status = 'EMPTY'
            THEN 1 ELSE 0
        END
    ), 0) AS empty_slots,
    COALESCE(SUM(
        CASE
            WHEN z.zone_id IS NOT NULL AND c.enabled = 1 AND c.connectivity = 'ONLINE' AND ss.status = 'OCCUPIED'
            THEN 1 ELSE 0
        END
    ), 0) AS occupied_slots,
    COALESCE(SUM(
        CASE
            WHEN z.zone_id IS NOT NULL AND (c.enabled = 0 OR c.connectivity <> 'ONLINE' OR ss.status IS NULL OR ss.status = 'UNKNOWN')
            THEN 1 ELSE 0
        END
    ), 0) AS unknown_slots,
    MAX(ss.updated_at) AS last_slot_updated_at
FROM cameras AS c
LEFT JOIN zones AS z
    ON z.camera_id = c.camera_id
   AND z.deleted_at IS NULL
   AND z.zone_type = 'PARKING_SLOT'
LEFT JOIN slot_states AS ss
    ON ss.zone_id = z.zone_id
WHERE c.deleted_at IS NULL
GROUP BY c.camera_id, c.lot_id, c.name, c.enabled, c.connectivity, c.last_frame_at;

-- Tổng hợp chỗ trống/đã đỗ/UNKNOWN theo từng bãi đỗ xe (FR-03, FR-05).
CREATE VIEW IF NOT EXISTS v_lot_occupancy_summary AS
SELECT
    p.lot_id,
    p.name AS lot_name,
    COUNT(vc.camera_id) AS active_cameras,
    COALESCE(SUM(CASE WHEN vc.enabled = 1 AND vc.connectivity = 'ONLINE' THEN 1 ELSE 0 END), 0) AS online_cameras,
    COALESCE(SUM(vc.total_slots), 0) AS total_slots,
    COALESCE(SUM(vc.empty_slots), 0) AS empty_slots,
    COALESCE(SUM(vc.occupied_slots), 0) AS occupied_slots,
    COALESCE(SUM(vc.unknown_slots), 0) AS unknown_slots,
    MAX(vc.last_slot_updated_at) AS last_slot_updated_at
FROM parking_lots AS p
LEFT JOIN v_camera_occupancy_summary AS vc
    ON vc.lot_id = p.lot_id
GROUP BY p.lot_id, p.name;

-- ============================================================================
-- IDEMPOTENT DEFAULT SEEDS
-- ============================================================================

INSERT OR IGNORE INTO parking_lots (lot_id, name, created_at, updated_at)
VALUES (
    'default-lot',
    'Default Parking Lot',
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
);

INSERT OR IGNORE INTO system_settings (
    id,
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
)
VALUES (
    1,
    14,
    5,
    3,
    5,
    60,
    10,
    0.25,
    500,
    NULL,
    1,
    0,
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
);
