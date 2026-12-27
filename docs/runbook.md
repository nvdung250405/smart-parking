---
id: DOC-RUNBOOK
status: draft
owner: nvdung
updated: 2026-12-27
inputs:
  - spec.md
  - architecture.md
  - construction-plan.md
---

# Sổ tay Vận hành Cục bộ — Smart Parking (Chủ đề 12)

> Hướng dẫn cài đặt, khởi chạy, xử lý sự cố, sao lưu **Single-Writer SQLite WAL** và chạy cổng kiểm định cho mô hình **Hybrid Local Desktop App** (`Browser App-Mode Shell` / `Desktop Shell Seam`).

---

## 1. Yêu cầu môi trường

| Thành phần | Yêu cầu bắt buộc | Lưu ý quan trọng |
| --- | --- | --- |
| **Python** | **3.11 hoặc 3.12** (64-bit) | **Tránh Python 3.14**: `pyproject.toml` khóa `>=3.11,<3.13` do thiếu wheel dựng sẵn cho `onnxruntime` / `opencv-python-headless` trên Windows. |
| **Node.js** | **Node 22 LTS** | Chỉ cần khi build hoặc kiểm tra `apps/frontend/`; khi vận hành runtime chỉ cần bản build tĩnh `apps/frontend/dist/`. |
| **CPU / GPU** | **CPU-only bắt buộc**; GPU RTX 3050 Ti (4 GB VRAM) tùy chọn | Mặc định ưu tiên `CUDA → OpenVINO → CPU`; luôn vận hành được khi không có GPU (`1–2 FPS/camera` theo `NFR-04`). |
| **RAM** | Tối thiểu **4–8 GB RAM** cho vận hành cục bộ; khuyến nghị **16 GB RAM** khi phát triển & huấn luyện | Cấu hình mặc định đã tối ưu mức chiếm dụng runtime (`~200 MB` `cv_worker` + `~86 MB` `backend` + `~120–160 MB` Edge `--app`). |
| **Trình duyệt Desktop Shell** | Microsoft Edge hoặc Google Chrome | Dùng cho `Browser App-Mode Shell` (`--app` kèm `--user-data-dir` tạm riêng). |
| **Hệ điều hành** | Windows 10/11 (khuyến nghị PowerShell 5.1+) | Có thể chạy `backend/` và `cv_worker/` trên Linux/macOS để phát triển. |

---

## 2. Cài đặt & Build 1 lần

### 2.1. Môi trường Python runtime & dev

```powershell
# Tạo .venv bằng Python 3.12 (không dùng Python 3.14)
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -e ".[dev,cv]"
```

> **Tách biệt huấn luyện:** Tuyệt đối **không** cài `torch` hoặc `ultralytics` vào `.venv` runtime của ứng dụng. Mọi thao tác huấn luyện, đánh giá và xuất `.onnx` đặt tách rời trong `training/` theo `ADR-0002` ([architecture.md](architecture.md) Mục 3.3).

### 2.2. Build tĩnh Frontend SPA

```powershell
cd apps/frontend
npm ci
npm run build
cd ../..
```

Kết quả build nằm tại `apps/frontend/dist/` và được `backend/` phục vụ cùng origin (`127.0.0.1:<port>`).

---

## 3. Khởi chạy & Tắt sạch

### 3.1. Chạy ứng dụng tiêu chuẩn (1 lệnh qua `start.ps1` & `.env`)

1. **(Tùy chọn) Tạo tệp `.env` cục bộ từ mẫu chuẩn:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Sửa `.env` để tùy biến `APP_HOST`, `APP_PORT`, `APP_DB_PATH`, `APP_MODEL_PATH`, `APP_WORKER_INPUT_SIZE`, `APP_ALLOWED_HOSTS`, `APP_EXTERNAL_API_KEY`, `APP_WORKER_SPAWN_ENABLED` hoặc các biến tinh chỉnh hiệu năng `cv_worker/` bên dưới.
   - **Thứ tự ưu tiên cấu hình:** biến môi trường shell `>` tệp `.env` `>` giá trị mặc định.
   - **Bảo mật phiên:** tuyệt đối **không** đặt `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_WORKER_TOKEN` vào `.env`; launcher/backend luôn tự sinh ngẫu nhiên mỗi phiên và bỏ qua nếu phát hiện trong `.env`.
   - Tệp `.env` chỉ được nạp trong `apps/desktop/launcher.py` (không nạp trong `backend/` hay `cv_worker/` để tránh nhiễm môi trường `pytest`/`soak_test.py`).
2. **Khởi chạy bằng 1 lệnh trên Windows (PowerShell):**
   ```powershell
   .\start.ps1
   ```
   - Tự kiểm tra `.venv`, tự build `apps/frontend/dist/` nếu thiếu (hoặc ép build lại bằng `.\start.ps1 -BuildFrontend`), hỗ trợ chọn tệp cấu hình riêng (`.\start.ps1 -EnvFile .env.lan`).
   - Có thể chạy trực tiếp entrypoint sau khi cài editable (`pip install -e ".[dev,cv]"`): `.\.venv\Scripts\smart-parking.exe` hoặc `.\.venv\Scripts\python.exe -m apps.desktop.launcher`.
- Launcher (`apps/desktop/launcher.py`) tôn trọng `APP_HOST` (mặc định `127.0.0.1`) và `APP_PORT` (để trống = tự chọn cổng trống), sinh `APP_LAUNCH_TOKEN` (hiệu lực **dùng 1 lần trong tối đa 120 giây**) và `APP_SHUTDOWN_TOKEN`, poll `GET /api/health/ready` và mở cửa sổ `Browser App-Mode Shell` kèm bộ cờ tối giản tiến trình nền (`--disable-extensions`, `--disable-background-networking`, `--disable-component-update`) trong `--user-data-dir` tạm riêng.
- Khi không khai báo `APP_MODEL_PATH`, `apps/cv_worker/worker.py` tự tìm `models/yolo.onnx`. Nếu tệp không tồn tại, worker rơi về `NullDetector` (CPU) kèm cảnh báo log.
- Các biến môi trường `Desktop Shell Seam` chuẩn: `APP_HOST`, `APP_PORT`, `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_DB_PATH` (tùy chọn `APP_ENV_FILE`, `APP_WORKER_INPUT_SIZE`, `APP_WORKER_SPAWN_ENABLED`).
- `APP_WORKER_INPUT_SIZE` là biến **tùy chọn**: khi bỏ trống hoặc không đặt, `cv_worker/` tự suy diễn kích thước đầu vào hình vuông tĩnh từ tensor đầu vào của `models/yolo.onnx` (ví dụ tự nhận `960` với `yolo11s@960` theo [ADR-0006](adr/0006-yolo11s-960-inter-area.md)); chỉ đặt khi cần ghi đè tường minh.

**Biến tinh chỉnh hiệu năng `cv_worker/` (tùy chọn):**

| Biến | Mặc định | Tác dụng / Khi nào nên đổi |
| --- | --- | --- |
| `APP_WORKER_MAX_FPS` | `1.5` trên `CPU`; không giới hạn trên `CUDA`/`OpenVINO` | Giá trị fallback khi `worker_max_fps` trong màn hình **Camera & Hệ thống → Cấu hình hệ thống** đặt ở **Tự động (`null`)**. Có thể chỉnh trực tiếp `worker_max_fps` (`null` Tự động, `0` Không giới hạn, hoặc `0.5–30 FPS/cam`) ngay trên giao diện và áp dụng nóng tức thì mà không cần khởi động lại. |
| `APP_WORKER_CPU_MEM_ARENA` | `false` | Tắt CPU Memory Arena của ONNX Runtime để tiết kiệm `~300 MB` RAM; đặt `true` trên máy dư RAM nếu ưu tiên giảm `~15–20 ms` độ trễ suy luận. |
| `APP_WORKER_ORT_SPINNING` | `false` | Tắt busy-spin thread pool của ONNX Runtime để giảm tải CPU khi nghỉ pacing từ `~64%` xuống `~30%`; đặt `true` nếu cần giảm độ trễ đánh thức luồng. |
| `APP_WORKER_DECODE_THREADS` | `2` | Giới hạn số luồng giải mã FFmpeg/OpenCV mỗi camera (`CAP_PROP_N_THREADS`), giảm `~118 MB` RAM so với mở toàn bộ luồng CPU; tăng nếu cần giải mã luồng bitrate rất cao. |
| `APP_WORKER_INTRA_THREADS` | Để trống (tự động ORT) | Ghi đè `intra_op_num_threads` của ONNX Runtime khi cần ép số luồng cố định trên máy đặc thù. |

### 3.2. Tắt sạch (Graceful Shutdown)

- **Cách chuẩn:** Đóng cửa sổ ứng dụng hoặc nhấn `Ctrl+C` tại terminal đang chạy `launcher.py`.
- Launcher tự gọi `POST /__internal/shutdown` (header `X-Shutdown-Token`) để `backend/` dừng `cv_worker/`, chạy `PRAGMA wal_checkpoint(TRUNCATE)` rồi thoát mềm và xóa thư mục `--user-data-dir` tạm. Nếu quá 4 giây chưa thoát, launcher tự chuyển sang `terminate()`/`kill()`.

### 3.3. Bật chế độ LAN chỉ đọc cho `External Consumer App` (`FR-05`)

Chỉ bật khi thực sự cần chia sẻ trạng thái chỗ trống trên mạng nội bộ:

1. Đặt khóa xác thực, host lắng nghe và danh sách `Host` LAN hợp lệ trong biến môi trường trước khi khởi chạy `backend/`:
   ```powershell
   $env:APP_EXTERNAL_API_KEY = "<chuoi-ngau-nhien-toi-thieu-32-ky-tu>"
   $env:APP_HOST = "0.0.0.0"   # Chỉ dùng khi truy vấn từ thiết bị LAN
   $env:APP_ALLOWED_HOSTS = "<ip-lan-cua-may-chu>"   # Ví dụ: 192.168.0.107
   ```
   > **Bảo vệ DNS Rebinding (`NFR-06`):** Bắt buộc khai báo tường minh IP/hostname LAN trong `APP_ALLOWED_HOSTS` (phân tách bằng dấu phẩy); tuyệt đối **không** dùng wildcard `*`. Có thể lưu các biến trên (`APP_HOST=0.0.0.0`, `APP_PORT=8000`, `APP_ALLOWED_HOSTS`, `APP_EXTERNAL_API_KEY`) vào tệp riêng (ví dụ `.env.lan`, không commit) rồi chạy `.\start.ps1 -EnvFile .env.lan`.
2. Bật `lan_readonly_enabled = true` trong màn hình **Camera & System Health** (hoặc `PATCH /api/v1/system/settings`).
3. Ứng dụng ngoài chỉ được gọi 3 endpoint chỉ đọc `FR-05` kèm header `X-API-Key`; mọi thao tác ghi hoặc đường dẫn UI từ IP ngoài `127.0.0.1` đều bị từ chối (`403`).

### 3.4. Chuẩn bị môi trường kiểm thử sạch (Clean-Room Staging)

```powershell
powershell -ExecutionPolicy Bypass -File scripts/staging/prepare_clean_room.ps1
```

Script dựng bản chạy cô lập với cơ sở dữ liệu trống để thực hiện kịch bản `ST-01` trong [test-plan.md](test-plan.md) mà không chạm vào `data/` của môi trường phát triển.

---

## 4. Bảng xử lý sự cố thường gặp

| Triệu chứng / Lỗi | Nguyên nhân gốc | Cách khắc phục |
| --- | --- | --- |
| `pip install -e ".[dev,cv]"` lỗi biên dịch wheel | Dùng Python 3.14 hoặc thiếu wheel dựng sẵn cho `onnxruntime`/`cv2` | Xóa `.venv`, tạo lại bằng `py -3.12 -m venv .venv` rồi cài lại `.[dev,cv]`. |
| Cửa sổ Edge tắt/bàn giao sớm (`< 2s`), tưởng app tự thoát | **Edge Startup Boost** trên Windows bàn giao tiến trình sang phiên nền | Quan sát cảnh báo trong terminal: `launcher.py` đã phát hiện `< 2s` và **giữ nguyên `backend/` chạy**. Mở URL hoặc nhấn `Ctrl+C` khi muốn tắt; nếu bất ổn kéo dài, có thể chuyển sang `Embedded WebView Shell` (`pywebview`). |
| Log ghi fallback `CPUExecutionProvider` dù máy có GPU | Chưa cài `onnxruntime-gpu` tương thích CUDA/cuDNN hoặc driver cũ | Xác minh hệ thống vẫn chạy bình thường ở CPU-only (`1–2 FPS/camera`). Muốn dùng GPU RTX 3050 Ti, kiểm tra driver NVIDIA/CUDA trước khi cài thêm provider GPU. |
| Không phát hiện xe; log cảnh báo `NullDetector` | Thiếu tệp mô hình tại `models/yolo.onnx` hoặc sai `APP_MODEL_PATH` | Đặt tệp `.onnx` đã xuất vào `models/yolo.onnx` hoặc đặt đúng biến `APP_MODEL_PATH`, sau đó khởi động lại ứng dụng. |
| Mở ảnh vi phạm nhận HTTP `410 Gone` | Ảnh `Snapshot` đã bị xóa do quá hạn TTL (`SNAPSHOT_EXPIRED_TTL`) hoặc bị thu hồi do chạm hạn mức 500 MB (`SNAPSHOT_EVICTED_QUOTA`) | Hành vi đúng theo `BR-06`/`ADR-0004`; siêu dữ liệu `Violation` vẫn được bảo toàn đầy đủ. |
| Camera đứng `OFFLINE`, báo lỗi nguồn RTSP | Sai mật khẩu RTSP, sai đường dẫn stream, mất mạng hoặc RTSP server chưa bật | Kiểm tra lại URI (`rtsp://`/`rtsps://`), tài khoản/mật khẩu (mật khẩu luôn bị ẩn trên API đọc/log), và kiểm tra kết nối mạng; `cv_worker/` sẽ tự reconnect theo backoff `1s → 2s → 4s → 15s`. |
| `403 Forbidden` khi gọi API từ trình duyệt hoặc script | Header `Host` không nằm trong allowlist hoặc thiếu `Origin`/cookie phiên `sp_session` | Truy cập qua đúng origin `http://127.0.0.1:<port>/__launch?t=<token>` và không giả mạo header `Host` hoặc `Origin`. |

---

## 5. Sao lưu & Dọn dẹp SQLite WAL an toàn

> **Cảnh báo:** Tuyệt đối **không** copy nóng duy nhất tệp `data/parking.db` khi tiến trình đang ghi mà bỏ quên `parking.db-wal` và `parking.db-shm` — bản sao sẽ bị thiếu giao dịch hoặc hỏng cấu trúc.

### 5.1. Sao lưu an toàn (chọn 1 trong 2 cách)

1. **Sao lưu nguội (khuyến nghị):** Đóng mềm ứng dụng (chờ `PRAGMA wal_checkpoint(TRUNCATE)` hoàn tất và kiểm tra không còn tiến trình Python đang mở DB), sau đó sao chép `data/parking.db` sang thư mục backup ngoài repo.
2. **Sao lưu nóng bằng API SQLite `.backup`:** Khi cần sao lưu lúc đang chạy, dùng lệnh chuẩn SQLite qua Python để tạo snapshot nhất quán nguyên tử:
   ```powershell
   .\.venv\Scripts\python.exe -c "import sqlite3; src=sqlite3.connect('data/parking.db'); dst=sqlite3.connect('backup_parking.db'); src.backup(dst); dst.close(); src.close()"
   ```

### 5.2. Dọn dẹp log và ảnh cục bộ

- **`data/logs/`:** Đã xoay vòng tự động (`RotatingFileHandler`); chỉ xóa thủ công các tệp log cũ đã nén/đóng khi không còn sử dụng.
- **Bảng `camera_status_logs` (SQLite):** Được tác vụ nền `_run_storage_cleanup` trong `backend/` tự động tỉa định kỳ (giữ tối đa **10.000 dòng mới nhất** trong vòng **30 ngày**) để chống phình kích thước cơ sở dữ liệu khi vận hành dài ngày.
- **`data/snapshots/`:** Tự động dọn nền theo TTL (7–30 ngày, mặc định 14 ngày) và hạn mức **500 MB FIFO**. Nếu cần dọn cưỡng bức môi trường thử nghiệm, tắt sạch ứng dụng trước khi xóa nội dung trong `data/snapshots/` (tránh lệch trạng thái khi test).
- **Cấm commit:** Không bao giờ `git add` các tệp `.db`, `-wal`, `-shm`, `.onnx`, ảnh/video thật hay log vào Git.

---

## 6. Cổng kiểm định nhanh

Chạy đầy đủ trước khi chốt thay đổi hoặc trước mỗi buổi kiểm thử Stage:

```powershell
# 1. Cổng kiểm định bắt buộc toàn repo (docs, contracts, AST, ruff, mypy, pytest và Frontend)
.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools --with-frontend

# 2. Kiểm thử Full-Stack E2E (Playwright Chromium + FastAPI/SQLite thật)
cd apps/frontend
npm run test:e2e
cd ../..
```

Xem chi tiết 2 tầng kiểm thử tự động (Construction theo module vs System liên-module), kịch bản kiểm thử nghiệm thu `ST-01`–`ST-12` và mẫu báo cáo `NFR-01`–`NFR-08` tại [test-plan.md](test-plan.md).
