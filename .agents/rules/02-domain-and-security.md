---
trigger: glob
globs: "apps/backend/**/*.py, apps/cv_worker/**/*.py, apps/desktop/**/*.py"
description: Bất biến nghiệp vụ, bảo mật STRIDE và quyền riêng tư cho backend/worker/desktop.
---

# Bất biến nghiệp vụ & Bảo mật (`STRIDE`)

> Chi tiết quy tắc và lược đồ xem tại [docs/spec.md](../../docs/spec.md), [docs/architecture.md](../../docs/architecture.md) và `docs/contracts/`.

## 1. Bất biến nghiệp vụ & Dữ liệu
- Thời gian luôn dùng chuẩn **ISO-8601 UTC tròn giây đuôi `'Z'`**; tọa độ đa giác chuẩn hóa trong `[0.0, 1.0]`.
- Khi camera mất tín hiệu, buộc chuyển toàn bộ ô đỗ sang `UNKNOWN` (tuyệt đối không gộp vào `EMPTY`).
- Camera `OFFLINE` khi vi phạm đang mở thì tự chốt `ended_at` (`CAMERA_OFFLINE`) nhưng **giữ nguyên** `Violation.status`.
- Tắt hoặc xóa camera/vùng phải bảo toàn lịch sử vi phạm kèm nhãn tại thời điểm ghi nhận.

## 2. Bảo mật cục bộ (`STRIDE`)
- Mặc định chỉ lắng nghe `127.0.0.1` và kiểm tra allowlist header `Host` cho **100% yêu cầu HTTP (gồm cả `GET`)**.
- Bảo vệ mọi thao tác ghi `/api/v1/*` bằng cookie phiên (`HttpOnly; SameSite=Strict`) + cùng `Origin`.
- Tách token riêng cho kênh nội bộ worker (`X-Worker-Token`) và tắt mềm (`X-Shutdown-Token`).
- Khi bật LAN mode, chỉ mở đúng 3 endpoint chỉ đọc `FR-05` kèm `X-API-Key`; mọi đường dẫn khác ngoài `127.0.0.1` trả `403`.

## 3. Bảo vệ nguồn & Quyền riêng tư
- Ẩn/mask mật khẩu RTSP trước khi trả API đọc, ghi log hoặc báo lỗi.
- Chỉ chấp nhận scheme/đuôi file nguồn theo allowlist (`rtsp://`/`rtsps://`, `.mp4`/`.mkv`/`.avi`).
- Không lưu video gốc dài hạn; ảnh bằng chứng vi phạm phải che mờ vùng nhạy cảm **trong RAM trước khi ghi đĩa** (`anonymized = true`).
- Dọn ảnh tự động theo TTL song song hạn mức dung lượng đĩa FIFO.
