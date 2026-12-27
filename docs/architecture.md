---
id: DOC-ARCH
status: draft
owner: nvdung
updated: 2026-12-27
inputs:
  - spec.md
---

# Kiến trúc Hệ thống Smart Parking (Chủ đề 12)

> Mô hình tổng thể: **Hybrid Local Desktop App** (Local Client–Server co-located) vận hành cục bộ trên 1 máy, tách tiến trình suy luận thị giác máy tính theo mẫu **AI Sandwich** và giữ ranh giới **Desktop Shell Seam** sạch để nâng cấp lớp vỏ mà không sửa lõi nghiệp vụ.

---

## 1. Quality Goals & Architectural Constraints

### 1.1. Top 5 thuộc tính chất lượng ưu tiên

| Ưu tiên | Thuộc tính chất lượng | Yêu cầu nguồn (`spec.md`) | Chiến lược kiến trúc chính |
| :---: | --- | --- | --- |
| 1 | **Độ tin cậy & Độ chính xác nghiệp vụ** | `NFR-01`, `NFR-02`, `BR-01`–`BR-05` | Kẹp suy luận AI trong lớp logic xác định (AI Sandwich): ground-contact + bottom-band, debounce 5s/3s, grace period 5s, mất tín hiệu chuyển `UNKNOWN`. |
| 2 | **Hiệu năng thích nghi phần cứng** | `NFR-03`, `NFR-04` | Suy luận ONNX Runtime ưu tiên `CUDA → OpenVINO → CPU` fallback; hàng đợi hữu hạn `drop-oldest`; MJPEG chỉ bật theo nhu cầu. |
| 3 | **Ổn định dài hạn & Cô lập lỗi** | `NFR-05`, `FR-01` | Tách `cv_worker/` thành tiến trình riêng để lỗi OpenCV/OOM không làm sập `backend/`; SQLite WAL + Single-Writer; tự reconnect RTSP có backoff. |
| 4 | **Bảo mật cục bộ & Quyền riêng tư** | `NFR-06`, `NFR-07`, `BR-06` | Mặc định bind `127.0.0.1`, phiên cục bộ bằng cookie `HttpOnly; SameSite=Strict` + kiểm tra `Origin`; che mờ ảnh trước khi ghi đĩa + job dọn TTL. |
| 5 | **Khả năng bảo trì & Tiến hóa** | `NFR-08`, `FR-05`, `BR-07` | Modular Monolith theo domain, hợp đồng JSON rõ ràng (`Desktop Shell Seam`, `cv-pipeline.schema.json`), tọa độ chuẩn hóa `[0..1]`, tách rời `training/`. |

### 1.2. Ràng buộc kiến trúc
- **Vận hành & Chi phí:** 1 người phát triển (8–10 tuần), chi phí hạ tầng $0, phát triển/kiểm định trên 1 laptop cục bộ (16 GB RAM, GPU RTX 3050 Ti) và tối ưu runtime để vận hành ổn định trên máy chốt bảo vệ **4–8 GB RAM** ở chế độ CPU-only (`1–2 FPS/camera`).
- **Môi trường Python:** Dùng **Python 3.11 hoặc 3.12** trong `.venv` riêng (không dùng Python 3.14 ở runtime do tương thích wheel của OpenCV/ONNX Runtime/CUDA).
- **Giới hạn MVP:** Không xây dựng tài khoản/đăng nhập đa người dùng; không dùng PostgreSQL, Docker, Kafka hay microservices; khởi tạo sẵn 1 `ParkingLot` mặc định (`spec.md` mục 1.3 & 3.1).

---

## 2. Context & Scope (C4 Context)

```mermaid
flowchart LR
    Op["Operator / Admin\n(Bảo vệ & Quản trị cục bộ)"]
    Ext["External Consumer App\n(Bảng điện tử / App ngoài)"]
    Cam["Camera RTSP / Video File\n(1–2 luồng cố định)"]

    subgraph LocalHost["Máy cục bộ (127.0.0.1 — $0 Infra)"]
        Sys["Smart Parking System\n(Hybrid Local Desktop App)"]
        Store[("Local Storage\nSQLite WAL + Snapshots + Logs")]
    end

    Op -->|"UI cục bộ (Monitor, Zone Editor,\nViolations, System Health)"| Sys
    Ext -->|"REST chỉ đọc chỗ trống\n(FR-05, tùy chọn LAN + API Key)"| Sys
    Cam -->|"Luồng khung hình\n(RTSP / File giả lập)"| Sys
    Sys <-->|"Đọc/ghi trạng thái, vi phạm,\nảnh che mờ & log xoay vòng"| Store
```

---

## 3. Building Block View & Dependency Rules

### 3.1. Cấu trúc Container & Component

```mermaid
flowchart TB
    subgraph Shell["desktop/ (Desktop Shell Seam)"]
        Launcher["Browser App-Mode Shell\n(Edge/Chrome --app + temp profile)"]
    end

    subgraph WebUI["frontend/ (React/Vite SPA build)"]
        SPA["Static SPA (frontend/dist/)\nLive | Zones | Violations | Health"]
    end

    subgraph Backend["backend/ (FastAPI Modular Monolith — 127.0.0.1:<port>)"]
        API["REST /api/v1/* + SSE + MJPEG (ring buffer=1)\n+ /api/health/* + /__launch + /__internal/*"]
        Dom["Domains: cameras | zones | monitoring | violations\n+ Heartbeat Watchdog & Worker Supervisor"]
        DB["core/db (SQLite WAL — Single-Writer)"]
        API --> Dom --> DB
    end

    subgraph Worker["cv_worker/ (1 tiến trình Python cô lập, dùng chung 1 ONNX session cho 1–2 cam)"]
        Ing["ingestion\n(1 luồng/cam cô lập ngoại lệ + drop-oldest)"]
        Det["detector\n(Strategy + 1 ONNX Runtime session)"]
        DetLogic["spatial.py + state_engine.py\n(Thuần toán/trạng thái xác định)"]
        Priv["privacy\n(Che mờ biển số/mặt)"]
        Rep["reporter\n(JSON events + PUT JPEG frame theo nhu cầu)"]
        Ing --> Det --> DetLogic --> Priv --> Rep
    end

    Train["training/ (Offline — tách khỏi runtime)"] -.->|"Xuất file .onnx vào models/"| Det

    Launcher -->|"Env vars + health probe +\n/__launch + /__internal/shutdown"| API
    Launcher -.->|"Mở cửa sổ app tới origin cục bộ"| SPA
    SPA <-->|"Same-origin HTTP / SSE / MJPEG"| API
    Rep -->|"POST /__internal/worker/events +\nPUT /__internal/worker/cameras/{id}/frame"| API
    DB <--> SQLite[("data/parking.db\n(WAL, FK=ON)")]
```

### 3.2. Bảng trách nhiệm các khối

| Khối | Trách nhiệm chính | Truy vết `spec.md` |
| --- | --- | --- |
| `desktop/` | Cấp port động, **chỉ khởi chạy và giám sát `backend/`** qua `Desktop Shell Seam`, mở cửa sổ ứng dụng không thanh địa chỉ, xử lý đóng sạch & dọn profile tạm. | `NFR-05`, `NFR-06` |
| `frontend/` | Giao diện 4 màn hình (`Live Monitor`, `Zone Editor`, `Violations`, `Camera & System Health`) biên dịch tĩnh vào `frontend/dist/`. | `FR-01`–`FR-06`, Mục 6 |
| `backend/` | Phục vụ SPA + REST/SSE/MJPEG (từ ring buffer RAM `size=1`) cùng origin; quản lý cấu hình `Camera`/`Zone`, xử lý `Violation`, cung cấp đầu ra chỗ trống ngoài; **bên duy nhất** khởi chạy/giám sát (`Heartbeat Watchdog & Supervisor`)/tắt sạch tiến trình `cv_worker/`, ghi SQLite và dọn TTL/hạn mức đĩa. | `FR-01`–`FR-06`, `BR-05`, `BR-06`, `NFR-05`, `NFR-06` |
| `cv_worker/` | **1 tiến trình Python duy nhất** dùng chung 1 ONNX Runtime session cho 1–2 camera (tách luồng ingestion cô lập theo camera); tính hình học (`spatial.py`), chạy máy trạng thái (`state_engine.py`), che mờ `Snapshot`, đẩy JSON event và chỉ đẩy JPEG frame khi `stream_needed = true`. | `BR-01`–`BR-07`, `NFR-01`–`NFR-05`, `NFR-07` |
| `training/` | Huấn luyện, đánh giá trên `PKLot`/`CNRPark+EXT` + video thực tế và xuất mô hình `.onnx`; hoàn toàn tách khỏi gói chạy runtime. | `NFR-01`, `NFR-02`, `NFR-04` |

### 3.3. Quy tắc phụ thuộc một chiều (Dependency Rules)
- **Cấm ngược chiều lõi xác định:** `cv_worker/spatial.py` và `cv_worker/state_engine.py` chỉ dùng thư viện chuẩn/toán học thuần; **tuyệt đối cấm import** `cv2`, `onnxruntime`, `fastapi` hay module I/O để unit test chạy độc lập, tái lập 100%.
- **Single-Writer SQLite:** Duy nhất `backend/core/db` được mở kết nối đọc/ghi `data/parking.db`. **Cấm** `cv_worker/` và `desktop/` truy cập trực tiếp tệp SQLite.
- **Tách biệt lớp vỏ & huấn luyện:** `backend/` và `cv_worker/` **cấm import** `desktop/` hoặc `training/`. `frontend/` chỉ giao tiếp qua REST/SSE/MJPEG của `backend/`.
- **Ranh giới `Desktop Shell Seam` (3 hợp đồng bất biến giữa `desktop/` và `backend/`):**
  1. *5 biến môi trường:* `APP_HOST`, `APP_PORT`, `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_DB_PATH`.
  2. *Health probes:* `GET /api/health/live` (tiến trình sống) và `GET /api/health/ready` (trả `200 OK` ngay khi `backend/` và SQLite sẵn sàng để luôn mở được UI kể cả khi chưa có camera hoặc camera đang `OFFLINE`; trạng thái worker/model nằm trong trường JSON `worker_status`: `READY` / `NO_CAMERAS` / `DEGRADED`; chỉ trả `503` nếu DB/backend chưa sẵn sàng).
  3. *Vòng đời:* `GET /__launch?t=<one_time_token>` (đổi token dùng 1 lần lấy cookie phiên `HttpOnly; SameSite=Strict` rồi redirect `302` về `/`) và `POST /__internal/shutdown` (header `X-Shutdown-Token`, thoát mềm + checkpoint WAL). Nếu trình duyệt Windows bàn giao tiến trình nền sớm (`< 2s`, ví dụ Edge Startup Boost), `desktop/` phát hiện sớm và giữ tiến trình chạy chờ `Ctrl+C` hoặc chuyển cơ chế kiểm tra cửa sổ thay vì tắt nhầm backend.

---

## 4. Runtime Flows

### 4.1. Luồng 1 — Khởi động & Tắt sạch
1. `desktop/` tìm 1 cổng trống trên `127.0.0.1`, sinh `APP_LAUNCH_TOKEN` và `APP_SHUTDOWN_TOKEN` ngẫu nhiên, khởi chạy `backend/` với 5 biến môi trường chuẩn.
2. `backend/` khởi tạo `data/parking.db` (bật `WAL`, `busy_timeout=5000`, `foreign_keys=ON`, đảm bảo có 1 `ParkingLot` mặc định), sẵn sàng trả `200 OK` tại `/api/health/ready` kèm `worker_status` (`NO_CAMERAS` nếu chưa bật camera nào, `READY`/`DEGRADED` khi đang chạy). Nếu có camera `enabled=true`, `backend/` spawn **1 tiến trình `cv_worker/` duy nhất** (dùng chung 1 ONNX session cho 1–2 camera, gắn Windows Job Object hoặc giám sát parent-PID/`stdin` để worker tự thoát nếu `backend/` dừng đột ngột).
3. `desktop/` poll `GET /api/health/ready` cho tới khi nhận `200 OK` (không bị deadlock khi chưa cấu hình camera), sau đó mở trình duyệt `--app=http://127.0.0.1:<port>/__launch?t=<token>` kèm `--user-data-dir` tạm riêng; `backend/` cấp cookie phiên và redirect `302` về `/`.
4. Khi cửa sổ đóng (hoặc nhận `Ctrl+C`), `desktop/` gọi `POST /__internal/shutdown` kèm `X-Shutdown-Token` → `backend/` gửi tín hiệu dừng `cv_worker/`, chạy `PRAGMA wal_checkpoint(TRUNCATE)` rồi thoát mềm; nếu quá timeout 3–5s chưa tắt thì `desktop/` gọi `terminate()` / `kill()` và dọn thư mục profile tạm.

### 4.2. Luồng 2 — Xử lý khung hình → Cập nhật UI
```mermaid
sequenceDiagram
    participant C as Camera RTSP/File
    participant W as cv_worker (AI Sandwich)
    participant B as backend (FastAPI + SQLite WAL)
    participant U as frontend (React SPA)

    C->>W: Frame mới (hàng đợi size=1..2, drop-oldest)
    W->>W: ONNX Detector (CUDA→OpenVINO→CPU)
    W->>W: spatial.py (dải đáy ≥25% thống nhất BR-01/BR-02)
    W->>W: state_engine.py (debounce 5s/3s BR-03, grace 5s BR-04)
    opt Phát hiện Violation mới (≥ ngưỡng T)
        W->>W: privacy.py che mờ biển số/mặt (BR-06)
    end
    W->>B: POST /__internal/worker/events (X-Worker-Token)
    B->>B: Ghi SQLite WAL (SlotState / Violation / Snapshot)
    B-->>W: 200 OK { config_version, stream_needed }
    opt config_version thay đổi (FR-02, FR-06)
        W->>B: GET /__internal/worker/config (X-Worker-Token)
        B-->>W: Danh sách Zone & ngưỡng mới (không đọc trực tiếp SQLite)
    end
    opt stream_needed = true (mở Live Monitor / lấy ảnh Zone Editor)
        W->>B: PUT /__internal/worker/cameras/{id}/frame (image/jpeg, 640p–720p)
        B->>B: Cập nhật ring buffer RAM size=1 (không mở RTSP thứ 2)
    end
    B-->>U: Đẩy sự kiện qua SSE (≤ 5s, NFR-03) & phát MJPEG từ ring buffer
```

### 4.3. Luồng 3 — Mất tín hiệu camera, Heartbeat Watchdog & Tự phục hồi (`BR-05`, `NFR-05`)
1. **Phía `cv_worker/`:** Mỗi luồng ingestion cô lập theo camera theo dõi `last_frame_at`; nếu quá **10 giây** không đọc được khung hình mới, worker báo `connectivity = OFFLINE` và tự thử reconnect theo exponential backoff có giới hạn (`1s → 2s → 4s → tối đa 15s`).
2. **Heartbeat Watchdog & Supervisor tại `backend/`:** `backend/` theo dõi `last_heartbeat_at` của từng camera. Nếu quá **10 giây** không nhận event/heartbeat từ `cv_worker/` (kể cả khi worker crash hoặc treo FFmpeg), `backend/` **tự động** chuyển camera sang `OFFLINE`, chuyển toàn bộ `SlotState` sang `UNKNOWN`, chốt `ended_at = last_frame_at` (`termination_reason = CAMERA_OFFLINE`) cho mọi `Violation` đang mở (giữ nguyên `Violation.status`), đẩy SSE ngay cho UI/`FR-05`, và tự khởi động lại `cv_worker/` theo backoff có giới hạn số lần/phút (tránh vòng lặp restart vô tận).

---

## 5. Deployment & Evolution View

### 5.1. Bố trí chạy 1 máy cục bộ
```text
smart-parking/
├── apps/ (desktop/, backend/, cv_worker/, frontend/dist/)
├── models/ (detector_fp16.onnx, detector_fp32.onnx)
├── data/ (parking.db, parking.db-wal, snapshots/, logs/)
└── training/ (tách rời, không đóng gói khi phát hành)
```

### 5.2. Hai cấu hình hiệu năng (`NFR-04`)

| Cấu hình | Execution Provider | Độ phân giải suy luận | Tốc độ mục tiêu | Ghi chú |
| --- | --- | --- | --- | --- |
| **CPU-only (Fallback)** | `OpenVINO` → `CPUExecutionProvider` | 416–960 px (FP32/INT8) | **1–2 FPS / camera** | Bỏ khung dư qua `drop-oldest`; tắt MJPEG khi không mở Live. Cấu hình tối ưu mặc định hiện hành cho `yolo11s@960` (`cv2.dnn.blobFromImage`, `enable_cpu_mem_arena=False`, `allow_spinning=0`, `CAP_PROP_N_THREADS=2`, `APP_WORKER_MAX_FPS=1.5`): thực đo 2 camera `1080p`/`720p` trên `i5-12450H` đạt **`1.43 FPS/cam`**, **`~199 MB` RAM worker** (giảm `~67%` so với `~689 MB` gốc ở `ST-10`) và **`~30%` CPU** (giảm `~53%` so với chế độ không giới hạn/spinning). Tham chiếu lịch sử `ST-10` 30 phút gốc theo [ADR-0006](adr/0006-yolo11s-960-inter-area.md) (trước khi bật giới hạn nhịp & tắt arena): `2.41 FPS/cam`, `~689 MB` RAM worker. |
| **GPU Laptop (RTX 3050 Ti)** | `CUDAExecutionProvider` | 640 px (FP16) | **≥ 5 FPS / camera** | Tận dụng VRAM 4 GB; giới hạn batch=1 để giữ RAM ổn định. |

### 5.3. Lộ trình tiến hóa không phá vỡ lõi
- **Lớp vỏ Desktop (`Desktop Shell Seam`):** MVP dùng **Browser App-Mode Shell** (Edge/Chrome `--app`) → có thể thay bằng **Embedded WebView Shell** (`pywebview`) hoặc **Native Sidecar Shell** (`Tauri`) mà không sửa 1 dòng code trong `backend/` hay `frontend/`.
- **Lớp suy luận (`cv_worker/`):** Nhờ giao tiếp hoàn toàn qua hợp đồng JSON `cv-pipeline.schema.json`, có thể viết thêm worker bằng Rust (`cv_worker_rs/` với `ort`) để giảm tải CPU/RAM nếu cần tối ưu sâu hơn.

---

## 6. Cross-Cutting Concepts

- **Conventions:** Tên trường JSON dùng `snake_case`; thời gian dùng **ISO-8601 UTC** (`2026-12-24T03:00:00Z`); tọa độ đa giác `Zone` chuẩn hóa trong đoạn `[0.0, 1.0]` (`BR-07`); API công khai gắn tiền tố `/api/v1/...`; lỗi trả về định dạng JSON thống nhất (`error_code`, `message`, `details`, `request_id`); lịch sử vi phạm (`FR-04`) hỗ trợ phân trang (`limit`, `offset`/`cursor`).
- **Resiliency & Performance:** Hàng đợi khung hình hữu hạn (`drop-oldest`) chống dồn RAM; 1 tiến trình `cv_worker/` dùng chung 1 ONNX session với luồng ingestion cô lập ngoại lệ cho từng camera và Windows Job Object / parent-PID guard; `Heartbeat Watchdog & Supervisor` tại `backend/` (timeout 10s + giới hạn số lần restart/phút); RTSP reconnect backoff; SQLite `WAL` + `busy_timeout=5000` + `foreign_keys=ON` + `temp_store=MEMORY` + `cache_size=-8000`; tắt sạch có timeout rơi về `terminate()`/`kill()`. Tối ưu hiệu năng bổ sung ở 4 lớp: (a) *Frontend* tách chunk `vendor-*` (`vendor-react`, `vendor-radix`, `vendor-icons`) + lazy-load route/modal, áp dụng `Cache-Control` (`no-cache` cho SPA HTML, `public, max-age=31536000, immutable` cho `/assets/*`), tự ngắt giải mã MJPEG khi ẩn tab (`visibilitychange`), `requestAnimationFrame` throttling cho `ZoneCanvas` và SSE; (b) *Backend* pre-decode ảnh JPEG vi phạm trước khi mở `write_transaction()`, khử truy vấn N+1 khi đồng bộ ô đỗ bằng `executemany`, cache `is_camera_enabled` / `camera_offline_timeout_sec` trên hot path và tự động tỉa bảng `camera_status_logs` (giữ tối đa `10.000` dòng / `30` ngày); (c) *CV Worker* tối ưu tiền xử lý bằng `cv2.dnn.blobFromImage`, tắt mặc định `enable_cpu_mem_arena` & thread pool spinning, giới hạn `CAP_PROP_N_THREADS=2` và hỗ trợ hot-reload trần nhịp suy luận `worker_max_fps` từ SQLite/UI (`Camera & Hệ thống → Cấu hình hệ thống`, fallback về `APP_WORKER_MAX_FPS` rồi mặc định `1.5 FPS/cam` trên CPU); (d) *Desktop* mở Edge/Chrome `--app` với cờ tắt extension/background networking/component update.
- **Security & Privacy (`NFR-06`, `NFR-07`, `BR-06` — Kiểm soát OWASP ASVS 5.0.0 / STRIDE):**
  - Mặc định `backend/` chỉ bind `127.0.0.1`. Áp dụng kiểm tra **allowlist header `Host` cho 100% yêu cầu HTTP (kể cả `GET`)** để chống DNS Rebinding. Nếu bật chế độ LAN cho `External Consumer App` (`FR-05`), chỉ mở nhóm endpoint chỉ đọc kèm xác thực `X-API-Key`.
  - Phiên cục bộ khởi tạo qua `GET /__launch?t=<token>` với **`launch_token` dùng 1 lần có TTL tối đa `120s`**. Mọi yêu cầu ghi (`POST`/`PUT`/`PATCH`/`DELETE`) trên `/api/*` bắt buộc có cookie phiên cục bộ (`HttpOnly; SameSite=Strict`) hợp lệ và vượt qua kiểm tra header `Origin`/`Host` cùng origin.
  - Kênh nội bộ giữa `cv_worker/` và `backend/` tách riêng hoàn toàn khỏi `/api/*` tại `POST /__internal/worker/events`, `GET /__internal/worker/config` và `PUT /__internal/worker/cameras/{id}/frame`, xác thực bằng header `X-Worker-Token` (token ngẫu nhiên do `backend/` sinh và truyền qua env khi spawn `cv_worker/`). `WorkerSupervisor` lọc bỏ tường minh `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_EXTERNAL_API_KEY` khỏi môi trường tiến trình con `cv_worker/`, đồng thời `cv_worker/` gắn formatter che bí mật toàn cục trên mọi log đầu ra.
  - **Giới hạn kích thước body & biên độ đầu vào (chống DoS):** Áp dụng kiểm tra trên cả `Content-Length` và luồng chunked body (`256 KB` cho thao tác ghi `/api/v1/*`, `16 MB` cho `/__internal/worker/events`, `512 KB` cho `/__internal/worker/cameras/*/frame` → trả `413 PAYLOAD_TOO_LARGE` kèm security headers), kết hợp giới hạn độ dài chuỗi (`lot_id ≤ 64`, `name ≤ 128`, `label ≤ 64`, `source_uri ≤ 1024`) và tối đa `64` đỉnh cho mỗi đa giác `Zone`.
  - **Bảo vệ `source_uri`:** Ẩn/mask mật khẩu trong RTSP `source_uri` trước khi trả về API đọc (`FR-01`), ghi log hoặc hiện thông báo lỗi; xác thực chặt chỉ cho phép scheme `rtsp://` hoặc `rtsps://` với nguồn RTSP và chỉ cho phép tệp video hợp lệ (`.mp4`, `.mkv`, `.avi`) với `VIDEO_FILE` để tránh đọc tệp tùy ý/SSRF.
  - **7 Security Headers bắt buộc trên phản hồi HTTP:** `Content-Security-Policy` (`default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; font-src 'self'; frame-src 'none'; form-action 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'`), `Cross-Origin-Resource-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`.
  - **Phòng thủ phía Client (SPA):** Mọi yêu cầu `fetch` có timeout `15s` (phân biệt hủy chủ động với quá giờ), chặn tải ảnh ngoài đường dẫn tương đối cùng origin `/api/v1/`, kiểm tra runtime schema guard cho mọi payload SSE, và tắt `autoComplete`/`spellCheck` trên ô nhập RTSP URI nhạy cảm.
  - Ảnh `Snapshot` được che mờ biển số/khuôn mặt **trong RAM trước khi ghi đĩa**; job nền trong `backend/` định kỳ xóa file ảnh quá hạn TTL (7–30 ngày) **song song với hạn mức dung lượng đĩa tối đa cho `data/snapshots/` (mặc định 500 MB, tự xóa FIFO ảnh cũ nhất kèm ghi log cảnh báo khi vượt ngưỡng)** nhưng giữ siêu dữ liệu `Violation`.
- **Observability (`NFR-08`):** Ghi log xoay vòng (`RotatingFileHandler`) vào `data/logs/`; thu thập và hiển thị trên `Camera & System Health` các chỉ số FPS thực tế, độ trễ xử lý, mức tiêu thụ RAM, Execution Provider đang dùng và nhật ký đổi trạng thái kết nối camera.
- **Architecture Fitness Functions (kiểm chứng tự động khi triển khai):**
  1. *Dependency Import Rules:* kiểm thử tĩnh xác nhận `spatial.py` & `state_engine.py` không import `cv2`/`onnxruntime`/`fastapi` và `cv_worker/` không mở SQLite.
  2. *Contract Validation:* kiểm định tự động `openapi.yaml`, `schema.sql` (WAL/FK/soft-delete) và payload `cv-pipeline.schema.json`.
  3. *Worker-Kill Fault Safety:* test buộc dừng `cv_worker/` xác nhận watchdog trong ≤ 10s chuyển `OFFLINE`/`UNKNOWN`, chốt `CAMERA_OFFLINE` và restart có giới hạn.
  4. *Security & Privacy Checks:* test allowlist `Host` (cả `GET`), cookie + `Origin` trên thao tác ghi, `X-Worker-Token`, mask mật khẩu RTSP, chặn scheme/đuôi tệp lạ, che mờ trước ghi và hạn mức 500 MB.
  5. *30-Minute Soak Test:* chạy liên tục ≥ 30 phút với 2 luồng giả lập đạt RAM tăng ròng < 10%, 0 crash và API P95 ≤ 300 ms (`NFR-04`, `NFR-05`).

---

## 7. Contract Boundaries

Các chi tiết lược đồ sẽ được khóa ở bước tiếp theo thành 3 tệp hợp đồng độc lập:

| Tệp hợp đồng sắp tạo | Phạm vi & Vai trò | Điểm ràng buộc kiến trúc quan trọng |
| --- | --- | --- |
| `contracts/openapi.yaml` | Hợp đồng REST/SSE/MJPEG giữa `frontend/`, `External Consumer App`, `desktop/`, `cv_worker/` và `backend/`. | Bao phủ `/api/v1/*` (`FR-01`–`FR-06`), `/api/health/live`, `/api/health/ready` (kèm `worker_status`), `/__launch`, `/__internal/shutdown`, kênh worker `/__internal/worker/events`, `/__internal/worker/config` và kênh binary `PUT /__internal/worker/cameras/{id}/frame` (`image/jpeg`, `X-Worker-Token`), mô hình lỗi thống nhất và phân trang. |
| `contracts/schema.sql` | Lược đồ SQLite nhúng do `backend/` làm **Single-Writer**. | Bật `WAL`, `foreign_keys=ON`; khởi tạo sẵn 1 `ParkingLot` mặc định; bảo toàn lịch sử `Violation` (kèm `termination_reason` và `zone_label_snapshot`) khi xóa `Camera`/`Zone` bằng soft-delete (`deleted_at`) hoặc `ON DELETE SET NULL`. |
| `contracts/cv-pipeline.schema.json` | JSON Schema cho thông điệp JSON giữa `cv_worker/` và `backend/` (tách khỏi kênh binary JPEG). | Chuẩn hóa payload `POST /__internal/worker/events` (trạng thái ô, sự kiện vi phạm kèm `started_at`, `ended_at`, `termination_reason`, `duration_sec`, ảnh đã che mờ, kết nối camera, metrics FPS/provider), phản hồi `{ config_version, stream_needed }` và payload `GET /__internal/worker/config`. |

---

## 8. Architecture Decision Records (ADR Index)

| ID | Tiêu đề | Trạng thái | Tệp ADR | Yêu cầu liên quan |
| --- | --- | :---: | --- | --- |
| `ADR-0001` | YOLO Object Detection kết hợp Điểm tiếp xúc mặt đất & Dải đáy | Accepted | [0001-yolo-ground-contact-detection.md](adr/0001-yolo-ground-contact-detection.md) | `BR-01`, `BR-02`, `NFR-01` |
| `ADR-0002` | Suy luận ONNX Runtime ưu tiên CPU-first & Tách `training/` | Accepted | [0002-onnx-cpu-first-inference.md](adr/0002-onnx-cpu-first-inference.md) | `NFR-04`, `NFR-05`, `NFR-08` |
| `ADR-0003` | Máy trạng thái xác định theo vùng (Debounce & Grace Period) | Accepted | [0003-zone-state-machine-debounce-grace.md](adr/0003-zone-state-machine-debounce-grace.md) | `BR-03`, `BR-04`, `NFR-02`, `NFR-03` |
| `ADR-0004` | Privacy-by-Design cho Snapshot (Che mờ trước ghi & TTL) | Accepted | [0004-privacy-by-design-snapshot-ttl.md](adr/0004-privacy-by-design-snapshot-ttl.md) | `BR-06`, `FR-04`, `NFR-07` |
| `ADR-0005` | Hybrid Local Desktop App, Desktop Shell Seam & SQLite WAL | Accepted | [0005-hybrid-local-desktop-sqlite-wal.md](adr/0005-hybrid-local-desktop-sqlite-wal.md) | `FR-05`, `NFR-05`, `NFR-06`, `NFR-08` |
| `ADR-0006` | Nâng cấp `yolo11s@960`, `cv2.INTER_AREA` & Tự suy diễn `input_size` | Accepted | [0006-yolo11s-960-inter-area.md](adr/0006-yolo11s-960-inter-area.md) | `BR-07`, `NFR-01`, `NFR-02`, `NFR-04`, `NFR-05`, `NFR-07` |
| `ADR-0007` | Fine-tune `yolo11s@960` góc Top-Down (VisDrone + COCO Replay) & Model Card | Accepted | [0007-yolo11s-960-finetune-topdown.md](adr/0007-yolo11s-960-finetune-topdown.md) | `BR-01`, `BR-02`, `NFR-01`, `NFR-02`, `NFR-04`, `NFR-07` |

---

## 9. Risks & Technical Debt

| Rủi ro / Nợ kỹ thuật | Mức độ | Ảnh hưởng | Hướng giảm thiểu |
| --- | :---: | --- | --- |
| **Xung đột phiên bản Python (3.14 vs 3.11/3.12)** | Cao | Thiếu wheel dựng sẵn cho `onnxruntime-gpu`/OpenCV gây lỗi cài đặt cục bộ. | Khóa `.venv` ở Python 3.11 hoặc 3.12 ngay từ bước thiết lập và ghi rõ trong hướng dẫn chạy. |
| **Edge Startup Boost thoát tiến trình sớm (`< 2s`) trên Windows** | Trung bình | `desktop/` có thể hiểu nhầm người dùng đã đóng cửa sổ và tắt sớm `backend/`. | Luôn cấp `--user-data-dir` tạm riêng; nếu tiến trình trình duyệt thoát `< 2s`, cảnh báo và giữ backend chờ `Ctrl+C` (hoặc nâng cấp lên `Embedded WebView Shell`). |
| **Giới hạn ghi đồng thời của SQLite WAL** | Thấp (MVP) | Nghẽn khóa ghi nếu mở rộng sang hàng chục camera hoặc nhiều bãi xe lớn. | Giữ mô hình Single-Writer tại `backend/`, gộp batch cập nhật khi trạng thái đổi; tầng `core/db` cô lập để chuyển đổi DB nếu mở rộng sau đồ án. |
| **Lệch logic tiền/hậu xử lý nếu thêm `cv_worker_rs/`** | Thấp | Kết quả nhận diện hoặc debounce giữa bản Python và Rust có thể sai khác nhẹ. | Dùng chung bộ test vector JSON theo `cv-pipeline.schema.json` và giữ toàn bộ công thức hình học/trạng thái có bộ test xác định đối chiếu chéo. |
