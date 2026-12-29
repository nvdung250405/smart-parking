---
id: DOC-SCALE-PLAN
status: draft
owner: nvdung
updated: 2026-12-30
inputs:
  - spec.md
  - architecture.md
  - construction-plan.md
  - test-plan.md
---

# Kế hoạch Mở rộng theo Module & Refactor Kiến trúc — Smart Parking (Chủ đề 12)

> Lộ trình giảm nợ cấu trúc theo đúng ranh giới **AI Sandwich**, **Single-Writer SQLite WAL** và **Desktop Shell Seam** đã khóa trong [architecture.md](architecture.md), đồng thời xác định rõ ngưỡng kích hoạt cho các quyết định mở rộng hậu MVP (*last responsible moment*). **Tài liệu này là kế hoạch thiết kế — chưa thay đổi mã nguồn và chưa bắt đầu construction.**

---

## 1. Mục tiêu, Nguyên tắc Single Source of Truth & Ranh giới phạm vi

Tài liệu tuân thủ luồng quản trị một chiều (`luật .agents/rules/ → docs/ → code & tests`) và chỉ tham chiếu mã định danh (`BR-xx`, `FR-xx`, `NFR-xx`, `ADR-000x`, `DOC-*`) thay vì chép lặp yêu cầu từ [spec.md](spec.md), thiết kế gốc từ [architecture.md](architecture.md) hay chi tiết ca kiểm thử từ [test-plan.md](test-plan.md).

Mọi hạng mục được tách bạch thành **2 đường ray (Track)**:

| Đường ray | Phạm vi & Mục tiêu | Quy tắc hợp đồng | Trạng thái |
| --- | --- | --- | :---: |
| **Track 1 — Modular Refactoring (In-Scope MVP)** | Dọn SQL ghi lặp giữa các module `backend/`, tách 3 tệp phình to (`worker_bridge/service.py`, `worker.py`, `ZoneCanvas.tsx`) và khóa quyền sở hữu ghi bảng bằng fitness function tĩnh (**Rule 8**). | **Không đổi** [spec.md](spec.md), [contracts/](contracts/), API REST/SSE/MJPEG, thông điệp worker hay DB schema; giữ nguyên 100% hành vi nghiệp vụ (`BR-01`–`BR-07`, `FR-01`–`FR-06`). | Sẵn sàng lập nhánh triển khai |
| **Track 2 — Scale Roadmap (Post-MVP, Out-of-Scope)** | Ghi nhận các điểm quyết định khi vượt trần năng lực phần cứng/giao thức (HTTP/2, GPU/OpenVINO/Rust worker, đa bãi xe, migration versioning, PostgreSQL, đóng gói cài đặt). | **Ngoài phạm vi MVP.** Trước khi viết bất kỳ dòng code nào bắt buộc tạo `ADR-000x` mới (`Supersedes`/`Extends`) và cập nhật [spec.md](spec.md) + [contracts/](contracts/) có xác nhận của người dùng. | Hoãn (*last responsible moment*) |

**Ràng buộc phạm vi cứng:** Không cài đặt ngầm trong Track 1 các hạng mục ngoài [spec.md](spec.md) (đăng nhập đa người dùng, PostgreSQL, Docker, Kafka, microservices, ALPR, xe máy, thanh toán/barie).

---

## 2. Hiện trạng Baseline & Các điểm nợ / nút thắt thực đo

### 2.1. Số liệu Baseline thực đo (đối chiếu [test-plan.md](test-plan.md) Mục 7, 7.1, 7.2)

- **Cổng kiểm định tự động hiện hành:** `245` pytest, `115` Vitest (`8` tệp), `run_all.py --strict-tools --with-frontend` đạt **`PASS=10, SKIP=0, FAIL=0`** (`0` test skipped).
- **Cấu hình thực đo (`i5-12450H`, `15.63 GB` RAM, `CPUExecutionProvider`, `yolo11s@960` theo [ADR-0007](adr/0007-yolo11s-960-finetune-topdown.md)):**

| Hạng mục đo | Chỉ số baseline | Ghi chú / Nguồn |
| --- | --- | --- |
| **`ST-10` 30 phút (`lowram`, 2 cam `1080p` + MJPEG)** | `worker_rss_mb`: `227.227 → 213.152 MB` (`max 234.727`, `-6.194%`); `backend_rss_mb`: `58.832 → 59.062 MB` (`+0.391%`); `avg_fps_per_camera = 1.425`; `api_p95_ms = 22.967 ms`; `sse_p95_sec = 1.230 s`; `max_wal_size_mb = 0.000 MB`; `0` crash | [test-plan.md](test-plan.md) Mục 7 (`data/reports/st10-soak-30m-lowram/soak_report.json`) |
| **Stress Sweep `2` cam (`120s`, warmup `20s`)** | `1.446 FPS/cam` (`worker 213.250 → 228.969 MB`, `backend 58.273 MB`, `api_p95 = 16.140 ms`, `sse_p95 = 1.102 s`, `0` crash) — **`PASS`** | [test-plan.md](test-plan.md) Mục 7.1 |
| **Stress Sweep `3` cam (`120s`, warmup `20s`)** | `1.441 FPS/cam` (`worker 268.000 → 272.883 MB`, `backend 59.133 MB`, `api_p95 = 19.869 ms`, `sse_p95 = 1.156 s`, `0` crash) — **`PASS`** | [test-plan.md](test-plan.md) Mục 7.1 |
| **Stress Sweep `4` cam (`120s`, warmup `20s`)** | `0.955 FPS/cam` (`worker 287.121 → 291.191 MB`, `backend 59.906 MB`, `api_p95 = 27.327 ms`, `sse_p95 = 1.223 s`, `0` crash) — **`FAIL` (`avg_fps_ok=false`)** | Điểm gãy CPU-only: tổng throughput bão hòa quanh `~3.82 FPS` |
| **Stress Sweep `6` cam (`120s`, warmup `20s`)** | `0.636 FPS/cam` (`worker 360.305 → 382.727 MB`, `backend 61.469 MB`, `api_p95 = 14.522 ms`, `sse_p95 = 1.216 s`, `0` crash) — **`FAIL` (`avg_fps_ok=false`)** | RAM/API/SSE/MJPEG vẫn đạt ngưỡng |
| **Giới hạn kết nối trình duyệt HTTP/1.1** | `~6` kết nối đồng thời/origin: `1` SSE + `N` MJPEG → ở `4` cam chỉ còn `1` khe cho REST; `≥ 5` cam gây **nghẽn kết nối (*connection starvation*)** cho UI | Nút thắt giao thức độc lập với năng lực suy luận AI |
| **Hằng số giới hạn hiện có trong code** | `DEFAULT_MAX_VIEWERS_PER_CAMERA = 16` (`apps/backend/core/frame_buffer.py:14`), `DEFAULT_MAX_SUBSCRIBERS = 32` (`apps/backend/core/event_bus.py:15`), `MAX_BATCH_EVENTS = 100` (`apps/cv_worker/worker.py:49`) | Chặn tải người xem/event batch; **chưa** chặn trần số camera |

### 2.2. Bảng nợ cấu trúc (đối chiếu số dòng thực tế trên đĩa)

| Nhóm nợ | Tệp / Vị trí (số dòng thực tế) | Biểu hiện cấu trúc | Phân loại |
| --- | --- | --- | :---: |
| **Coupling ngầm tầng SQL (ghi lặp)** | `apps/backend/core/supervisor.py` (`622` dòng), `apps/backend/domains/cameras/repository.py` (`486` dòng), `apps/backend/domains/zones/repository.py` (`431` dòng), `apps/backend/domains/worker_bridge/service.py` (`724` dòng) | Logic đặt lại `slot_states` về `UNKNOWN` và đóng `violations` đang mở bị chép lặp ở cả 4 tệp; `scripts/verify/check_architecture.py` (Rules 1–7) **chưa** kiểm tra quyền sở hữu ghi bảng SQLite. | **Track 1 (Phase 1)** |
| **SQL SELECT trùng lặp & God Service** | `apps/backend/domains/worker_bridge/service.py` (`724` dòng; SELECT trùng tại dòng `333–349`) | Gộp dedup batch, pre-decode JPEG, 7 nhánh xử lý event trong transaction, rollback file và phát SSE trong cùng 1 phương thức `_process_new_batch`; lặp lại SELECT của `apps/backend/domains/violations/repository.py` (`_SELECT_VIOLATION_SQL`). | **Track 1 (Phase 2)** |
| **Monolith điều phối worker** | `apps/cv_worker/worker.py` (`1,073` dòng) | Trộn lẫn Win32 `ctypes` RSS/alive, cấu hình runtime/masking log, biến đổi event/queue capping và vòng lặp `CVWorkerApp`. | **Track 1 (Phase 3)** |
| **Component canvas quá lớn** | `apps/frontend/src/features/zone-editor/ZoneCanvas.tsx` (`1,303` dòng) | Trộn lẫn quản lý viewport zoom/pan, kéo đỉnh/preview `requestAnimationFrame`, toolbar thao tác và SVG rendering. | **Track 1 (Phase 4)** |
| **Danh sách theo dõi (Backlog UI)** | `ZoneEditorPage.tsx` (`1,042` dòng), `CameraManager.tsx` (`959` dòng), `SettingsForm.tsx` (`915` dòng), `LiveMonitorPage.tsx` (`891` dòng) | Đang ổn định và có đủ test; **không** refactor sớm để tránh churn không cần thiết — chỉ tách khi phát sinh yêu cầu sửa tính năng liên quan. | Backlog |
| **Schema migration thủ công** | `apps/backend/core/db.py` (`239` dòng, `_ensure_migrations`) | Kiểm tra cột bằng `PRAGMA table_info(system_settings)` và `ALTER TABLE` trực tiếp, chưa có bảng phiên bản `schema_migrations` hay `PRAGMA user_version`. | **Track 2 (Post-MVP)** |

---

## 3. Track 1 — Lộ trình Refactor Modular 4 Phase (Mỗi Phase = 1 commit độc lập)

```mermaid
flowchart LR
    P1["Phase 1\nSQL Lifecycle Consolidation\n& Rule 8 (backend/)"]
    P2["Phase 2\nTách worker_bridge/\nservice.py (event_handlers)"]
    P3["Phase 3\nTách cv_worker/worker.py\n(process/config/codec)"]
    P4["Phase 4\nTách frontend/\nZoneCanvas.tsx"]

    P1 --> P2
    P1 -.->|"Độc lập Backend\n(có thể chạy song song)"| P3
    P1 -.->|"Độc lập Backend\n(có thể chạy song song)"| P4
    P2 --> P3
    P3 --> P4
```

> Thứ tự chuẩn đề xuất là `Phase 1 → Phase 2 → Phase 3 → Phase 4` để giữ lịch sử review tuyến tính. Do **Phase 3** (`apps/cv_worker/`) và **Phase 4** (`apps/frontend/`) không chạm mã `backend/`, hai phase này hoàn toàn độc lập và có thể đổi thứ tự hoặc chạy song song sau khi chốt **Phase 1**.

### 3.1. Bảng tổng quan 4 Phase

| Phase | Trọng tâm | Tệp mới tạo | Tệp chính sửa đổi | Rủi ro chính | Cổng kiểm định bắt buộc |
| :---: | --- | --- | --- | :---: | --- |
| **Phase 1** | Gom SQL vòng đời `slot_states`/`violations` & thêm Rule 8 | `apps/backend/core/state_lifecycle.py` | `supervisor.py`, `cameras/repository.py`, `zones/repository.py`, `worker_bridge/service.py`, `scripts/verify/check_architecture.py` | Trung bình (`termination_reason`) | `run_all.py --strict-tools` |
| **Phase 2** | Tách 7 event handler & khử SQL SELECT lặp ở `worker_bridge` | `apps/backend/domains/worker_bridge/event_handlers.py` | `worker_bridge/service.py`, `violations/repository.py` | Thấp–Trung bình (rollback file JPEG) | `run_all.py --strict-tools` + `soak_test.py` `180s` (tùy chọn) |
| **Phase 3** | Tách tiện ích hệ thống, config & codec khỏi `worker.py` | `apps/cv_worker/{process_utils,runtime_config,event_codec}.py` | `apps/cv_worker/worker.py` | Thấp (đứt re-export/test import) | `run_all.py --strict-tools` + `soak_test.py` `180s` (tùy chọn) |
| **Phase 4** | Tách hook viewport, drag/preview & toolbar khỏi `ZoneCanvas.tsx` | `apps/frontend/src/features/zone-editor/{useCanvasViewport.ts,useZoneDragAndPreview.ts,ZoneCanvasToolbar.tsx}` | `apps/frontend/src/features/zone-editor/ZoneCanvas.tsx` | Trung bình (WCAG 2.2 SC 2.5.7 / drag) | `run_all.py --strict-tools --with-frontend` + `npm run test:e2e` |

---

### 3.2. Chi tiết từng Phase

#### Phase 1 — SQL Lifecycle Consolidation & Rule 8 (`backend/`)
- **Mục tiêu:** Loại bỏ SQL ghi lặp đối với `slot_states` và `violations` ở 4 nơi (`supervisor.py`, `cameras/repository.py`, `zones/repository.py`, `worker_bridge/service.py`) và khóa chặt quyền sở hữu ghi bảng bằng phân tích tĩnh AST (**Rule 8**).
- **Quyết định kiến trúc & Trade-off:**
  - Chọn đặt module chung tại **`apps/backend/core/state_lifecycle.py`** thay vì `domains/violations/lifecycle.py` kèm callback ngược:
    * Giữ chiều phụ thuộc **một chiều sạch**: `domains/* → core/state_lifecycle.py ← core/supervisor.py`.
    * Thực thi trực tiếp trong cùng `BEGIN IMMEDIATE` transaction hiện có (không phá tính nguyên tử SQLite WAL).
    * **Không** cần mở thêm cạnh import chéo mới trong `ALLOWED_BACKEND_CROSS_DOMAIN` của `scripts/verify/check_architecture.py` (hiện chỉ giữ đúng 2 cạnh: `("system", "violations")` và `("worker_bridge", "violations")`).
  - *Trade-off:* `core/` có thêm một module gắn với ngữ nghĩa vòng đời bảng `slot_states`/`violations`; đổi lại, mọi caller đều dùng chung đúng 1 implementation và `domains/cameras` / `domains/zones` hoàn toàn cô lập nhau.
- **6 helper `*_in_tx` bắt buộc trong `apps/backend/core/state_lifecycle.py`:**
  1. `reset_camera_slots_unknown_in_tx(conn, *, camera_id, now)` — đặt toàn bộ `PARKING_SLOT` đang hoạt động của camera về `UNKNOWN` (`confidence = NULL`), trả payload SSE `slot_states_updated` hoặc `None`.
  2. `reset_zone_slot_unknown_in_tx(conn, *, camera_id, zone_id, now)` — đặt đúng 1 `PARKING_SLOT` về `UNKNOWN` khi sửa đa giác, trả payload SSE hoặc `None`.
  3. `create_initial_slot_state_in_tx(conn, *, zone_id, now)` — chèn dòng `slot_states` khởi tạo (`UNKNOWN`) khi tạo `PARKING_SLOT`.
  4. `upsert_slot_states_in_tx(conn, *, slots)` — `executemany` với `ON CONFLICT(zone_id) DO UPDATE` dùng cho `SLOT_STATES_SYNC`.
  5. `close_open_violations_for_camera_in_tx(conn, *, camera_id, base_ended_at, now, termination_reason="CAMERA_OFFLINE")` — chốt `ended_at = max(started_at, base_ended_at)` và `duration_sec` cho mọi vi phạm mở của camera (giữ nguyên `Violation.status`).
  6. `close_open_violations_for_zone_in_tx(conn, *, zone_id, now, termination_reason)` — chốt mọi vi phạm mở của 1 vùng `NO_PARKING` với `termination_reason` tường minh (bắt buộc truyền rõ, không mặc định mơ hồ).
- **Ma trận quyền sở hữu ghi đủ `8/8` bảng SQLite (khóa bằng Rule 8):**

| Bảng SQLite | Chủ sở hữu ghi được phép (Rule 8) | Ghi chú đặc biệt |
| --- | --- | --- |
| `parking_lots` | *(không có tệp Python)* | Chỉ seed mặc định từ `docs/contracts/schema.sql` (`0` ghi ở MVP) |
| `system_settings` | `apps/backend/domains/settings/repository.py`, `apps/backend/core/db.py` | `core/db.py` chỉ chạy `bump_config_version` (và `_ensure_migrations` DDL) |
| `cameras` | `apps/backend/domains/cameras/repository.py`, `apps/backend/domains/worker_bridge/*`, `apps/backend/core/supervisor.py` | `worker_bridge` chỉ cập nhật `connectivity`, `last_frame_at`, `last_heartbeat_at`, `last_error_message` |
| `zones` | `apps/backend/domains/zones/repository.py`, `apps/backend/domains/cameras/repository.py` | `cameras/repository.py` chỉ soft-delete cascade (`deleted_at`) khi xóa camera |
| `slot_states` | `apps/backend/core/state_lifecycle.py` | **Duy nhất 1 tệp** được ghi sau Phase 1 |
| `violations` | `apps/backend/core/state_lifecycle.py`, `apps/backend/domains/violations/repository.py`, `apps/backend/domains/worker_bridge/*` | `violations/repository.py` chuyển `status`; `worker_bridge` mở/cập nhật/kết thúc theo event; `state_lifecycle.py` đóng hàng loạt khi offline/đổi/xóa vùng |
| `snapshots` | `apps/backend/core/snapshot_storage.py`, `apps/backend/domains/worker_bridge/*` | `worker_bridge` chèn bản ghi `ACTIVE`; `snapshot_storage.py` cập nhật trạng thái TTL/FIFO |
| `camera_status_logs` | `apps/backend/core/supervisor.py`, `apps/backend/domains/worker_bridge/*`, `apps/backend/main.py` | `supervisor`/`worker_bridge` ghi `WORKER_RESTART`, `CONNECTIVITY_CHANGE`, `STREAM_ERROR`, `EOF_LOOP_RESET`; `main.py` chỉ tỉa retention định kỳ (`_prune_camera_status_logs`, `DELETE FROM camera_status_logs` dòng `103` — tùy chọn dời sang `apps/backend/core/` trong Phase 1) |

- **Thiết kế Rule 8 trong `scripts/verify/check_architecture.py`:**
  - Duyệt AST các nút `ast.Constant` kiểu `str` (gồm cả phần hằng trong `ast.JoinedStr`), bỏ qua docstring của module/class/function và bỏ qua `apps/backend/tests/` (tương tự cơ chế bỏ qua test của Rule 6).
  - Nhận diện mẫu SQL chuẩn (`\bINSERT\s+INTO\s+<table>`, `\bUPDATE\s+<table>\s+SET\b`, `\bDELETE\s+FROM\s+<table>`) không phân biệt hoa thường trên tên bảng nằm trong cả `8` bảng trên.
  - Bổ sung mẫu `bad_samples` và `good_samples` (gồm cả chuỗi docstring tiếng Anh như `"Update in-memory cache..."` ở `apps/backend/core/db.py:171`) vào `run_self_test()`.
- **Phạm vi tệp dự kiến:** tạo `apps/backend/core/state_lifecycle.py`; sửa `apps/backend/core/supervisor.py`, `apps/backend/domains/cameras/repository.py`, `apps/backend/domains/zones/repository.py`, `apps/backend/domains/worker_bridge/service.py`, `scripts/verify/check_architecture.py`.
- **Giao diện/Hàm cần giữ nguyên:** toàn bộ signature công khai của `CameraRepository`, `ZoneRepository`, `WorkerSupervisor`, `WorkerBridgeService` và cấu trúc payload SSE (`slot_states_updated`, `violation_ended`).
- **Ràng buộc nghiệp vụ dễ vỡ:** **`zones/repository.py::update_zone`** (khi `zone_type == "NO_PARKING"` và `polygon_changed == True`) **bắt buộc giữ `termination_reason = "VEHICLE_LEFT"`**, trong khi `delete_zone`, `delete_camera`, disable/source_changed camera và Heartbeat Watchdog bắt buộc giữ **`"CAMERA_OFFLINE"`** (`BR-04`, `BR-05`).
- **Kiểm thử & Fidelity Check:** giữ nguyên xanh `apps/backend/tests/contract/` (DB WAL, CRUD cameras/zones, worker bridge), `tests/integration/test_watchdog_fault_safety.py` (watchdog), `tests/integration/test_worker_e2e.py`, bổ sung unit test trực tiếp cho `state_lifecycle.py` (cả 2 lý do đóng `VEHICLE_LEFT` vs `CAMERA_OFFLINE`) và self-test Rule 8.
- **DoD:** Không còn SQL `INSERT/UPDATE` trực tiếp trên `slot_states` ngoài `state_lifecycle.py`; không thêm cạnh mới vào `ALLOWED_BACKEND_CROSS_DOMAIN`; `run_all.py --strict-tools` exit code `0` (`0 skipped`).
- **Rollback strategy:** `git revert <commit-phase-1>` (không có thay đổi schema DB nên rollback hoàn toàn an toàn).

#### Phase 2 — Tách `apps/backend/domains/worker_bridge/service.py`
- **Mục tiêu:** Rút gọn `WorkerBridgeService` thành lớp điều phối (dedup batch, pre-decode JPEG, transaction boundary, rollback xóa file tạm, cập nhật heartbeat và phát SSE), tách toàn bộ logic xử lý từng loại sự kiện sang module riêng và xóa SELECT SQL trùng lặp.
- **Phạm vi tệp dự kiến:**
  - Tạo `apps/backend/domains/worker_bridge/event_handlers.py` chứa 7 handler chạy trong transaction:
    1. `handle_slot_states_sync` (`SlotStatesSyncEvent`)
    2. `handle_violation_opened` (`ViolationOpenedEvent`)
    3. `handle_violation_updated` (`ViolationUpdatedEvent`)
    4. `handle_violation_ended` (`ViolationEndedEvent`)
    5. `handle_connectivity_change` (`ConnectivityChangeEvent`)
    6. `handle_stream_error` (`StreamErrorEvent`)
    7. `handle_eof_loop_reset` (`EofLoopResetEvent`)
  - Sửa `apps/backend/domains/violations/repository.py`: đổi tên `_SELECT_VIOLATION_SQL` → `SELECT_VIOLATION_SQL` (giữ bí danh `_SELECT_VIOLATION_SQL = SELECT_VIOLATION_SQL` nếu cần tương thích nội bộ) để `event_handlers.py` tái dùng trực tiếp cùng `row_to_violation` (cạnh `("worker_bridge", "violations")` đã được Rule 6 cho phép sẵn).
  - Sửa `apps/backend/domains/worker_bridge/service.py`: xóa khối SELECT trùng tại dòng `333–349`, gọi các handler trong `event_handlers.py`.
- **Giao diện/Hàm cần giữ nguyên:** `WorkerBridgeService.ingest_batch`, cấu trúc `WORKER_EVENT_BATCH_RESPONSE`, `get_worker_config`, toàn bộ hợp đồng [contracts/cv-pipeline.schema.json](contracts/cv-pipeline.schema.json).
- **Ràng buộc nghiệp vụ dễ vỡ:**
  - Bắt buộc giữ thứ tự **pre-decode toàn bộ JPEG base64 trước khi mở `write_transaction()`** (giảm thời gian giữ khóa ghi SQLite).
  - Giữ cơ chế theo dõi `saved_files` để **xóa sạch file ảnh đã ghi đĩa nếu transaction lỗi/rollback** (`BR-06`).
  - Giữ nguyên khóa `_seen_lock` + `_in_flight` để chống xử lý trùng batch đồng thời.
- **Kiểm thử & Fidelity Check:** toàn bộ `apps/backend/tests/contract/test_worker_bridge_streaming_api.py`, `tests/integration/test_worker_e2e.py`, và chạy `Rule 8` xác nhận write ownership hợp lệ trên `worker_bridge/*`; tùy chọn chạy `soak_test.py --duration-sec 180 --cameras 1 --with-mjpeg` kiểm tra độ trễ/RAM không hồi quy.
- **DoD:** `service.py` chỉ còn điều phối (`< 300` dòng ước lượng), `0` SQL SELECT trùng với `violations/repository.py`, `run_all.py --strict-tools` exit code `0`.
- **Rollback strategy:** `git revert <commit-phase-2>`.

#### Phase 3 — Tách `apps/cv_worker/worker.py`
- **Mục tiêu:** Chia nhỏ `apps/cv_worker/worker.py` (`1,073` dòng) thành các module đơn trách nhiệm mà không thay đổi hành vi runtime hay làm gãy bất kỳ import nào từ test.
- **Phạm vi tệp dự kiến:**
  - Tạo `apps/cv_worker/process_utils.py`: Win32 `ctypes` handles, `_ProcessMemoryCounters`, `is_process_alive`, `get_process_rss_mb`.
  - Tạo `apps/cv_worker/runtime_config.py`: `DEFAULT_CPU_MAX_FPS`, `resolve_worker_id`, `resolve_worker_max_fps`, `_fps_to_min_interval_sec`, `_resolve_effective_max_fps`, `mask_sensitive_text`, `_WorkerSecretMaskingFormatter`, `_configure_worker_logging`.
  - Tạo `apps/cv_worker/event_codec.py`: `MAX_BATCH_EVENTS`, `MAX_PENDING_EVENTS`, `_cap_pending_events`, `_new_event_id`, `utc_now_iso`, `_build_engine_settings`, `_build_zone_definitions`, `_step_result_to_events`.
  - Sửa `apps/cv_worker/worker.py`: giữ `CVWorkerApp`, `_CameraPipelineState`, `_build_detector_from_env`, `main()` và **re-export đầy đủ** các symbol đã tách (dùng `__all__` rõ ràng).
- **Giao diện/Hàm cần giữ nguyên:** Mọi symbol đang được import từ `apps.cv_worker.worker` tại `apps/cv_worker/tests/unit/test_ingestion_worker.py`, `tests/integration/test_worker_e2e.py`, và `tests/soak/test_soak_smoke.py` (đặc biệt `is_process_alive`, `CVWorkerApp`, `resolve_worker_max_fps`, `_step_result_to_events`, `_cap_pending_events`, `mask_sensitive_text`, `MAX_BATCH_EVENTS`, `DEFAULT_CPU_MAX_FPS`).
- **Ràng buộc nghiệp vụ dễ vỡ:**
  - Kiểm tra **Rule 2 (Single-Writer & Worker Isolation)** áp dụng đầy đủ cho cả 3 tệp mới (`0` import `sqlite3`, `backend`, `desktop`, `training`).
  - Bảo toàn logic che bí mật toàn cục trên mọi log đầu ra (`_WorkerSecretMaskingFormatter`) và logic giới hạn hàng đợi ưu tiên giữ sự kiện quan trọng (`_cap_pending_events`).
  - Bảo toàn Windows parent-PID guard (`is_process_alive`) và vòng đời hot-reload `worker_max_fps`.
- **Kiểm thử & Fidelity Check:** `apps/cv_worker/tests/`, `tests/integration/test_worker_e2e.py`, `tests/soak/test_soak_smoke.py`, và kiểm định `architecture.apps_scan` quét sạch 3 tệp mới; khuyến nghị chạy thêm `soak_test.py --duration-sec 180 --cameras 2 --model models/yolo.onnx --with-mjpeg` xác nhận RAM `~210–230 MB` và FPS không tụt.
- **DoD:** `worker.py` tập trung vào vòng đời & điều phối camera (`< 600` dòng), re-export 100% tương thích ngược, `run_all.py --strict-tools` exit code `0`.
- **Rollback strategy:** `git revert <commit-phase-3>`.

#### Phase 4 — Tách `apps/frontend/src/features/zone-editor/ZoneCanvas.tsx`
- **Mục tiêu:** Rút gọn `ZoneCanvas.tsx` (`1,303` dòng) bằng cách tách rõ logic viewport, tương tác kéo/preview và thanh công cụ, đồng thời giữ nguyên 100% giao diện props và chuẩn tiếp cận WCAG 2.2 SC 2.5.7.
- **Phạm vi tệp dự kiến:**
  - Tạo `apps/frontend/src/features/zone-editor/useCanvasViewport.ts`: state và handler zoom (`100%–...`), pan, fit/reset, chuyển đổi tọa độ con trỏ → chuẩn hóa `[0..1]`.
  - Tạo `apps/frontend/src/features/zone-editor/useZoneDragAndPreview.ts`: pointer drag đỉnh/đa giác, throttling bằng `requestAnimationFrame` và dọn `cancelAnimationFrame` khi unmount.
  - Tạo `apps/frontend/src/features/zone-editor/ZoneCanvasToolbar.tsx`: thanh nút điều khiển zoom/reset/nhãn SVG/undo/redo/clear/close/reload với nhãn tiếng Việt Plain Language.
  - Sửa `apps/frontend/src/features/zone-editor/ZoneCanvas.tsx`: chỉ lắp ghép 2 hook, toolbar và lớp render SVG/snapshot.
- **Giao diện/Hàm cần giữ nguyên:** `ZoneEditorMode`, `ZoneCanvasProps` (gồm toàn bộ callback `onSelectZone`, `onAddDraftPoint`, `onMoveVertex`, `onPreviewVertex`, `onPreviewPolygon`, `onCommitPolygon`, `onTranslatePolygon`, ...), phím tắt và cấu trúc `aria-label` tiếng Việt đang được kiểm thử bởi Vitest/Playwright.
- **Ràng buộc nghiệp vụ dễ vỡ:**
  - Mọi thao tác vẽ/sửa vùng phải tiếp tục hỗ trợ **click từng điểm và điều chỉnh bằng nút/bàn phím** — không bắt buộc kéo chuột liên tục (**WCAG 2.2 SC 2.5.7**).
  - Bảo toàn `cancelAnimationFrame` khi unmount/đổi camera và cô lập `tests/` khỏi `apps/frontend/src/` (cấm `any`).
- **Kiểm thử & Fidelity Check:** `apps/frontend/tests/integration/ZoneEditorPage.test.tsx`, toàn bộ `frontend.{typecheck,lint,test,build}` qua `run_all.py --strict-tools --with-frontend`, và Playwright E2E `cd apps/frontend; npm run test:e2e` (`0` lỗi console/CSP, `0` vi phạm `@axe-core/playwright` WCAG 2.2 AA).
- **DoD:** `ZoneCanvas.tsx` gọn sạch, không đổi props hay hành vi người dùng, `PASS=10, SKIP=0, FAIL=0` + E2E `1 passed`.
- **Rollback strategy:** `git revert <commit-phase-4>`.

---

## 4. Track 2 — Lộ trình Mở rộng Hậu MVP (Post-MVP Triggers & Decision Points)

> Toàn bộ các hạng mục dưới đây **nằm ngoài phạm vi [spec.md](spec.md) hiện tại** (trừ mục tối ưu GPU/OpenVINO theo [ADR-0002](adr/0002-onnx-cpu-first-inference.md) khi có môi trường phần cứng) và **không được triển khai** trong nhánh Track 1.

| Hạng mục | Ngưỡng kích hoạt (*Trigger*) | Kiến trúc mục tiêu | Chi phí / Trade-off | Tài liệu / ADR bắt buộc trước khi làm |
| --- | --- | --- | --- | --- |
| **Vượt trần 6 kết nối HTTP/1.1** | Chạy `≥ 4` camera đồng thời có mở `Live Monitor` (đã còn `≤ 1` khe REST) | Đưa ngược proxy **HTTP/2** cục bộ hoặc **multiplex frame/event qua 1 kết nối WebSocket** thay cho `N` luồng MJPEG + `1` SSE | Thêm phức tạp giao thức/TLS cục bộ hoặc framing nhị phân; phải cập nhật frontend stream hook | ADR mới (`HTTP/2` vs `WebSocket`) + cập nhật `docs/contracts/openapi.yaml` & `docs/architecture.md` |
| **Tăng tốc suy luận `≥ 4` camera / `NFR-04` GPU** | Stress Sweep vượt trần `~3.82 FPS` CPU-only (`≥ 4` cam `< 1.0 FPS/cam`) hoặc nghiệm thu mục tiêu GPU `≥ 5 FPS/cam` | Khai báo `APP_WORKER_PROVIDER` kèm dependency extra `[gpu]`/`[openvino]` (`CUDA`/`OpenVINO`), batch/dynamic shape hoặc tiến trình `cv_worker_rs/` (`ort` Rust) theo hợp đồng JSON | Cần kiểm thử tương thích driver/CUDA trên Windows; nếu thêm Rust worker phải dùng chung vector JSON đối chiếu chéo ([architecture.md](architecture.md) Mục 9) | Cập nhật [runbook.md](runbook.md) & tạo ADR mới nếu bổ sung `cv_worker_rs/` (mở rộng [ADR-0002](adr/0002-onnx-cpu-first-inference.md)/[0006](adr/0006-yolo11s-960-inter-area.md)) |
| **Mở rộng đa bãi xe (*Multi-Lot*)** | Cần quản lý `> 1` `ParkingLot` độc lập trên cùng máy/hệ thống *(ngoài `spec.md` MVP)* | Thêm CRUD `ParkingLot` trên `backend/`, bộ chọn bãi trên 4 màn hình SPA và filter `lot_id` thống nhất | Tăng bề mặt API & test quyền truy cập theo bãi; ảnh hưởng `FR-05` summary | Cập nhật [spec.md](spec.md) + `docs/contracts/openapi.yaml` + ADR mới |
| **Nâng cấp DB an toàn theo phiên bản** | Phát sinh `≥ 2` lần thay đổi lược đồ DB thật sau khi phát hành | Bổ sung bảng `schema_migrations` (hoặc `PRAGMA user_version`) thay cho `_ensure_migrations` trong `apps/backend/core/db.py`, kèm quy trình backup trước migrate & roll-forward/roll-back | Phải bảo vệ DB người dùng đang chạy và kiểm thử nâng cấp từ bản cũ lên mới | ADR mới + cập nhật `docs/contracts/schema.sql` & [runbook.md](runbook.md) |
| **Vượt ngưỡng ghi đồng thời SQLite WAL** | Xuất hiện lỗi `SQLITE_BUSY` lặp lại, `max_wal_size_mb` phình lớn hoặc quy mô hàng chục camera / đa máy *(ngoài `spec.md` MVP)* | Thay thế tầng `apps/backend/core/db.py` bằng **PostgreSQL** qua giao diện repository hiện có và tách worker theo cụm | Phá ràng buộc `$0` / single-machine cục bộ; tăng chi phí vận hành & backup | Cập nhật [spec.md](spec.md) + ADR mới (*Supersedes* [ADR-0005](adr/0005-hybrid-local-desktop-sqlite-wal.md)) + hợp đồng schema mới |
| **Đóng gói phát hành & cập nhật máy khách** | Bàn giao cài đặt cho máy chốt bảo vệ không có sẵn Python/Node *(ngoài luồng chạy dev)* | Tách rạch ròi `BUNDLE_DIR` (chỉ đọc: mã/model/SPA) và `DATA_DIR` (ghi: DB/snapshots/logs) trước khi đóng gói `PyInstaller`, kèm script `update.ps1` backup/verify/rollback | Cần kiểm thử clean-room trên Windows sạch, ký số hoặc hướng dẫn SmartScreen và quản lý dung lượng model | ADR mới (đóng gói & cập nhật) + cập nhật [runbook.md](runbook.md) |

---

## 5. Mở rộng Fitness Functions & Chiến lược Kiểm thử Hồi quy (`Fidelity Checks`)

- **Cổng nhanh bắt buộc sau mọi Phase (CI & local):**
  - **Rule 8 (SQL Table Write Ownership):** bổ sung trực tiếp vào `scripts/verify/check_architecture.py` ở Phase 1 để chặn ngay hồi quy ghi chéo bảng trong `apps/backend/`.
  - **Cổng chuẩn `run_all.py --strict-tools --with-frontend` (`0 skipped`):** đảm bảo `docs`, `contracts`, `architecture` (Rules 1–8), `ruff`, `mypy`, `245+` pytest và `115+` Vitest đều xanh sạch.
  - **Playwright Chromium Full-Stack E2E (`npm run test:e2e`):** bắt buộc sau **Phase 4** (xác nhận không vỡ luồng UI, CSP hay WCAG 2.2 AA).
- **Làn chậm tùy chọn (chạy cục bộ theo đợt, KHÔNG nhét vào cổng nhanh CI):**
  1. **Soak hồi quy ngắn (`180s`):** chạy `scripts/benchmark/soak_test.py --duration-sec 180 --cameras 2 --model models/yolo.onnx --with-mjpeg` sau **Phase 2** và **Phase 3** để xác nhận không rò rỉ file/RAM hay tụt `avg_fps_per_camera` dưới `1.0 FPS/cam`.
  2. **Real-ONNX Metamorphic / Perturbation test (`@pytest.mark.slow`):** kiểm chứng tính ổn định dự đoán của `models/yolo.onnx` khi đổi độ sáng/nhiễu nhẹ trên ảnh thực tế (bổ sung cho `ST-11` Mục 3.1).
  3. **Schemathesis OpenAPI fuzzing:** sinh request ngẫu nhiên kiểm tra `ErrorResponse`/biên validation trên `docs/contracts/openapi.yaml` (chỉ chạy cục bộ trước release).
  4. **Mutation audit cục bộ (`mutmut` / AST script ngoài Git):** lặp lại kiểm tra độ sắc bén unit test cho `apps/cv_worker/spatial.py` và `apps/cv_worker/state_engine.py` khi có thay đổi thuật toán.

---

## 6. Quản trị rủi ro & Quy ước thực thi từng phiên

### 6.1. Bảng 4 rủi ro chính khi triển khai Track 1

| Rủi ro refactor | Dấu hiệu nhận biết | Biện pháp phòng ngừa |
| --- | --- | --- |
| **Lệch `termination_reason` (`VEHICLE_LEFT` vs `CAMERA_OFFLINE`)** | `update_zone` (`NO_PARKING`, `polygon_changed`) vô tình đóng vi phạm bằng `'CAMERA_OFFLINE'` hoặc ngược lại `delete_zone`/watchdog đóng bằng `'VEHICLE_LEFT'`. | Bắt buộc tham số `termination_reason` **không có giá trị mặc định mơ hồ** trong `close_open_violations_for_zone_in_tx`; thêm assertion tường minh cho cả 2 nhánh trong test Phase 1. |
| **Regex Rule 8 khớp nhầm docstring / thông báo tiếng Anh** | `check_architecture.py` báo sai ở các docstring kiểu `"Update in-memory cache..."` (`core/db.py:171`) hoặc log thông báo. | Chỉ quét nút chuỗi thực thi (loại trừ AST docstring), ràng buộc mẫu SQL đủ mệnh đề (`INSERT INTO <table>`, `UPDATE <table> SET`, `DELETE FROM <table>`) và khóa ca dương/âm trong `run_self_test()`. |
| **Đứt re-export hoặc import của test khi tách `worker.py`** | `ImportError` tại `test_ingestion_worker.py`, `test_worker_e2e.py` hoặc `test_soak_smoke.py`; hoặc sót check Rule 2 ở tệp mới. | Giữ nguyên re-export toàn bộ symbol cũ trong `apps/cv_worker/worker.py` (kèm `__all__`), chạy đủ `apps/cv_worker/tests` + `tests/integration` + `tests/soak` và kiểm tra `architecture.apps_scan`. |
| **Hồi quy drag/pan/WCAG SC 2.5.7 khi tách `ZoneCanvas.tsx`** | Lệch tọa độ kéo đỉnh, mất `cancelAnimationFrame` khi đổi camera, rớt tương tác click/bàn phím hoặc vỡ `aria-label` ở E2E. | Giữ nguyên `ZoneCanvasProps` & nhãn tiếng Việt Plain Language; chạy lại cả `ZoneEditorPage.test.tsx` và Playwright Chromium E2E kèm quét `@axe-core/playwright`. |

### 6.2. Quy ước thực thi từng phiên
- **1 Phase = 1 nhánh = 1 commit độc lập** theo **Conventional Commits** (`refactor(backend): ...`, `refactor(cv_worker): ...`, `refactor(frontend): ...`); tuyệt đối không gộp nhiều phase trong 1 PR/commit.
- **Không sửa luật/hợp đồng ngầm:** nếu phát hiện thiếu sót trong [contracts/](contracts/) hoặc `.agents/rules/`, dừng lại báo người dùng xác nhận trước.
- **Rollback tức thời:** nếu bất kỳ contract test, Rule 8, E2E hoặc `soak_test.py` nào bị hồi quy mà không xử lý gọn trong `2–3` vòng sửa, hoàn tác bằng `git revert <commit>` để giữ `main` luôn ổn định.

---

## 7. Checklist Theo dõi Tiến độ (`Track 1`)

| Trạng thái | Phase | Phạm vi commit | Cổng kiểm định hoàn tất |
| :---: | --- | --- | --- |
| `[x]` | **Phase 1** | `core/state_lifecycle.py` + tái dùng tại 4 tệp backend + **Rule 8** trong `check_architecture.py` + `test_state_lifecycle.py` (`#49`, `948638d`) | `.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` (`PASS=6, SKIP=0, FAIL=0`, `250` pytest, `bandit` exit `0`, CI 6/6 PASS) |
| `[x]` | **Phase 2** | `worker_bridge/event_handlers.py` + tái dùng `SELECT_VIOLATION_SQL` & `row_to_violation` + `test_worker_bridge_handlers.py` (`service.py`: `643 → 333` dòng; `#50`, `e629c83`) | `.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` (`PASS=6, SKIP=0, FAIL=0`, `254` pytest, `bandit` exit `0`, CI 6/6 PASS) |
| `[x]` | **Phase 3** | `cv_worker/{process_utils,runtime_config,event_codec}.py` + re-export tại `worker.py` + `test_worker_modules.py` (`worker.py`: `1,073 → 745` dòng; `#51`, `4a8d503`) | `.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` (`PASS=6, SKIP=0, FAIL=0`, `259` pytest, `81` tệp `apps_scan`, `bandit` exit `0`, CI 6/6 PASS) |
| `[x]` | **Phase 4** | `zone-editor/{useCanvasViewport.ts,useZoneDragAndPreview.ts,ZoneCanvasToolbar.tsx}` + rút gọn `ZoneCanvas.tsx` (`1,303 → 659` dòng) + 2 tệp test Vitest | `.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools --with-frontend` (`PASS=10, SKIP=0, FAIL=0`, `259` pytest, `123` Vitest) + `cd apps/frontend; npm run test:e2e` (`1 passed`) |
