---
id: ADR-0005
status: accepted
owner: nvdung
date: 2026-12-24
inputs:
  - ../spec.md
---

# ADR-0005: Hybrid Local Desktop App, Desktop Shell Seam & SQLite WAL Single-Writer

## 1. Context
Dự án được thực hiện bởi 1 người trong 8–10 tuần với chi phí $0, vận hành cục bộ trên laptop Windows (16 GB RAM, RTX 3050 Ti / CPU-only), đồng thời phải:
- Cung cấp trải nghiệm ứng dụng desktop gọn nhẹ, tự mở và tự tắt sạch không cần thao tác lệnh phức tạp.
- Mở giao diện truy vấn chỉ đọc cho `External Consumer App` (`FR-05`) và bảo vệ thao tác ghi bằng phiên cục bộ (`NFR-06`).
- Chạy ổn định ≥ 30 phút không tràn RAM, không sập toàn hệ thống khi luồng video gặp lỗi (`NFR-05`) và bảo toàn lịch sử `Violation` khi xóa `Camera`/`Zone` (`FR-01`, `FR-02`).

## 2. Decision
- **Mô hình Hybrid Local Desktop App & 1 tiến trình `cv_worker/` dùng chung ONNX session:** `desktop/` **chỉ khởi chạy và giám sát `backend/`** qua `Desktop Shell Seam`; `backend/` (Modular Monolith bằng FastAPI + uvicorn bind `127.0.0.1:<free_port>`, phục vụ React/Vite SPA tĩnh từ `frontend/dist/` + REST/SSE/MJPEG cùng origin) là bên duy nhất khởi chạy, giám sát và tắt sạch **1 tiến trình `cv_worker/` duy nhất** dùng chung 1 ONNX Runtime session cho 1–2 camera (tiết kiệm RAM/VRAM trên RTX 3050 Ti 4 GB, bên trong tách luồng ingestion cô lập ngoại lệ cho từng camera và gắn Windows Job Object / parent-PID guard).
- **Heartbeat Watchdog & Supervisor tại `backend/`:** Nếu quá 10s không nhận event/heartbeat từ `cv_worker/` (kể cả khi worker crash hoặc treo FFmpeg), `backend/` tự động chuyển camera sang `OFFLINE`, `SlotState` sang `UNKNOWN`, chốt `ended_at` (`CAMERA_OFFLINE`) và khởi động lại worker theo backoff có giới hạn số lần/phút.
- **Pluggable Desktop Shell Seam:** Khởi đầu bằng **Browser App-Mode Shell** (Edge/Chrome `--app` kèm `--user-data-dir` tạm riêng) và khóa 3 hợp đồng bất biến giữa `desktop/` và `backend/`:
  1. 5 biến môi trường (`APP_HOST`, `APP_PORT`, `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_DB_PATH`).
  2. Health probes (`GET /api/health/live` và `GET /api/health/ready` trả `200 OK` ngay khi `backend/` + SQLite sẵn sàng kèm trường `worker_status` = `READY` / `NO_CAMERAS` / `DEGRADED`, tránh deadlock khởi động khi chưa cấu hình camera).
  3. Vòng đời phiên & tắt sạch (`GET /__launch?t=<token>` cấp cookie `HttpOnly; SameSite=Strict` + `POST /__internal/shutdown` có header `X-Shutdown-Token` chạy checkpoint WAL).
  Nhờ ranh giới này, có thể nâng cấp lên **Embedded WebView Shell** (`pywebview`) hoặc **Native Sidecar Shell** (`Tauri`) mà không sửa lõi.
- **SQLite WAL Single-Writer:** Dùng SQLite nhúng (`data/parking.db`) bật `journal_mode=WAL`, `busy_timeout=5000`, `foreign_keys=ON`. Duy nhất `backend/` được đọc/ghi SQLite; `cv_worker/` đẩy sự kiện JSON qua HTTP/IPC nội bộ theo `cv-pipeline.schema.json`. Bảo toàn lịch sử `Violation` khi xóa `Camera`/`Zone` qua soft-delete (`deleted_at`) hoặc `ON DELETE SET NULL` kèm `zone_label_snapshot`.

## 3. Alternatives Considered

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Web Stack truyền thống + PostgreSQL + Docker** | Phức tạp hóa cài đặt cục bộ cho người dùng cuối, tốn thêm RAM nền cho Docker/PostgreSQL trên laptop 16 GB và dư thừa cho quy mô 1 bãi xe ($0, 1 người). |
| **Electron Desktop App** | Đóng gói kèm toàn bộ Chromium + Node runtime làm tăng lớn dung lượng cài đặt và tiêu tốn thêm vài trăm MB RAM tranh chấp với mô hình AI. |
| **Ứng dụng Desktop thuần PySide6/Qt** | Khó xây dựng công cụ vẽ đa giác (`Zone Editor`) linh hoạt bằng web canvas, đồng thời vẫn phải dựng thêm HTTP server riêng để đáp ứng đầu ra cho `External Consumer App` (`FR-05`). |

## 4. Consequences

### Positive
- Khởi chạy 1 lệnh, không cần cài dịch vụ DB hay Docker; tận dụng Edge/Chrome sẵn có trên Windows nên cực nhẹ RAM và phát triển nhanh trong 8–10 tuần.
- Tách `cv_worker/` giúp lỗi OpenCV/OOM không làm sập `backend/`; mô hình Single-Writer với SQLite WAL loại bỏ hoàn toàn lỗi tranh chấp khóa ghi giữa nhiều tiến trình.
- Đáp ứng tự nhiên `FR-05` (REST chỉ đọc sẵn trên `backend/`) và sẵn sàng nâng cấp lớp vỏ sang `pywebview`/`Tauri` hoặc viết lại worker bằng Rust (`cv_worker_rs/`).

### Negative / Trade-offs & Giảm thiểu
- **Phụ thuộc trình duyệt Chromium trên máy và hành vi Edge Startup Boost trên Windows:** Tiến trình trình duyệt có thể bàn giao sang tiến trình nền và thoát sớm `< 2s`. *Giảm thiểu:* dùng `--user-data-dir` tạm riêng, phát hiện thoát sớm `< 2s` để giữ backend chờ `Ctrl+C`, và dự phòng chuyển sang `Embedded WebView Shell` qua `Desktop Shell Seam`.
- **Chi phí tuần tự hóa JSON giữa `cv_worker/` và `backend/`:** Với 1–2 camera ở 1–10 FPS, lượng sự kiện trạng thái rất nhỏ (vài KB/s), ảnh hưởng hiệu năng không đáng kể.
- **Giới hạn mở rộng nhiều bãi đồng thời của SQLite:** Phù hợp hoàn hảo cho phạm vi MVP 1 bãi (`spec.md` mục 2.1); tầng `core/db` cô lập truy cập dữ liệu để thuận tiện thay thế CSDL nếu mở rộng sau đồ án.
