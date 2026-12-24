---
trigger: glob
globs: "apps/**/*.py, apps/**/*.{ts,tsx}"
description: Ranh giới kiến trúc và luật phụ thuộc một chiều cho Smart Parking (chi tiết tại docs/architecture.md).
---

# Ranh giới kiến trúc & Phụ thuộc

> Chi tiết sơ đồ và lý do thiết kế xem tại [docs/architecture.md](../../docs/architecture.md) và `docs/adr/`.

## 1. Lõi xác định `AI Sandwich` (`apps/cv_worker/`)
- `spatial.py` và `state_engine.py` chỉ dùng Python và toán học thuần.
- Tuyệt đối **cấm** import thư viện CV/AI/web/I/O (`cv2`, `onnxruntime`, `fastapi`, `sqlite3`, HTTP client).
- Mọi dấu thời gian phải truyền qua tham số tường minh để kiểm thử tất định 100%.

## 2. `Single-Writer SQLite WAL` (`apps/backend/`)
- Duy nhất `backend/` được mở kết nối đọc/ghi SQLite.
- Mọi connection mới bắt buộc bật `foreign_keys = ON` và `busy_timeout = 5000`.
- Cấm `cv_worker/` và `desktop/` chạm trực tiếp file DB.
- Cấm `backend/` import thư viện CV/AI (`cv2`, `onnxruntime`, `torch`, `ultralytics`) hay `desktop/`/`training/`.

## 3. Tách tiến trình & `Desktop Shell Seam` (`apps/desktop/`)
- Lớp vỏ desktop (`Hybrid Local Desktop App`) chỉ khởi chạy, kiểm tra sức khỏe và tắt mềm `backend/` qua hợp đồng `Desktop Shell Seam`.
- `backend/` là bên duy nhất khởi chạy, giám sát nhịp tim (heartbeat watchdog) và thu hồi 1 tiến trình `cv_worker/` dùng chung 1 phiên ONNX.

## 4. Cô lập `frontend/` và `training/`
- `frontend/` chỉ giao tiếp với `backend/` qua REST/SSE/MJPEG đúng `docs/contracts/openapi.yaml`.
- `training/` tách hẳn khỏi gói chạy runtime; không tạo phụ thuộc vòng tròn giữa các khối.
