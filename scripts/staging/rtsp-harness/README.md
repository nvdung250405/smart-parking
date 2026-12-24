# RTSP Test Harness (Stage Testing)

> **Phạm vi:** Bộ cấu hình này **chỉ giả lập nguồn camera RTSP bên ngoài** phục vụ kiểm thử Stage Testing. Ứng dụng **Smart Parking** chạy native trên máy host qua `apps.desktop.launcher` và **không** được đóng gói/chạy trong Docker.

## RTSP URIs

- Camera 1: `rtsp://testuser:testpass@127.0.0.1:8554/cam1`
- Camera 2: `rtsp://testuser:testpass@127.0.0.1:8554/cam2`

Nếu có video mẫu, đặt tại `./sample-media/cam1.mp4` và `./sample-media/cam2.mp4`. Nếu không có file mẫu, publisher tự động phát luồng `lavfi` `testsrc2=size=1280x720:rate=10`.

## Lệnh vận hành

Chạy tại thư mục `scripts/staging/rtsp-harness/`:

```powershell
# 1. Khởi động MediaMTX và RTSP publisher
docker compose up -d

# 2. Ngắt nguồn RTSP để kiểm chứng camera chuyển OFFLINE / slot chuyển UNKNOWN trong <= 10s
docker compose stop rtsp-publisher

# 3. Khôi phục nguồn RTSP để kiểm chứng tự kết nối lại trong <= 15s
docker compose start rtsp-publisher

# 4. Dọn dẹp toàn bộ harness sau khi kiểm thử
docker compose down
```
