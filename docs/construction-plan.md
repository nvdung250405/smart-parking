---
id: DOC-PLAN
status: draft
owner: nvdung
updated: 2026-12-24
inputs:
  - spec.md
  - architecture.md
  - adr/
  - contracts/
---

# Kế hoạch Thi công Hệ thống Smart Parking (Chủ đề 12)

> Lộ trình triển khai **Hybrid Local Desktop App** theo **6 lát cắt dọc (Vertical Slices)** bám sát [spec.md](spec.md), [architecture.md](architecture.md), 5 [ADR](adr/) và 3 hợp đồng [contracts/](contracts/).

---

## 1. Mục tiêu & Chiến lược tích hợp (Construction Strategy)

Dự án áp dụng chiến lược **T-shaped + Risk-Oriented Incremental Integration** để kiểm soát rủi ro kỹ thuật sớm trên quy mô 1 người phát triển (8–10 tuần, chi phí `$0`):

- **Chiều ngang (Walking Skeleton):** Slice 1 dựng nhanh luồng chạy thật xuyên suốt `apps/desktop/` ↔ `apps/backend/` ↔ SQLite WAL qua `Desktop Shell Seam`, xác minh vòng đời khởi động/tắt sạch trên Windows ngay từ đầu.
- **Chiều sâu rủi ro cao (`AI Sandwich`):** Slice 3 khóa sớm lõi toán học và máy trạng thái xác định (`spatial.py`, `state_engine.py`) bằng kiểm thử đơn vị thuần Python trước khi ghép ONNX Runtime, OpenCV và luồng video thực tế ở Slice 4.
- **Tích hợp tăng dần theo hợp đồng:** Mỗi lát cắt đi kèm mã nguồn + test song hành, không chép lặp quy tắc từ tài liệu gốc mà đối chiếu trực tiếp mã định danh (`BR-xx`, `FR-xx`, `NFR-xx`, `ADR-000x`, `operationId`). Chỉ mở slice kế tiếp khi slice hiện tại đạt đủ *Definition of Done* và cổng kiểm định `.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` kết thúc với exit code `0`.

---

## 2. Điều kiện tiên quyết (Upstream Prerequisites & Baseline Status)

| Trạng thái | Hạng mục tiên quyết | Ghi chú / Mốc trễ nhất cần chốt |
| :---: | --- | --- |
| `[x]` | Bộ luật quản trị `.agents/rules/00..03` và `AGENTS.md` | Đang áp dụng làm tầng ưu tiên cao nhất (`rules → docs → code`) |
| `[x]` | Đặc tả [spec.md](spec.md), kiến trúc [architecture.md](architecture.md), 5 ADR (`accepted`) và 3 hợp đồng [contracts/](contracts/) | `DOC-SPEC`, `DOC-ARCH`, `DOC-INDEX` đang ở trạng thái `draft` |
| `[x]` | Bộ kiểm chứng tự động `scripts/verify/run_all.py --strict-tools` & GitHub CI | AST import rules, docs links, SQLite/JSON Schema/OpenAPI |
| `[x]` | Môi trường cục bộ `.venv` Python 3.12 + scaffold `apps/`, `tests/` | Xác nhận `PASS=5, SKIP=0, FAIL=0` (gồm `ruff` và `pytest`) |
| `[ ]` | Chốt 4 *Open Questions* trong [spec.md](spec.md) Mục 8 với GVHD | Mặc định chạy theo `[ASSUMPTION]`: câu 1 (phạm vi bãi) & 2 (RTSP/video) trễ nhất trước **Slice 4**; câu 3 (điều kiện sáng & ngưỡng `T`) & 4 (che mờ/TTL/API ngoài) trễ nhất trước **Slice 6** |
| `[ ]` | Cài gói tùy chọn `.[cv]` (`numpy`, `opencv-python-headless`, `onnxruntime`), chuẩn bị trọng số YOLO `.onnx` và 1–2 video giả lập cục bộ | Bắt buộc hoàn tất trước khi triển khai tích hợp thực tế ở **Slice 4** |

---

## 3. Lộ trình 6 Vertical Slices & Độ phủ Hợp đồng

```mermaid
flowchart LR
    S0["Slice 0 (Done)\nDocs, Contracts, CI\n& Scaffold"]
    S1["Slice 1\nWalking Skeleton\n& Shell Seam (4 ops)"]
    S2["Slice 2\nCamera/Zone CRUD &\nRead-Only API (15 ops)"]
    S3["Slice 3\nPure AI Sandwich\nCore (0 ops)"]
    S4["Slice 4\nCV Worker, Watchdog,\nViolations & SSE (12 ops)"]
    S5["Slice 5\nFrontend React/TS\nSPA (4 Screens)"]
    S6["Slice 6\nHardening, AI Eval\n& 30-Min Soak Test"]

    S0 --> S1
    S1 --> S2
    S1 -.-> S3
    S2 --> S4
    S3 --> S4
    S4 --> S5
    S5 --> S6
```

> Slice 3 độc lập hoàn toàn với `backend/` và `desktop/`, có thể thực hiện nối tiếp sau Slice 2 hoặc song song ngay sau Slice 1.

| Slice | Mục tiêu chính | Khối mã chạm tới | Độ phủ OpenAPI (31 ops) | `BR` / `FR` / `NFR` / `ADR` | Fitness Function kích hoạt |
| --- | --- | --- | --- | --- | --- |
| **Slice 1** | Walking Skeleton: `Desktop Shell Seam` + SQLite WAL + middleware bảo mật nền | `apps/desktop/launcher.py`, `apps/backend/main.py`, `apps/backend/core/` | **4 ops:** `get_health_live`, `get_health_ready`, `launch_desktop_session`, `shutdown_backend` | `NFR-05`, `NFR-06`, `ADR-0005` | #1 (AST), #2 (DB/OpenAPI runtime), #4 (Host/Cookie/Origin) |
| **Slice 2** | CRUD `Camera`/`Zone`, cấu hình toàn cục và API chỉ đọc chỗ trống (`FR-05`) | `apps/backend/domains/{cameras,zones,monitoring,settings}` | **15 ops:** `list_cameras`, `create_camera`, `get_camera`, `update_camera`, `delete_camera`, `list_camera_zones`, `create_camera_zone`, `get_zone`, `update_zone`, `delete_zone`, `get_lot_summary`, `list_lot_slots`, `list_camera_slots`, `get_system_settings`, `update_system_settings` | `BR-05`, `BR-07`, `FR-01`, `FR-02`, `FR-05`, `FR-06`, `NFR-06`, `NFR-08`, `ADR-0005` | #1, #2 (contract CRUD/VIEW), #4 (mask URI, allowlist, LAN `403`/`401`) |
| **Slice 3** | Lõi hình học & máy trạng thái xác định thuần Python (`AI Sandwich`) | `apps/cv_worker/spatial.py`, `apps/cv_worker/state_engine.py` | **0 ops** (Pure AI Sandwich Core) | `BR-01`–`BR-05`, `BR-07`, `NFR-01`–`NFR-03`, `ADR-0001`, `ADR-0003` | #1 (AST `0` import CV/AI/I/O) |
| **Slice 4** | Tiến trình `cv_worker/` (ONNX + privacy), Watchdog, MJPEG/SSE, Vi phạm & Health/Logs | `apps/cv_worker/{ingestion,detector,privacy,reporter,worker}.py`, `apps/backend/domains/{worker_bridge,violations,system}`, `apps/backend/core/supervisor` | **12 ops:** `ingest_worker_events`, `get_worker_config`, `upload_worker_camera_frame`, `get_camera_snapshot`, `stream_camera_mjpeg`, `stream_monitoring_events`, `list_violations`, `get_violation`, `update_violation_status`, `get_snapshot_image`, `get_system_health`, `list_system_logs` | `BR-01`–`BR-06`, `FR-01`–`FR-04`, `FR-06`, `NFR-03`–`NFR-08`, `ADR-0001`–`ADR-0005` | #1, #2 (JSON Schema/SSE/410), #3 (Worker-Kill ≤ 10s), #4 (`X-Worker-Token`, blur, 500 MB FIFO) |
| **Slice 5** | Giao diện React + Vite + TypeScript strict phục vụ tĩnh tại `apps/frontend/dist/` | `apps/frontend/` (4 màn hình), cấu hình phục vụ SPA ở `apps/backend/main.py`, cập nhật CI & Dependabot | Tiêu thụ toàn bộ REST/SSE/MJPEG của Slice 1, 2, 4 | `FR-01`–`FR-06`, [spec.md](spec.md) Mục 6, `NFR-03`, `ADR-0005` | #1, build tĩnh & lint/typecheck TypeScript |
| **Slice 6** | Đánh giá độ chính xác AI, Soak Test 30 phút, đo P95 & hoàn thiện runbook bàn giao | `training/` (tách rời), script benchmark/soak, tài liệu vận hành cục bộ | Xác minh tích hợp đầu-cuối 31/31 ops | `NFR-01`–`NFR-08`, `BR-01`–`BR-07` | #5 (30-Min Soak Test, RAM < 10%, API P95 ≤ 300 ms, SSE P95 ≤ 5s) |

---

## 4. Kế hoạch chi tiết từng Slice

### Slice 1 — Walking Skeleton & `Desktop Shell Seam` (4 ops)
- **Mục tiêu & Đầu ra (`Deliverables`):**
  - `apps/backend/core/{config,db,security,errors,logging}.py`: nạp 5 env vars (`APP_HOST`, `APP_PORT`, `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_DB_PATH`), khởi tạo SQLite WAL lũy đẳng từ [contracts/schema.sql](contracts/schema.sql), middleware bảo mật và mô hình lỗi `ErrorResponse`.
  - `apps/backend/main.py`: đăng ký 4 route `Desktop Shell Seam` (`get_health_live`, `get_health_ready`, `launch_desktop_session`, `shutdown_backend`).
  - `apps/desktop/launcher.py`: tìm cổng trống `127.0.0.1`, sinh token, poll `/api/health/ready`, mở **Browser App-Mode Shell** kèm `--user-data-dir` tạm, gọi tắt mềm và dọn profile tạm.
- **Ràng buộc kiến trúc & Bảo mật trọng tâm:**
  - Thực thi `PRAGMA foreign_keys = ON`, `busy_timeout = 5000`, `journal_mode = WAL` trên **mọi connection mới**; chạy `PRAGMA wal_checkpoint(TRUNCATE)` khi tắt mềm.
  - Áp dụng allowlist header `Host` cho **100% request (kể cả `GET`)**; cookie phiên `sp_session` (`HttpOnly; SameSite=Strict`) cấp 1 lần qua `GET /__launch?t=<token>` + kiểm tra cùng `Origin`; gắn đủ 4 security headers.
  - Xử lý ca biên trình duyệt Windows (như Edge Startup Boost) thoát sớm `< 2s` mà không tắt nhầm `backend/`.
- **Kiểm thử tự động bắt buộc (`Automated Verification`):**
  - Unit/Integration test khởi tạo DB lũy đẳng, `/api/health/live` & `/api/health/ready` (`worker_status = NO_CAMERAS`).
  - Security test: `Host` giả mạo trả `403`, token launch dùng lần 2 trả `401`, `/__internal/shutdown` sai `X-Shutdown-Token` trả `401`.
  - Unit test cho logic phát hiện thoát sớm `< 2s` ở `launcher.py`.
- **Definition of Done (DoD):** Chạy 1 lệnh `launcher.py` tự mở cửa sổ app rỗng, đóng cửa sổ hoặc `Ctrl+C` thì `backend/` tắt sạch và WAL được checkpoint; `run_all.py --strict-tools` exit code `0`.

### Slice 2 — Camera/Zone CRUD, Settings & External Read-Only API (15 ops)
- **Mục tiêu & Đầu ra (`Deliverables`):**
  - `apps/backend/domains/cameras/`: 5 ops (`list_cameras`, `create_camera`, `get_camera`, `update_camera`, `delete_camera`).
  - `apps/backend/domains/zones/`: 5 ops (`list_camera_zones`, `create_camera_zone`, `get_zone`, `update_zone`, `delete_zone`) kèm trả header `Location`.
  - `apps/backend/domains/monitoring/`: 3 ops chỉ đọc `FR-05` (`get_lot_summary`, `list_lot_slots`, `list_camera_slots`).
  - `apps/backend/domains/settings/`: 2 ops (`get_system_settings`, `update_system_settings`), tự tăng `config_version` mỗi lần đổi cấu hình.
- **Ràng buộc kiến trúc & Bảo mật trọng tâm:**
  - Mask mật khẩu RTSP thành `source_uri_masked` trên mọi API đọc, log và thông báo lỗi; kiểm tra allowlist `source_uri` (`rtsp://`/`rtsps://`, hoặc `.mp4`/`.mkv`/`.avi`).
  - Từ chối đa giác `< 3` đỉnh hoặc tự cắt (`INVALID_POLYGON`), trùng nhãn (`DUPLICATE_NAME`), miền giá trị sai ở `system_settings` (`FR-06`).
  - Soft-delete `Camera`/`Zone` bảo toàn lịch sử `violations`; truy vấn tổng hợp đi qua `v_camera_occupancy_summary` và `v_lot_occupancy_summary` để khóa bất biến `BR-05` (`OFFLINE` → `UNKNOWN`).
  - Khi `lan_readonly_enabled = true`, chỉ 3 endpoint `FR-05` mở ngoài `127.0.0.1` kèm `X-API-Key`; mọi path khác trả `403`.
- **Kiểm thử tự động bắt buộc (`Automated Verification`):**
  - Contract test trên SQLite tạm cho đủ 15 operations (mã trạng thái, `Location`, `ErrorResponse`).
  - Security test: thiếu cookie phiên/sai `Origin` bị `401`/`403`; LAN vào path UI trả `403`, vào `FR-05` thiếu `X-API-Key` trả `401`; không rò rỉ mật khẩu RTSP.
  - Domain test: `BR-05` (`OFFLINE` không cộng vào `empty_slots`), soft-delete giữ nguyên `violations`, validation miền `system_settings`.
- **Definition of Done (DoD):** Đủ 15/15 operations khớp [contracts/openapi.yaml](contracts/openapi.yaml), test bảo mật Loopback vs LAN và bảo toàn lịch sử xanh; `run_all.py --strict-tools` exit code `0`.

### Slice 3 — Pure `AI Sandwich` Core (0 ops)
- **Mục tiêu & Đầu ra (`Deliverables`):**
  - `apps/cv_worker/spatial.py`: tính giao cắt dải đáy tiếp xúc mặt đất với đa giác chuẩn hóa `[0.0, 1.0]` và kiểm tra đa giác tự cắt.
  - `apps/cv_worker/state_engine.py`: máy trạng thái xác định theo `zone_id` tách khỏi Tracker ID cho cả `PARKING_SLOT` và `NO_PARKING`.
- **Ràng buộc kiến trúc & Bảo mật trọng tâm:**
  - Tuyệt đối `0` import thư viện CV/AI/web/I/O (`cv2`, `onnxruntime`, `fastapi`, `sqlite3`, HTTP client); mọi dấu thời gian truyền qua tham số tường minh.
  - Khóa quy tắc dải đáy ≥ 25% thống nhất (`BR-01`, `BR-02`), debounce 5s/3s (`BR-03`), ngưỡng vi phạm `≥ T` + `grace period` 5s không cộng thêm vào `duration_sec` (`BR-04`).
  - Đặt lại toàn bộ bộ đếm trạng thái tạm khi `EOF_LOOP_RESET` (`FR-01`) hoặc `CAMERA_OFFLINE` (`BR-05`).
- **Kiểm thử tự động bắt buộc (`Automated Verification`):**
  - Unit test tất định phủ đủ ca biên: người đi bộ/bóng râm bị loại (`BR-01`); xe lấn 2 ô đánh dấu cả 2 ô `OCCUPIED` (`BR-02`); nhấp nháy khung hình tại mốc `4.9s`/`5.0s` và `2.9s`/`3.0s` (`BR-03`).
  - Test vùng cấm: che khuất `4.9s` vs `5.1s`, không trùng `Violation` đang mở, chốt `ended_at = last_seen_at` (`BR-04`), `CAMERA_OFFLINE` chốt `ended_at = last_frame_at`, và vòng lặp clip `VIDEO_FILE` không cộng dồn xuyên EOF (`FR-01`).
- **Definition of Done (DoD):** Bộ test vector thuần Python chạy `< 1s` đạt 100% pass, AST import check sạch; `run_all.py --strict-tools` exit code `0`.

### Slice 4 — `cv_worker/` Integration, Watchdog, MJPEG/SSE & Violations (12 ops)
- **Mục tiêu & Đầu ra (`Deliverables`):**
  - *Sub-slice 4A (Worker pipeline):* `apps/cv_worker/{ingestion,detector,privacy,reporter,worker}.py` — 1 tiến trình dùng chung 1 phiên ONNX Runtime (`CUDA → OpenVINO → CPU`), luồng ingestion cô lập theo camera + hàng đợi `drop-oldest`, lớp `person` chỉ vào `privacy.py`, đẩy JPEG 640p–720p khi `stream_needed = true`.
  - *Sub-slice 4B (Backend bridge & supervisor):* `apps/backend/core/supervisor.py` (spawn/dừng `cv_worker/`, `Heartbeat Watchdog` ≤ 10s, restart backoff giới hạn số lần/phút), `domains/{worker_bridge,violations,system}`, ring buffer RAM `size=1` cho MJPEG/snapshot, SSE 6 loại sự kiện và job nền dọn TTL/FIFO.
- **Ràng buộc kiến trúc & Bảo mật trọng tâm:**
  - Mọi endpoint `/__internal/worker/*` bắt buộc `X-Worker-Token`, validate [contracts/cv-pipeline.schema.json](contracts/cv-pipeline.schema.json) và lũy đẳng theo `batch_id`; đồng bộ cấu hình qua `config_version` (worker không đọc SQLite).
  - Ảnh `Snapshot` che mờ trong RAM trước khi gửi/ghi đĩa (`anonymized = true`); job nền dọn ảnh theo TTL (7–30 ngày) **song song** hạn mức `data/snapshots/` 500 MB FIFO (trả `410 Gone`: `SNAPSHOT_EXPIRED_TTL`/`SNAPSHOT_EVICTED_QUOTA`).
  - Gắn Windows Job Object hoặc giám sát parent-PID/`stdin` để worker tự thoát nếu `backend/` dừng đột ngột; hỗ trợ CPU-only fallback.
- **Kiểm thử tự động bắt buộc (`Automated Verification`):**
  - Contract test 12 ops (JSON Schema, giới hạn JPEG 512 KB `413`/`415`, phân trang cursor `violations` & `logs`, `INVALID_STATUS_TRANSITION` `409`, `410 Gone`).
  - Security/Privacy test: `X-Worker-Token` sai trả `401`, từ chối `anonymized: false`, test job xóa TTL & FIFO 500 MB.
  - **Fault-Safety test:** ép kill tiến trình `cv_worker/` xác nhận watchdog chuyển `OFFLINE`/`UNKNOWN`, chốt `CAMERA_OFFLINE` (giữ nguyên `Violation.status`) trong ≤ 10s và restart có giới hạn; integration test CPU-only với 1–2 video ngắn.
- **Definition of Done (DoD):** Luồng video → ONNX → SQLite → SSE/MJPEG → `Violation` (kèm ảnh đã che mờ) chạy thông suốt, phủ đúng 31/31 operations; `run_all.py --strict-tools` exit code `0`.

### Slice 5 — Frontend React + TypeScript SPA (4 Màn hình)
- **Mục tiêu & Đầu ra (`Deliverables`):**
  - Khởi tạo `apps/frontend/` (React + Vite + TypeScript strict, cấm `any`) với 4 màn hình theo [spec.md](spec.md) Mục 6: `Live Monitor`, `Zone Editor`, `Violations`, `Camera & System Health`.
  - Phục vụ bản build tĩnh `apps/frontend/dist/` cùng origin tại `backend/`; bổ sung bước `npm` vào `.github/workflows/ci.yml` và `.github/dependabot.yml` (xin xác nhận trước khi sửa `.github/`).
- **Ràng buộc kiến trúc & Bảo mật trọng tâm:**
  - Giao tiếp duy nhất qua REST/SSE/MJPEG cùng origin; mọi trạng thái UI dùng đủ bộ **Màu + Ký hiệu + Nhãn chữ** và có đủ trạng thái `Loading`/`Empty`/`Error`/`UNKNOWN`.
  - Bắt buộc đóng `EventSource` (SSE), ngắt luồng MJPEG và hủy timer khi component unmount; xác nhận trước khi xóa/tắt camera hoặc vùng.
- **Kiểm thử tự động bắt buộc (`Automated Verification`):**
  - `tsc --noEmit`, ESLint và `vite build` sạch lỗi.
  - Test component cho chuyển đổi tọa độ chuẩn hóa ↔ pixel, hiển thị `UNKNOWN` tách biệt `EMPTY`, xử lý `410 Gone`, và cleanup `EventSource` khi unmount.
- **Definition of Done (DoD):** Mở ứng dụng từ `apps/desktop/launcher.py` điều khiển trọn vẹn 4 màn hình trên dữ liệu thật không lỗi console; `run_all.py --strict-tools` exit code `0`.

### Slice 6 — Hardening, AI Evaluation & Acceptance
- **Mục tiêu & Đầu ra (`Deliverables`):**
  - Kịch bản đánh giá tách rời trong `training/` (đối chiếu `PKLot`/`CNRPark+EXT` + video thực tế ban ngày/bóng râm và ban đêm có đèn/đường ướt).
  - Script **30-Minute Soak Test** & benchmark P95; hoàn thiện runbook cài đặt/vận hành/khắc phục sự cố cục bộ và báo cáo nghiệm thu `NFR-01`–`NFR-08`.
- **Ràng buộc kiến trúc & Bảo mật trọng tâm:**
  - Không đóng gói `training/`, dữ liệu đánh giá hay tệp `.db`/video mẫu vào runtime hoặc commit vào Git.
  - Đối chiếu đúng ngưỡng tối thiểu/mục tiêu tại [spec.md](spec.md) Mục 7 (`NFR-01` ngày F1 ≥ 88% / `Precision(EMPTY)` ≥ 90%, đêm F1 ≥ 78%; `NFR-02` Precision ≥ 75%, Recall ≥ 80%, sai số ≤ ±10s; `NFR-03` SSE P95 ≤ 5s; `NFR-04` CPU 1–2 FPS, GPU ≥ 5 FPS, API P95 ≤ 300 ms; `NFR-05` 30 phút RAM < 10%, 0 crash).
- **Kiểm thử tự động bắt buộc (`Automated Verification`):**
  - Chạy trọn bộ unit + contract + security + fault-safety test.
  - Chạy đánh giá `NFR-01`/`NFR-02` sinh báo cáo cục bộ và **30-Minute Soak Test** với 2 luồng video giả lập ghi nhận RAM RSS, FPS, API P95 và SSE latency.
- **Definition of Done (DoD):** Đạt tối thiểu tất cả ngưỡng `NFR-01`–`NFR-08`, kiểm chứng thủ công Mục 6 hoàn tất, không còn lỗi nghiêm trọng và `run_all.py --strict-tools` exit code `0`.

---

## 5. Ma trận 5 Architecture Fitness Functions theo tiến độ

| # | Fitness Function ([architecture.md](architecture.md) Mục 6) | Slice kích hoạt | Vị trí chạy | Tiêu chí đạt |
| :---: | --- | :---: | --- | --- |
| 1 | **Dependency Import Rules (AST)** | Slice 0 (liên tục) | `scripts/verify/check_architecture.py` | `spatial.py`/`state_engine.py` `0` import CV/AI/I/O; `cv_worker/` không mở SQLite; không import chéo cấm |
| 2 | **Contract Validation** | Slice 0 (mở rộng S1, S2, S4) | `scripts/verify/check_contracts.py` + `tests/` | Khớp 100% `schema.sql`, `cv-pipeline.schema.json`, `openapi.yaml` (kể cả runtime payload & `VIEW` `BR-05`) |
| 3 | **Worker-Kill Fault Safety** | Slice 4 | `tests/` (integration/fault test) | Kill `cv_worker/` → trong ≤ 10s chuyển `OFFLINE`/`UNKNOWN`, chốt `CAMERA_OFFLINE`, restart backoff có giới hạn |
| 4 | **Security & Privacy Checks** | Slice 1 → Slice 2 → Slice 4 | `tests/` (security/privacy suite) | `Host` allowlist (cả `GET`), cookie + `Origin`, `X-Worker-Token`, mask RTSP, chặn URI lạ, `anonymized=true`, TTL + 500 MB FIFO |
| 5 | **30-Minute Soak Test** | Slice 6 | Script benchmark riêng trong `scripts/` hoặc `training/` | 2 luồng chạy ≥ 30 phút: RAM tăng ròng `< 10%`, `0` crash, API P95 ≤ 300 ms, SSE P95 ≤ 5s |

---

## 6. Danh mục Kiểm chứng Thủ công (Human-Only Checks) & Quản trị Rủi ro

### 6.1. Hạng mục kiểm chứng bắt buộc bởi con người
- **Quyền riêng tư trực quan (`ADR-0004`, `NFR-07`):** Mở soi trực tiếp 100% mẫu ảnh `Snapshot` sinh từ bộ video thử nghiệm để chắc chắn không còn đọc được biển số hoặc nhận diện khuôn mặt.
- **Trải nghiệm UI & Khả năng tiếp cận ([spec.md](spec.md) Mục 6):** Thao tác vẽ/kéo đỉnh đa giác trên `Zone Editor` với góc camera thật; kiểm tra độ tương phản và độ rõ của bộ **Màu + Ký hiệu + Nhãn chữ** trên `Live Monitor`.
- **Kiểm thử khám phá (*Exploratory Testing*):** Chạy thử video thực tế ban đêm có đèn/mặt đường ướt và kịch bản rút cáp/ngắt RTSP đột ngột để quan sát phản ứng thực của hệ thống và thông báo lỗi cho Operator.
- **Chốt nghiệm thu học thuật:** Xác nhận 4 *Open Questions* với GVHD và nâng trạng thái `DOC-INDEX`, `DOC-SPEC`, `DOC-ARCH`, `DOC-PLAN` từ `draft` → `approved`.

### 6.2. Quản trị 4 rủi ro thi công chính

| Rủi ro thi công ([architecture.md](architecture.md) Mục 9) | Ảnh hưởng | Kế hoạch dự phòng |
| --- | --- | --- |
| **Thiếu wheel GPU / xung đột CUDA trên Windows** | Không dùng được `CUDAExecutionProvider` | Khóa Python 3.12 trong `.venv`; fallback tự động về `OpenVINO` / `CPUExecutionProvider` (1–2 FPS) không chặn tiến độ |
| **Edge Startup Boost thoát tiến trình `< 2s`** | `launcher.py` dễ tắt nhầm `backend/` | Giữ `--user-data-dir` tạm riêng + cảnh báo chờ `Ctrl+C`; nếu vẫn bất ổn thì đổi lớp vỏ sang **Embedded WebView Shell** (`pywebview`) qua `Desktop Shell Seam` |
| **Độ chính xác video thực tế yếu (đêm/đường ướt)** | Không đạt `NFR-01`/`NFR-02` | Bổ sung tập đánh giá & fine-tune mô hình tách rời trong `training/`, xuất lại tệp `.onnx` mới mà không sửa code lõi |
| **Trễ tiến độ Frontend ở Slice 5** | Chưa kịp hoàn chỉnh UI trước hạn demo | Ưu tiên xong lõi `backend/` + `cv_worker/` (Slices 1–4) trước; dựng UI tối giản bám đúng 4 màn hình chức năng cốt lõi rồi mới trau chuốt giao diện |

---

## 7. Quy ước thực thi từng phiên làm việc với Coding Agent

- **Cắt lát nhỏ theo phiên:** Mỗi phiên chỉ triển khai đúng **1 slice** (hoặc 1 sub-slice như `4A`/`4B` nếu phạm vi lớn), kèm code + test song hành; tránh gộp nhiều slice trong cùng 1 lần sửa.
- **Tuân thủ khóa hợp đồng:** Không tự ý sửa `docs/*` hay `.agents/rules/*` khi đang triển khai mã nguồn; nếu phát hiện thiếu sót/mâu thuẫn thì dừng lại báo người dùng xác nhận trước.
- **Commit sạch theo từng mốc:** Dùng **Conventional Commits** (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`); tuyệt đối không commit `.db`, mô hình `.onnx`/`.pt`, ảnh/video thật, mật khẩu hay tệp tạm.
- **Cổng kết thúc phiên bắt buộc:** Chỉ chốt hoàn tất slice khi lệnh `.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` kết thúc với **exit code `0`** (`FAIL=0`, không bỏ qua test).
