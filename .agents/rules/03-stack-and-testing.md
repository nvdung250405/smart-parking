---
trigger: glob
globs: "apps/**/*.py, apps/**/*.{ts,tsx}, training/**/*.py, tests/**/*.py, scripts/**/*.py"
description: Chuẩn runtime, code hygiene, cleanup tài nguyên và chiến lược kiểm thử cho Smart Parking.
---

# Công nghệ, Code Hygiene & Kiểm thử

## 1. Runtime & Phạm vi tài nguyên
- Dùng Python **3.11 hoặc 3.12** trong `.venv` riêng (tránh 3.14); chi phí `$0`.
- Tối ưu chạy mượt trên laptop `16 GB RAM` / RTX 3050 Ti và bắt buộc chạy được **CPU-only**.
- Frontend dùng React + TypeScript strict (cấm `any`); trạng thái UI luôn kết hợp **Màu + Ký hiệu + Nhãn chữ**.

## 2. Code Hygiene & Validation
- Mọi payload ở ranh giới API và kênh worker phải validate đúng `docs/contracts/openapi.yaml` và `docs/contracts/cv-pipeline.schema.json`.
- Cấm comment lặp lại điều code đã rõ, cấm giữ dead code bằng comment-out.
- Cấm comment trang trí (`# =====`) hoặc `TODO`/`FIXME`/`HACK` mồ côi.
- Chỉ comment khi giải thích **tại sao (Why)**, bất biến hoặc ca biên.

## 3. Cleanup tài nguyên
- Mọi luồng đọc RTSP/video, tiến trình con `cv_worker/` và timer phải được đóng/thu hồi sạch khi dừng.
- Đóng kết nối SQLite sạch và chạy `PRAGMA wal_checkpoint(TRUNCATE)` khi tắt mềm `backend/`.
- Phía UI phải đóng `EventSource` (SSE) và hủy timer khi component unmount.

## 4. Chiến lược kiểm thử & Fitness Functions
- Tách bạch hoàn toàn mã nguồn sản phẩm với tệp kiểm thử theo 2 tầng:
  - **Kiểm thử nội bộ module (Construction):** `apps/<module>/tests/` và `training/tests/` (không đặt test lẫn trong `apps/frontend/src/`, không import chéo module khác).
  - **Kiểm thử liên-module / hệ thống:** `tests/` ở gốc repository (`smoke/`, `integration/`, `soak/`) và `apps/frontend/tests/e2e/` (Playwright full-stack).
- Bám sát 3 tầng kiểm thử:
  1. Unit test thuần xác định cho `spatial.py` và `state_engine.py`.
  2. Contract & Security test trên SQLite thật cho 31 endpoint và kiểm soát `STRIDE`.
  3. Fault-safety (watchdog khi `cv_worker/` chết) và Soak stability test.
- Tuyệt đối cấm comment-out, `@pytest.mark.skip` hoặc nới lỏng assertion của test đang fail để vượt cổng.
