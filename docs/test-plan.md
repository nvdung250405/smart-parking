---
id: DOC-TEST-PLAN
status: draft
owner: nvdung
updated: 2026-12-29
inputs:
  - spec.md
  - architecture.md
  - construction-plan.md
---

# Kế hoạch Kiểm thử Thống nhất & Nghiệm thu — Smart Parking (Chủ đề 12)

> Tài liệu thống nhất toàn bộ **kiểm thử tự động (Automated Test Pyramid)** và **kiểm thử Stage / Nghiệm thu** đối chiếu trực tiếp `BR-01`–`BR-07`, `FR-01`–`FR-06` và `NFR-01`–`NFR-08` trong [spec.md](spec.md). Mọi chỉ số Stage chưa đo thực tế phải giữ nguyên trạng thái `PENDING_STAGE_TEST`.

---

## 1. Tầng kiểm thử tự động (Automated Test Pyramid)

Bộ kiểm thử tự động tách bạch hoàn toàn mã nguồn sản phẩm với tệp kiểm thử theo **2 tầng độc lập** (dùng chung hằng đường dẫn từ `tests/_helpers.py`), giúp mỗi module có thể phát triển và kiểm thử song song không đụng chạm nhau. Cổng kiểm định bắt buộc là `.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` (`0` test skipped; thêm `--with-frontend` để chạy kèm Frontend).

| Tầng | Nhóm | Vị trí | Phạm vi chính | Lệnh chạy nhanh |
| --- | --- | --- | --- | --- |
| **Module (Construction)** | **CV Worker** | `apps/cv_worker/tests/` | Unit test thuần xác định cho hình học chuẩn hóa (`spatial.py`), máy trạng thái vùng (`state_engine.py`), tiền/hậu xử lý ONNX & che mờ RAM (`detector.py`, `privacy.py`) | `.\.venv\Scripts\python.exe -m pytest -q apps/cv_worker/tests` |
| **Module (Construction)** | **Backend** | `apps/backend/tests/` | Contract test SQLite WAL `schema.sql` (`BR-05`, soft/hard delete), OpenAPI `3.1.0` & JSON Schema cho 31 endpoints, phục vụ SPA tĩnh (`contract/`); bảo mật cục bộ & chế độ LAN `FR-05` (`security/`) | `.\.venv\Scripts\python.exe -m pytest -q apps/backend/tests` |
| **Module (Construction)** | **Desktop** | `apps/desktop/tests/` | Unit test vòng đời `apps/desktop/launcher.py` (nạp `.env`, chặn token nhạy cảm, cấp port, health poll, tắt mềm, phát hiện thoát sớm `< 2s`) | `.\.venv\Scripts\python.exe -m pytest -q apps/desktop/tests` |
| **Module (Construction)** | **Training** | `training/tests/` | Hàm đánh giá `NFR-01`/`NFR-02`, export ONNX lazy-import và sinh video giả lập | `.\.venv\Scripts\python.exe -m pytest -q training/tests` |
| **Module (Construction)** | **Frontend (UI)** | `apps/frontend/tests/{unit,integration}/` | `Vitest` + Testing Library (tách hẳn khỏi `apps/frontend/src/`) cho 4 màn hình SPA, hình học chuẩn hóa ↔ pixel, primitives WCAG, tách biệt `UNKNOWN`/`EMPTY`, `410 Gone`, cleanup `EventSource`/MJPEG | `cd apps/frontend; npm run typecheck; npm run lint; npm run test; npm run build` |
| **System (Cross-Module)** | **System & Soak** | `tests/{smoke,integration,soak}/` | Smoke scaffold (`smoke/`); tích hợp liên-module thật `desktop ↔ backend`, `cv_worker ↔ backend ↔ SQLite`, Heartbeat Watchdog & Worker-Kill (`integration/`); helper/ngưỡng `soak_test.py`, YAML RTSP harness và smoke test soak (`soak/`) | `.\.venv\Scripts\python.exe -m pytest -q tests` |
| **System (Cross-Module)** | **Full-Stack E2E** | `apps/frontend/tests/e2e/` | Playwright Chromium chạy với `APP_WORKER_SPAWN_ENABLED=false` trên FastAPI `uvicorn` + SQLite WAL + `apps/frontend/dist/` thật (xác minh full-stack SPA ↔ FastAPI ↔ SQLite ↔ Worker Bridge API; suy luận ONNX thật được nghiệm thu ở Stage `ST-03`/`ST-04`/`ST-10`–`ST-12`) | `cd apps/frontend; npm run test:e2e` |

---

## 2. Phạm vi, Phân chặng & Cổng kiểm soát Stage Testing

Sau khi các tầng kiểm thử tự động ở Mục 1 và cổng `scripts/verify/run_all.py --strict-tools` đạt exit code `0`, hệ thống thực hiện **4 tầng kiểm thử Stage** nối tiếp nhau:

```text
Tầng 1: Clean-Room System Smoke       (ST-01 .. ST-05)
   → Tầng 2: Failover & Security      (ST-06 .. ST-09)
   → Tầng 3: Capacity & 30-Min Soak   (ST-10)
   → Tầng 4: Exploratory, Abuse-Case & AI Evaluation (ST-11 .. ST-12 + Mục 4–5)
```

- **Phân chặng dữ liệu để tránh tắc tiến độ:**
  - **Chặng A (chạy ngay với video tổng hợp + RTSP harness + `models/yolo.onnx` pretrained):** `ST-01`, `ST-02`, `ST-05`, `ST-06`, `ST-07`, `ST-08`, `ST-09`, `ST-10` (gồm Pipe-clean và 30-min Soak).
  - **Chặng B (bắt buộc ảnh `PKLot`/`CNRPark+EXT` + 1–2 clip bãi xe thật):** `ST-03`, `ST-04`, `ST-11`, `ST-12` và soi trực quan ảnh che mờ `NFR-07`.
- **Ngoài phạm vi Stage Test:** Kiểm thử tải đa người dùng/multi-tenant, đăng nhập tài khoản, PostgreSQL, Docker/Kafka, ALPR, xe máy hay thanh toán ([spec.md](spec.md) Mục 2.2).
- **Quy ước bằng chứng:** Lưu log/JSON/CSV kết quả vào thư mục cục bộ ngoài Git (`data/reports/` đã được ignore; không commit `.db`, ảnh/video thật hoặc tệp kết quả tạm).

### 2.1. Cổng kiểm soát quy trình (Entry / Suspension / Resumption / Exit & Defect Severity)

- **Entry Criteria (Điều kiện vào Stage):**
  - Khóa bản dựng theo 1 commit SHA cụ thể trên `main` (*code freeze* cho mỗi chu kỳ test).
  - `run_all.py --strict-tools --with-frontend` (`0 skipped`, gồm `docs`, `contracts`, `architecture`, `ruff`, `mypy`, `pytest` và `frontend.{typecheck,lint,test,build}` tạo `apps/frontend/dist/`) và `npm run test:e2e` đều đạt exit code `0`.
  - Ghi biên bản cấu hình máy thử cố định (CPU, RAM, GPU, phiên bản Windows, cắm sạc nguồn điện, tắt tác vụ nặng nền trước khi đo `ST-10`).
- **Phân loại mức độ lỗi (Defect Severity):**
  - **`Sev-1 (Blocker)`:** crash tiến trình, lộ mật khẩu RTSP/token, camera `OFFLINE` báo `EMPTY`, ảnh vi phạm chưa che mờ, mất dữ liệu `violations` khi xóa mềm camera/vùng.
  - **`Sev-2 (Major)`:** sai ngưỡng `NFR`, lỗi chức năng chính trên 4 màn hình, rò rỉ `EventSource`/MJPEG/tiến trình con.
  - **`Sev-3 (Minor)`:** lỗi hiển thị nhỏ, thông điệp chưa mượt nhưng không sai nghiệp vụ.
- **Suspension Criteria (Điều kiện tạm dừng):** Tạm dừng ngay chu kỳ Stage nếu xuất hiện bất kỳ lỗi `Sev-1` nào hoặc trượt `ST-01`/`ST-06` (không chạy tiếp 30 phút soak trên bản lỗi).
- **Resumption Criteria (Điều kiện tiếp tục):** Chỉ tiếp tục sau khi vá trên nhánh `fix/`, chạy xanh 100% Mục 1 và dựng lại Clean-Room Staging mới.
- **Exit Criteria (Điều kiện chốt nghiệm thu):** `0` lỗi `Sev-1`, `0` lỗi `Sev-2`, đạt tối thiểu toàn bộ `NFR-01`–`NFR-08`, và hoàn tất 100% `Human-Only Checks` ở Mục 5.

---

## 3. Ma trận kịch bản kiểm thử Stage (`ST-01`–`ST-12`)

| Mã | Chặng | Tầng | Tham chiếu | Thao tác / Lệnh thực hiện | Tiêu chí đạt (`Pass Criteria` / Oracle) |
| --- | :---: | :---: | --- | --- | --- |
| `ST-01` | A | 1 | `NFR-05`, `NFR-06`, `ADR-0005` | Chạy `scripts/staging/prepare_clean_room.ps1` rồi khởi chạy `apps.desktop.launcher` trên DB rỗng. | `GET /api/health/ready` trả `200 OK` (`worker_status = NO_CAMERAS`), cửa sổ `Browser App-Mode Shell` mở sạch không lỗi console; đóng cửa sổ thì `backend/` tắt mềm và checkpoint WAL sạch. |
| `ST-02` | A | 1 | `FR-01`, `FR-02`, `BR-07` | Thêm camera `VIDEO_FILE`, tạo/sửa/xóa vùng `PARKING_SLOT` và `NO_PARKING` trên **Zone Editor**; thử lưu đa giác `< 3` đỉnh, tự cắt và trùng nhãn. | Đa giác chuẩn hóa `[0..1]` được lưu và nạp lại đúng vị trí; các đầu vào lỗi bị từ chối rõ ràng (`INVALID_POLYGON`, `DUPLICATE_NAME`); xóa vùng không làm mất lịch sử `Violation`. |
| `ST-03` | B | 1 | `FR-03`, `BR-01`–`BR-03`, `NFR-03` | Tiền điều kiện: có `models/yolo.onnx` (không dùng `NullDetector`). Phát video thật có xe vào/ra và xe đỗ lấn 2 ô trên **Live Monitor**; theo dõi SSE/MJPEG; chuyển tab rồi quay lại. Đo SSE P95 bằng `soak_test.py` hoặc log timestamp DevTools/SSE. | `EMPTY`/`OCCUPIED` đổi đúng sau debounce `5s`/`3s`; xe đỗ lấn 2 ô đánh dấu cả 2 `OCCUPIED` (`BR-02`); SSE cập nhật P95 `≤ 5s`; `EventSource`/MJPEG ngắt sạch khi rời màn hình. |
| `ST-04` | B | 1 | `FR-01`, `FR-04`, `BR-04`, `BR-06`, `NFR-07` | Tiền điều kiện: có `models/yolo.onnx`. Để xe dừng trong vùng `NO_PARKING` vượt ngưỡng `T`; để video lặp qua biên EOF (`EOF_LOOP_RESET`); mở **Violations**, soi `Snapshot`, bấm `ACKNOWLEDGED` rồi `RESOLVED`. | Chỉ tạo **1** `Violation` `OPEN` cho đợt dừng liên tục; phát hết clip lặp lại không cộng dồn thời lượng dừng xuyên biên vòng lặp (`EOF_LOOP_RESET`); ảnh `anonymized = true` trước khi ghi đĩa; chuyển trạng thái không đổi `ended_at` đã chốt. |
| `ST-05` | A | 1 | `BR-06`, `FR-04`, `NFR-07` | Trên DB staging: (a) cập nhật `snapshots.expires_at` về quá khứ rồi khởi động lại `backend/` để kích hoạt `enforce_ttl`; (b) đặt `snapshot_quota_mb = 50` và nạp đủ ảnh vượt ngưỡng để kích hoạt FIFO; gọi `GET /api/v1/snapshots/{id}/image`. | Trả đúng HTTP `410 Gone` với mã `SNAPSHOT_EXPIRED_TTL` (ca a) và `SNAPSHOT_EVICTED_QUOTA` (ca b); UI hiển thị thông báo hết hạn lưu trữ (không vỡ trang) và giữ nguyên siêu dữ liệu `Violation`. |
| `ST-06` | A | 2 | `BR-05`, `NFR-05`, `ADR-0005` | Khi 2 camera đang chạy và có 1 `Violation` chưa chốt `ended_at`, buộc dừng tiến trình `cv_worker/`. | Trong `≤ 10s`, Heartbeat Watchdog chuyển camera sang `OFFLINE`, toàn bộ ô sang `UNKNOWN`, chốt `ended_at = last_frame_at` (`CAMERA_OFFLINE`, giữ nguyên `Violation.status`) và tự restart có giới hạn. |
| `ST-07` | A | 2 | `FR-01`, `BR-05`, `NFR-05` | Khởi chạy RTSP giả lập qua `scripts/staging/rtsp-harness`; cắt luồng `> 10s`, sau đó bật lại; thử cấu hình sai mật khẩu RTSP. | Cắt luồng → `OFFLINE`/`UNKNOWN`; bật lại → tự khôi phục trong `≤ 15s`; mật khẩu bị mask trên `CameraResponse`/log và không làm gián đoạn camera còn lại. |
| `ST-08` | A | 2 | `FR-05`, `BR-05`, `NFR-06` | Bật `lan_readonly_enabled = true` kèm `APP_EXTERNAL_API_KEY`; gọi 3 API chỉ đọc `FR-05` từ LAN có/không `X-API-Key` và gọi endpoint UI/ghi từ LAN. | Có `X-API-Key` đúng → `200 OK` (ô camera `OFFLINE` hiển thị `UNKNOWN`, không gộp vào `EMPTY`); thiếu/sai khóa → `401`; đường dẫn UI hoặc ghi từ LAN → `403`. |
| `ST-09` | A | 2 | `NFR-06`, STRIDE | Gửi request `GET` có header `Host` lạ (DNS Rebinding), gọi `POST`/`PATCH` thiếu cookie `sp_session` hoặc sai `Origin`, gọi `/__launch` lại lần 2 hoặc quá TTL `120s`, gửi body vượt ngưỡng và gọi `/__internal/worker/*` sai `X-Worker-Token`. | `Host` lạ → `403`; thiếu cookie/sai `Origin` → `401`/`403`; `launch_token` dùng lại hoặc quá TTL `120s` → `401`; sai `X-Worker-Token` → `401`; body vượt ngưỡng → `413`; đủ 7 security headers (`CSP`, `CORP`, `COOP`, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`) trên phản hồi. |
| `ST-10` | A | 3 | `NFR-04`, `NFR-05`, `NFR-03` | Chạy bước **Pipe-clean** `soak_test.py --duration-sec 180 --cameras 1 --with-mjpeg` trước; sau đó chạy bản nghiệm thu `soak_test.py --duration-sec 1800 --cameras 2 --with-mjpeg --model models/yolo.onnx` (cắm sạc, tắt tác vụ nặng nền). | Bản chốt bắt buộc `detector_mode = "onnx"`: `0` crash, tăng ròng `worker_rss_mb` và `backend_rss_mb` đều `< 10%` sau warmup, ghi nhận `max_wal_size_mb` ổn định, `mjpeg_frames_received > 0`, API P95 `≤ 300 ms`, SSE P95 `≤ 5s`, `1–2 FPS/cam` (CPU-only) hoặc `≥ 5 FPS/cam` (GPU). |
| `ST-11` | B | 4 | `NFR-01`, `BR-01`, `BR-02` | Chạy `training/eval_nfr.py` trên hai lát cắt `day_shadow` và `night_wet` (`PKLot`/`CNRPark+EXT` + video thực tế), kèm 3 kiểm tra hành vi ML (Mục 3.1). | `day_shadow`: `F1 ≥ 88%` (mục tiêu `≥ 92%`), `Precision(EMPTY) ≥ 90%` (mục tiêu `≥ 94%`); `night_wet`: `F1 ≥ 78%` (mục tiêu `≥ 85%`); đạt 3 kiểm tra hành vi ML. |
| `ST-12` | B | 4 | `NFR-02`, `BR-04` | Chạy `training/eval_nfr.py` trên tập kịch bản đỗ sai vùng cấm (có che khuất ngắn `≤ 5s` và rời vùng). | `Precision ≥ 75%`, `Recall ≥ 80%` (mục tiêu `≥ 85%`); sai số thời lượng dừng `≤ ±10s` (mục tiêu `≤ ±5s`) so với đo tay. |

### 3.1. ML Behavioral Sanity Checks (bổ sung cho `ST-11`/`ST-12`)

- **Invariance test (`BR-07`, `BR-01`):** Đánh giá cùng cảnh ở độ phân giải `1080p`, `720p`, `416px` và khi thêm đối tượng `person` đi qua ô trống → trạng thái các ô đỗ không thay đổi.
- **Perturbation test (`NFR-01`):** Giảm độ sáng hoặc thêm nhiễu nhẹ lên tập ảnh ban ngày để đo mức suy giảm `F1` và xác nhận không tụt đột biến trước khi thử video đêm thật.
- **Directional expectation test (`BR-01`, `BR-02`):** Tăng `bottom_band_ratio` (vd. `0.25 → 0.50`) trên cùng tập bounding box không được làm tăng số ô dự đoán `OCCUPIED`.

---

## 4. Session-Based Exploratory Charters (`EC-01`–`EC-04`, 30 phút/phiên)

Áp dụng cấu trúc `Explore <phân hệ> with <công cụ/dữ liệu> to discover <rủi ro>` kết hợp heuristics `Zero / One / Many`, `State / Interrupt`, `Boundary on/off point` và `Abuse-case`:

| Mã | Charter (30 phút/phiên) | Heuristics & Mũi nhọn kiểm tra |
| --- | --- | --- |
| `EC-01` | Explore **Live Monitor & Streaming** with `0 / 1 / 2` camera, DevTools Network và thao tác bật/tắt luồng liên tục to discover rò rỉ tài nguyên hoặc hiển thị sai `UNKNOWN`. | `Zero / One / Many`: `0 / 1 / 2` camera, `0 / 1 / 20+` vùng. `State / Interrupt`: ngắt mạng cục bộ, khởi động lại `backend/`, rời/quay lại tab liên tục; xác nhận không cộng nhầm `UNKNOWN` vào `EMPTY` và không rò `EventSource`/MJPEG. |
| `EC-02` | Explore **Zone Editor & State Interrupt** with camera `ONLINE`/`OFFLINE` và thao tác vẽ/chỉnh/xóa vùng to discover lệch tọa độ, lỗi đồng bộ cấu hình hoặc mất lịch sử vi phạm. | `State / Interrupt`: sửa/xóa vùng `NO_PARKING` đúng lúc có vi phạm đang mở; thu phóng cửa sổ trình duyệt (`BR-07`). `Boundary` & `Abuse-case`: `T = 4 / 5`, đa giác tự cắt, nhập `<script>` vào `label` → escape/chặn an toàn và gắn lỗi cạnh trường. |
| `EC-03` | Explore **Violations & Evidence Lifecycle** with bộ lọc tổ hợp, phân trang cursor và thao tác xác nhận nhanh to discover sai vòng đời trạng thái hoặc lỗi hiển thị ảnh đã thu hồi. | `Zero / One / Many`: `0` vi phạm, nhiều trang cursor. `Abuse-case`: double-click xác nhận/đóng, gửi chuyển ngược `RESOLVED → OPEN` (`409 INVALID_STATUS_TRANSITION`), mở ảnh `410` TTL/FIFO và xác nhận `Violation` vẫn còn sau xóa mềm camera/vùng. |
| `EC-04` | Explore **Camera/Settings, Desktop Shell & Security** with biên tham số, URI độc hại và DevTools Network to discover *mock drift*, lộ bí mật hoặc lỗi vòng đời launcher. | `State / Interrupt`: quan sát **Edge Startup Boost** thoát `< 2s`. `Boundary`: `ttl_days = 6 / 7 / 30 / 31`, `debounce = 0 / 1 / 2.5`, `worker_max_fps = null / 0 / 0.2 / 0.5 / 30 / 31` (xác nhận preset trên UI, chặn lỗi inline ngoài miền và hot-reload trực tiếp trong `cv_worker/` không cần restart). `Abuse-case`: `source_uri` `file://`, `http://`, `.txt`; xác nhận `0` lộ mật khẩu RTSP trên DOM/Network và đối chiếu payload thật với mock của Vitest. |

---

## 5. Checklist Human-Only Checks (Kiểm chứng bắt buộc bởi con người)

- [ ] **Soi trực quan quyền riêng tư (`NFR-07`, `ADR-0004`):** Mở trực tiếp 100% ảnh `Snapshot` sinh từ bộ video thử nghiệm để xác nhận không còn đọc được biển số hoặc nhận diện khuôn mặt người đi bộ.
- [ ] **Khả năng tiếp cận & WCAG 2.2 SC 2.5.7 ([spec.md](spec.md) Mục 6):** Kiểm tra mọi trạng thái hiển thị đủ bộ **Màu + Ký hiệu + Nhãn chữ** (`✓`, `●`, `?`, `!`); xác nhận thao tác trên **Zone Editor** không bắt buộc kéo chuột liên tục (đáp ứng thao tác click/nhập từng điểm cho SC 2.5.7).
- [ ] **Kịch bản môi trường thực & rút cáp RTSP:** Chạy video thực tế ban đêm có đèn/mặt đường ướt và rút cáp/ngắt RTSP vật lý để đánh giá thông báo lỗi cho Operator.
- [ ] **Chốt nghiệm thu học thuật:** Xác nhận 4 *Open Questions* trong [spec.md](spec.md) Mục 8 với GVHD trước khi nâng trạng thái `DOC-INDEX`, `DOC-SPEC`, `DOC-ARCH`, `DOC-PLAN`, `DOC-RUNBOOK`, `DOC-TEST-PLAN` từ `draft` → `approved`.

---

## 6. Risks, Contingencies & Mock-Drift Mitigation

| Rủi ro | Dấu hiệu kích hoạt (*Trigger*) | Kế hoạch dự phòng |
| --- | --- | --- |
| **Bỏ sót xe tối màu ở góc khuất đèn ban đêm & độ lệch miền dữ liệu (*domain gap*)** | Xe tối màu đậu sát vùng tối/mái hiên tụt `conf < 0.25` (đã ghi nhận tại `Cổng A` `A-05`/`A-11` trên `suceava_seq14`/`seq02`) hoặc triển khai sang bãi xe góc lắp mới khác bộ OpenPK/`CNRPark+EXT`. | Không hạ cứng `conf_threshold` đại trà (tránh kéo theo báo giả biển hiệu/đèn chói ngoài bãi); ưu tiên cải thiện chiếu sáng góc khuất, vẽ đa giác tránh vùng đèn chói/kiến trúc, và chỉ fine-tune bổ sung bằng dữ liệu bãi mục tiêu khi mở rộng thực địa. |
| **Mô hình ONNX pretrained trượt `NFR-01` trên `night_wet`** | `F1(night_wet) < 78%` khi chạy `ST-11` | Kích hoạt fine-tune tách rời trong `training/` theo `ADR-0002`, xuất lại `models/yolo.onnx` và chạy lại `ST-11`/`ST-12`. |
| **Thiếu CUDA/cuDNN trên máy chấm** | Log `cv_worker/` ghi fallback `CPUExecutionProvider` | Chuyển chế độ CPU-only fallback (`1–2 FPS/cam`), ghi rõ `execution_provider = CPU` trong báo cáo `ST-10`. |
| ***Mock drift* giữa Vitest Frontend và Backend thật** | UI lỗi parse/sai trạng thái dù `npm run test` xanh | Bắt buộc đối chiếu trực tiếp Network tab (status code + JSON payload) với hợp đồng trong `ST-02`–`ST-04` và `EC-04`; cập nhật mock khớp payload thật. |

---

## 7. Acceptance Report Template (`NFR-01`–`NFR-08`)

> Kết quả đo thực tế trên bản dựng `INTER_AREA` + `yolo11s@960` đã fine-tune VisDrone + COCO replay ([ADR-0006](adr/0006-yolo11s-960-inter-area.md), [ADR-0007](adr/0007-yolo11s-960-finetune-topdown.md)). Tuyệt đối **không** làm tròn thành `PASS` đối với các mục chưa đạt đủ điều kiện hoặc còn chờ kiểm tra thủ công bởi con người ở Mục 5.

**Biên bản cấu hình máy thử cố định:**
- **CPU:** `12th Gen Intel(R) Core(TM) i5-12450H` (`8` nhân / `12` luồng)
- **RAM:** `15.63 GB`
- **Hệ điều hành:** `Microsoft Windows 11 IoT Enterprise LTSC` (`10.0.26100 Build 26100`)
- **Execution Provider thực đo:** `CPUExecutionProvider` (CPU-only; GPU `NVIDIA GeForce RTX 3050 Ti Laptop GPU` có trên máy nhưng chưa đo CUDA)
- **Mô hình & Tiền xử lý:** `models/yolo.onnx` = `yolo11s@960` fine-tune theo [ADR-0007](adr/0007-yolo11s-960-finetune-topdown.md) (`sha256: dec1916bf237`, `36.49 MB`, FP32 static `[1,3,960,960] -> [1,84,18900]`, `cv2.INTER_AREA` khi thu nhỏ, `strip_height_ratio = 0.35`, `conf_threshold = 0.25`, `bottom_band_ratio = 0.25`)
- **Quy mô kiểm thử tự động hiện hành:** `245` pytest, `115` Vitest (`8` tệp) (`run_all.py --strict-tools --with-frontend`: `PASS=10, SKIP=0, FAIL=0`), Playwright Chromium E2E (`1 passed`, `0` lỗi CSP/console/page và `0` vi phạm WCAG 2.2 AA `critical`/`serious` qua `@axe-core/playwright`), `npm audit --omit=dev` (`0 vulnerabilities`).

| ID | Chỉ số mục tiêu (`spec.md` Mục 7) | Kết quả đo thực tế | Trạng thái | Ghi chú / Bằng chứng |
| --- | --- | --- | :---: | --- |
| `NFR-01` | `day_shadow`: `F1 ≥ 88%` (MT `≥ 92%`), `Precision(EMPTY) ≥ 90%` (MT `≥ 94%`); `night_wet`: `F1 ≥ 78%` (MT `≥ 85%`) | `ST-11` (`strip=0.35, conf=0.25, bbr=0.25`, `76` ảnh CNR-EXT): `day_shadow F1=97.25%, P(EMPTY)=93.80%`; `day_rainy F1=98.70%, P(EMPTY)=96.89%`; `night_wet F1=85.90%` (`22` ảnh); `night_wet_lit F1=91.49%, P(EMPTY)=78.09%` (`14` ảnh). Cổng B top-down (`targu_mures_seq02.mp4`): **`11/11` ô `OCCUPIED` ổn định cả 5 mốc `t=5..300s`** (`mean_conf = 0.814–0.822`). Kiểm chứng mở rộng tập video `Suceava` đêm/đường ướt khớp góc `Cổng A` (`0.0 px`): `suceava_seq12.mp4` (`120s` liên tục, vũng nước phản xạ đèn ngay giữa `NP-01`/`A-01`) & `suceava_seq02.mp4` (`300s` liên tục, đường rất ướt) đạt **`0%` báo giả từ phản xạ đường ướt** trong toàn bộ `14` vùng `Cổng A`, các ô đủ sáng (`A-12`, `A-19`) giữ ổn định `100%` kể cả xe tối màu (`conf 0.87–0.89`). Giới hạn ghi nhận: bỏ sót xe tối màu tại `2` ô khuất đèn sát tường tối (`A-05`: `0%` trên `seq14`, `16.4%` trên `seq02`; `A-11`: `24.0%` trên `seq14`), lý giải thực tế cho `P(EMPTY) = 78.09%` trên `night_wet_lit`. | `PASS (min; đạt/sát mục tiêu)` | `data/reports/champion-vs-challenger/comparison_report.md` (`6/6` gate `PASS`, `verdict=PROMOTE`); `ADR-0007`; `data/reports/suceava-new-screen/summary.md`; `data/reports/video-screen/summary.md`. |
| `NFR-02` | Vi phạm vùng cấm: `Precision ≥ 75%`, `Recall ≥ 80%` (MT `≥ 85%`), sai số thời lượng `≤ ±10s` (MT `≤ ±5s`) | `suceava_seq01 #2/#4` (`strip=0.10` & `0.35`): `P=1.0000, R=1.0000, F1=1.0000` (`MAE=72.0s` do GT gốc cắt sớm tại `165s` dù xe thật vẫn đỗ ở `#4`). `baia_mare_seq01` (nhãn máy): `P=0.8889, R=0.7273, F1=0.8000`, `MAE=0.88s` (`@strip=0.10`) / `12.87s` (`@strip=0.35`, `zone_0` khớp `6/6` trong `≤ 1s`, `3` FN tại `zone_18`). `targu_mures_seq02` (`0..300s`): `0` FP. Đã xác nhận chạy thật trên Desktop App: `Cổng A NP-03` mở vi phạm đúng `T=60s`, `Cổng B NP-01` sạch sau khi co gọn đa giác về lòng đường. | `PARTIAL_PASS` | `data/reports/nfr02-promoted/nfr02_promoted_summary.md`, `comparison_report.md`, `no-parking-diag/summary.md`. Giữ `PARTIAL_PASS` do `baia_mare_seq01` nhãn máy có `Recall = 72.73%` tại `zone_18` và `suceava_seq01 zone_4` GT gốc cắt sớm tại `165s`. |
| `NFR-03` | Độ trễ cập nhật `Live Monitor` / `FR-05` sau debounce: P95 `≤ 5s` | `ST-10` 30 phút mới (`lowram`, 2 luồng `1080p` thật): `sse_p95_sec = 1.230 s ≤ 5.0 s` (`3,296` `domain_events`); bản `ST-10` gốc (`yolo11s960`): `1.182 s` (`3,478` sự kiện). Stress Sweep `2/3/4/6` camera: `sse_p95_sec = 1.102–1.223 s ≤ 5.0 s`. | `PASS (backend/SSE)` | `st10-soak-30m-lowram/soak_report.json`, `st10-soak-30m-yolo11s960/soak_report.json`. Đã xác minh trực quan `ST-03` live browser UI trên Desktop App (`15/15` ô Cổng A + Cổng B ổn định). |
| `NFR-04` | CPU-only `1–2 FPS/cam`, GPU `≥ 5 FPS/cam`; API cục bộ P95 `≤ 300 ms` (2 cam) | `ST-10` 30 phút hậu tối ưu (`lowram`, CPU-only, 2 luồng `1080p` + MJPEG `5,122` frames, `APP_WORKER_MAX_FPS=1.5` + `APP_WORKER_ORT_SPINNING=0`): **`avg_fps_per_camera = 1.425 FPS`** (đúng dải `1–2 FPS/cam`), **`api_p95_ms = 22.967 ms ≤ 300 ms`** (so với bản `ST-10` gốc `2.409 FPS`, `15.675 ms`; tải CPU tiến trình giảm `63.8% → 30.0%` (-53%), `letterbox_bgr` giảm `35.3%`, entry bundle SPA giảm `82.1%`). Stress Sweep (`120s/mức`): `2` cam `1.446 FPS`, `3` cam `1.441 FPS` (**PASS**), điểm gãy tại **`4` cam** (`0.955 FPS/cam < 1.0`, `6` cam `0.636 FPS/cam`; tổng throughput bão hòa `~3.82 FPS`). GPU `CUDA ≥ 5 FPS`: `PENDING (chưa đo GPU)`. | `PASS (CPU-only)` | `st10-soak-30m-lowram/soak_report.json`, `stress-cam{2,3,4,6}/soak_report.json`, `st10-soak-30m-yolo11s960/soak_report.json` trên `i5-12450H` (`CPUExecutionProvider`). |
| `NFR-05` | Chạy liên tục `≥ 30` phút: RAM tăng ròng `< 10%` (cả worker & backend), `0` crash, tự khôi phục RTSP `≤ 15s` | **`ST-10` 30 phút mới hậu tối ưu RAM** (`1800s`, warmup `120s`, `359` samples, 2 video `1080p` thật + `--with-mjpeg` `5,122` frames, `enable_cpu_mem_arena=False` + `CAP_PROP_N_THREADS=2`): **`0` crash**; `worker_rss_mb`: **`227.227 → 213.152 MB`** (`max 234.727 MB`, tăng ròng **`-6.194%` < `10%`**, giảm **`-69.1%` / `-475.6 MB`** so với `688.797 MB` ở bản `ST-10` gốc `697.73 → 688.797 MB`, `max 714.551 MB`, `-1.28%`); `backend_rss_mb`: **`58.832 → 59.062 MB`** (`max 60.156 MB`, **`+0.391%`**); **`max_wal_size_mb = 0.000 MB`**. `ST-06` failover `0.828s ≤ 10s`; `ST-07` reverify phục hồi RTSP `8.641s / 4.078s ≤ 15s`. | `PASS` | `st10-soak-30m-lowram/soak_report.json`, `st10-soak-30m-yolo11s960/soak_report.json`, `stage-a-report.md` (`ST-06`), `reverify-results.json` (`ST-07`). |
| `NFR-06` | Bind mặc định `127.0.0.1`; 100% thao tác ghi bảo vệ bằng phiên cục bộ; allowlist `Host` & mask `source_uri` | `ST-08` (reverify) & `ST-09` + test bảo mật tự động: `Host` lạ `403`, thiếu cookie/sai `Origin` `401`/`403`, replay `/__launch` hoặc quá TTL `120s` → `401`, sai `X-Worker-Token` `401`, LAN `FR-05` `X-API-Key` `200`/`401`/`403`, từ chối body vượt ngưỡng `413` (cả `Content-Length` và chunked), lọc bỏ token quản trị khỏi env `cv_worker`, che bí mật log `cv_worker`, đủ 7 security headers (OWASP ASVS 5.0.0), `0` lỗi CSP trên Chromium thật, `0` lộ mật khẩu RTSP trên API/log và `0 vulnerabilities` từ `npm audit --omit=dev`. | `PASS` | `stage-a-report.md` (`ST-09`), `reverify-results.json` (`ST-07`, `ST-08`), `apps/backend/tests/security/test_api_security.py`, `apps/frontend/tests/e2e/full-stack.spec.ts`. |
| `NFR-07` | 100% `Snapshot` che mờ trước khi ghi; `0` video gốc lưu tích lũy; xóa TTL `7–30` ngày + FIFO 500 MB | `ST-05`: trả `410` đúng mã `SNAPSHOT_EXPIRED_TTL` & `SNAPSHOT_EVICTED_QUOTA` và xóa sạch tệp đĩa. `privacy.py` kiểm chứng ảnh `suceava_seq01` (ngày, `267 KB`) & `suceava_seq02` (đêm, `yolo11s@960`, `255.2 KB`, `12` xe được che mờ, `≤ 512 KB`, `anonymized = true`). Kiểm chứng bổ sung trên `4` clip đêm/xe hạng nặng (`suceava_seq04/12/14/02`): `Snapshot` `anonymized = true`, dung lượng `209.5–252.5 KB ≤ 512 KB`, biển số xe tải/buýt trên `seq04`/`seq14`/`seq02` nằm gọn trong dải `_PLATE_TOP_RATIO = 0.55`; ghi nhận ca biên kỹ thuật trên `seq12` (`t=90s`, xe ben dài đi chéo khiến phần cabin đầu xe nằm trên vạch `0.55`, không đọc được chữ ở góc CCTV cao nhưng cần lưu ý nếu lắp camera thấp). | `PASS (automated + preview; chờ duyệt Mục 5)` | `stage-a-report.md` (`ST-05`), `data/reports/nfr07-preview/`, `data/reports/suceava-new-screen/summary.md`. Chờ người dùng tích Mục 5 sau khi soi 100% ảnh `Snapshot` thực. |
| `NFR-08` | 100% ngưỡng (`T`, debounce, TTL, vùng) cấu hình qua UI/API; có log đổi trạng thái & lỗi luồng | `ST-02`/`ST-07`: xác nhận cấu hình động vùng/ngưỡng, xóa mềm giữ nguyên lịch sử `violations` (`zone_label_snapshot`), có log `CONNECTIVITY_CHANGE`/`WORKER_RESTART` và xoay vòng `RotatingFileHandler`. Bổ sung xác nhận tham số **`worker_max_fps`** (`null` Tự động / `0` Không giới hạn / `0.5–30.0 FPS/cam`) trên giao diện **Cấu hình hệ thống** kèm preset chọn nhanh, migration SQLite lũy đẳng và **hot-reload trực tiếp trong `cv_worker/`** không cần khởi động lại (đã xác minh E2E tới `/__internal/worker/config`). | `PASS` | `stage-a-report.md` (`ST-02`, `ST-06`), `reverify-results.json` (`ST-07`), `apps/frontend/tests/e2e/full-stack.spec.ts`. |

### 7.1. Stress Sweep đa camera (`2 / 3 / 4 / 6` camera — `120s`/mức, warmup `20s`, hậu tối ưu CPU/RAM)

> Đo bằng `scripts/benchmark/soak_test.py --duration-sec 120 --warmup-sec 20 --cameras N --model models/yolo.onnx --with-mjpeg` trên 2 clip thật `suceava_seq01.mp4` + `targu_mures_seq02.mp4` (xoay vòng theo số camera), lưu tại `data/reports/stress-cam{2,3,4,6}/`.

| Số camera | `avg_fps_per_camera` | Worker RSS `baseline → final` (`max`, `% growth`) | `backend_final_rss_mb` | `api_p95_ms` | `sse_p95_sec` | `crash_count` | `thresholds.passed` |
| :---: | :---: | --- | :---: | :---: | :---: | :---: | :---: |
| **2** | `1.446` | `213.250 → 228.969 MB` (`max 228.969`, `+7.371%`) | `58.273 MB` | `16.140` | `1.102` | `0` | `PASS` |
| **3** | `1.441` | `268.000 → 272.883 MB` (`max 277.797`, `+1.822%`) | `59.133 MB` | `19.869` | `1.156` | `0` | `PASS` |
| **4** | `0.955` | `287.121 → 291.191 MB` (`max 294.914`, `+1.418%`) | `59.906 MB` | `27.327` | `1.223` | `0` | `FAIL` (`avg_fps_ok=false`) |
| **6** | `0.636` | `360.305 → 382.727 MB` (`max 382.727`, `+6.223%`) | `61.469 MB` | `14.522` | `1.216` | `0` | `FAIL` (`avg_fps_ok=false`) |

- **Điểm gãy năng lực CPU-only (`i5-12450H`):** từ **4 camera** trở lên, `avg_fps_per_camera` tụt xuống dưới ngưỡng `1.0 FPS/cam` (`0.955 FPS/cam` ở 4 camera, `0.636 FPS/cam` ở 6 camera) do tổng thông lượng suy luận `yolo11s@960` CPU bão hòa quanh `~3.82 FPS`. Ở mức `2–3` camera hệ thống đạt 100% tiêu chí `NFR`; ngay cả ở `6` camera, tăng trưởng RAM, độ trễ API/SSE, MJPEG và độ ổn định (`0` crash) vẫn giữ nguyên trong ngưỡng.

### 7.2. Kiểm chứng mở rộng tập video thực tế (Đêm, Đường ướt, Xe hạng nặng & Mật độ cao)

> Nguồn bằng chứng thực đo (`models/yolo.onnx`, `CPUExecutionProvider`): `data/reports/suceava-new-screen/summary.md` và `data/reports/video-screen/summary.md`.

**Bảng A — Kiểm chứng đêm, mặt đường ướt & xe tải/buýt (khớp góc `Cổng A` `(+0.0, +0.0) px`, `dt = 5.0s`, `14` vùng active):**

| Clip (`1920x1080`, `25 fps`) | Thời lượng & Tính liên tục | Bối cảnh (`mean_gray` min/avg/max) | `truck` / `bus` (`max_conf`, frames) | Hành vi `14` vùng `Cổng A` & ca biên | Khuyến nghị sử dụng |
| --- | --- | --- | --- | --- | --- |
| `suceava_seq02.mp4` | `300.0s` (`61` mẫu), liên tục | Đêm thật, đường rất ướt (`84.7 / 86.7 / 89.1`) | `truck`: max `1` (`0.69`, `5f`); `bus`: max `3` (`0.91`, `61f`) | `A-19` `100.0%`; `A-05` `16.4%` (bỏ sót xe tối màu); `NP-01`/`NP-03` `0.0%`; `NP-02` `9.8%` (xe con thật). `NFR-07`: `252.5 KB` (`t=225s`). Biển hiệu chói ngoài bãi chạm `truck 0.30`. | Clip chính **`night_wet`** (`T=60s` + phản xạ đèn pha) |
| `suceava_seq12.mp4` | `120.0s` (`25` mẫu), liên tục | Đêm thật, vũng nước giữa `NP-01`/`A-01` (`87.4 / 89.4 / 90.6`) | `truck`: max `1` (`0.86`, `9f`); `bus`: max `2` (`0.84`, `24f`) | `A-12`/`A-19` `100.0%`; `NP-01`–`NP-03` `0.0%` (`0%` FP đường ướt). `NFR-07`: `225.5 KB` (`t=90s`), xe ben dài đi chéo lộ phần cabin trên vạch `0.55`. | Clip chính **`night_wet` bổ sung** & **`truck` đêm** |
| `suceava_seq14.mp4` | `120.0s` (`25` mẫu), cắt ghép cuối | Đêm đèn đường, khô/ẩm nhẹ (`92.1 / 95.0 / 96.1`) | `truck`: max `1` (`0.57`, `1f`); `bus`: max `3` (`0.90`, `7f`) | `A-01`/`A-08`/`A-19` `100.0%`; `A-04` `96.0%`; `A-05` `0.0%` & `A-11` `24.0%` (bỏ sót xe tối màu); `NP-01`–`NP-03` `0.0%`. `t=30s` xe đầu kéo dài bị cắt box. `NFR-07`: `209.5 KB` (`t=25s`). | Clip **`bus` đêm** & **regression** xe tối màu / xe dài |
| `suceava_seq04.mp4` | `120.0s` (`25` mẫu), cắt ghép ngày ↔ đêm | Hỗn hợp ngày/đêm (`94.0 / 105.7 / 113.9`) | `truck`: max `2` (`0.90`, `3f`); `bus`: max `1` (`0.32`, `2f`) | `A-01`/`A-04`/`A-08` `100.0%`; `A-05`/`A-06` `64.0%` (tụt ở đoạn đêm); `NP-01`–`NP-03` `0.0%`. `NFR-07`: `232.7 KB` (`t=80s`, xe ben ngày che mờ gọn). | **Regression** chuyển cảnh sáng/tối & `truck` ngày *(không dùng test `T=60s`)* |

*(Lưu ý ngưỡng sáng: cả `4` clip đêm có đèn đường/cửa hàng nên `mean_gray = 84.7–96.1`, tương ứng lát cắt `night_wet_lit`, cao hơn mốc `mean_gray < 20.0` của cảnh đêm không đèn trong `ST-11`.)*

**Bảng B — Sàng lọc bổ sung video góc nhìn & mật độ mới (`data/reports/video-screen/summary.md`, `5` mốc `0%..95%`):**

| Clip đạt sàng lọc | Thông số (`FourCC: h264`) | Độ ổn định camera | `mean_gray` | Phát hiện xe / người (`mean_conf`) | Vai trò kiểm thử khuyến nghị |
| --- | --- | --- | :---: | :---: | --- |
| `bacau_seq01.mp4` | `1280x800`, `23.00 fps`, `1800.0s` (`41,406`f) | `static` (ORB max `1.00 px`) | `117.6` | `50.4` xe (`45–58`), `2.4` người (`0.628`, `199.2 ms`) | Soak 30 phút không cần lặp (`ST-10`), `PARKING_SLOT` / `NO_PARKING` ban ngày |
| `suceava_seq13.mp4` | `1920x1080`, `25.00 fps`, `120.0s` (`3,000`f) | `static` (ORB max `0.00 px`) | `110.9` | `24.2` xe (`20–27`), `3.4` người (`0.668`, `195.0 ms`) | Kiểm thử nhiễu người đi bộ (`BR-01`), `NFR-07` & `T=60s` sáng sớm |
| `parking_1920_1080_loop.mp4` | `1920x1080`, `29.98 fps`, `509.7s` (`15,282`f) | `slight_drift` (`(+7.2, -3.0) px`, ORB max `7.80 px`) | `116.7` | `287.6` xe (`286–290`), `1.0` người (`0.738`, `228.7 ms`) | Stress mật độ cực cao top-down (cần vẽ đa giác có khoảng đệm do drift nhẹ) |

- **Loại trừ khỏi bộ kiểm thử (`2` clip không đạt):** `parking_crop_loop.mp4` (`380x452`, `339.9s`, `moving` ORB max `16.70 px` ≈ `4.2%` bề rộng khung, lặp chu kỳ `170s`) và `Document from Sayan Kar.mp4` (`1918x1080`, `9.7s`, bản quay màn hình VLC demo ALPR cao tốc ngoài phạm vi `spec.md`, `phase max 545.77 px`).
- **Phát hiện biên cần theo dõi khi mở rộng thực địa:**
  1. Phản xạ đường ướt đạt **`0%` báo giả** bên trong `14` vùng `Cổng A`, nhưng bảng hiệu/đèn chói mạnh ngoài bãi (`suceava_seq02.mp4`, `t=225s`) có thể bị nhận nhầm ở mức thấp (`truck 0.30`) — cần tránh bao phủ vùng đèn chói khi vẽ đa giác.
  2. Xe tối màu đỗ ở góc khuất đèn sát tường tối (`A-05`/`A-11` trên `suceava_seq14`/`seq02`) dễ bị bỏ sót (`0%–24.0%`), trong khi ô đủ sáng vẫn ổn định `100%`.
  3. Xe đầu kéo siêu dài bị cắt box (`suceava_seq14.mp4`, `t=30s`) và ca biên `_PLATE_TOP_RATIO = 0.55` trên xe tải dài đi chéo (`suceava_seq12.mp4`, `t=90s` lộ phần cabin đầu trên vạch `0.55`, an toàn ở góc CCTV cao hiện tại nhưng cần rà lại nếu lắp camera thấp cận cảnh).
