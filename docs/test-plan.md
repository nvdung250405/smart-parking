---
id: DOC-TEST-PLAN
status: draft
owner: nvdung
updated: 2026-12-25
inputs:
  - spec.md
  - architecture.md
  - construction-plan.md
---

# Kế hoạch Kiểm thử Thống nhất & Nghiệm thu — Smart Parking (Chủ đề 12)

> Tài liệu thống nhất toàn bộ **kiểm thử tự động (Automated Test Pyramid)** và **kiểm thử Stage / Nghiệm thu** đối chiếu trực tiếp `BR-01`–`BR-07`, `FR-01`–`FR-06` và `NFR-01`–`NFR-08` trong [spec.md](spec.md). Mọi chỉ số Stage chưa đo thực tế phải giữ nguyên trạng thái `PENDING_STAGE_TEST`.

---

## 1. Tầng kiểm thử tự động (Automated Test Pyramid)

Toàn bộ bộ kiểm thử `pytest` trong `tests/` được tổ chức thành **4 nhóm độc lập** (dùng chung hằng đường dẫn từ `tests/_helpers.py`), kết hợp cùng kiểm thử component Frontend (`Vitest`). Cổng kiểm định bắt buộc là `.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools` (`0` test skipped).

| Nhóm | Vị trí | Phạm vi chính | Số test | Lệnh chạy nhanh |
| --- | --- | --- | :---: | --- |
| **Unit** | `tests/unit/` | Scaffold gói, hình học chuẩn hóa (`spatial.py`), máy trạng thái vùng (`state_engine.py`), tiền/hậu xử lý ONNX & che mờ RAM (`detector.py`, `privacy.py`), hàm đánh giá `NFR-01`/`NFR-02`, sinh video giả lập & cú pháp YAML harness | `41` | `.\.venv\Scripts\python.exe -m pytest -q tests/unit` |
| **Contract** | `tests/contract/` | SQLite WAL `schema.sql` (`BR-05`, soft/hard delete), OpenAPI `3.1.0` & JSON Schema cho CRUD Camera/Zone, Monitoring/Settings, Worker Bridge, SSE/MJPEG, Violations/Privacy (`410 Gone`) và phục vụ SPA tĩnh | `31` | `.\.venv\Scripts\python.exe -m pytest -q tests/contract` |
| **Security** | `tests/security/` | Middleware bảo mật cục bộ (`Host` allowlist chống DNS Rebinding cả `GET`, cookie `sp_session` + `Origin`, 4 security headers, token 1 lần, mask log) và chế độ LAN chỉ đọc `FR-05` + `X-API-Key` | `11` | `.\.venv\Scripts\python.exe -m pytest -q tests/security` |
| **Integration** | `tests/integration/` | Vòng đời `apps/desktop/launcher.py`, Heartbeat Watchdog & Worker-Kill fault safety (`CAMERA_OFFLINE`), ingestion `drop-oldest`/EOF loop + HTTP reporter, pipeline `cv_worker → backend → SQLite`, và smoke test `soak_test.py` | `22` | `.\.venv\Scripts\python.exe -m pytest -q tests/integration` |
| **Frontend (UI)** | `apps/frontend/src/**/__tests__/` | `Vitest` + Testing Library cho 4 màn hình SPA, chuyển đổi tọa độ chuẩn hóa ↔ pixel, tách biệt `UNKNOWN`/`EMPTY`, `410 Gone`, cleanup `EventSource`/MJPEG/polling và validate số nguyên | `23` | `cd apps/frontend; npm run typecheck; npm run lint; npm run test; npm run build` |

---

## 2. Phạm vi & Ranh giới Stage Testing

Sau khi các tầng kiểm thử tự động ở Mục 1 và cổng `scripts/verify/run_all.py --strict-tools` đạt exit code `0`, hệ thống thực hiện **4 tầng kiểm thử Stage** nối tiếp nhau:

```text
Tầng 1: Clean-Room System Smoke       (ST-01 .. ST-05)
   → Tầng 2: Failover & Security      (ST-06 .. ST-09)
   → Tầng 3: Capacity & 30-Min Soak   (ST-10)
   → Tầng 4: Exploratory, Abuse-Case & AI Evaluation (ST-11 .. ST-12 + Mục 4–5)
```

- **Ngoài phạm vi Stage Test:** Kiểm thử tải đa người dùng/multi-tenant, đăng nhập tài khoản, PostgreSQL, Docker/Kafka, ALPR, xe máy hay thanh toán ([spec.md](spec.md) Mục 2.2).
- **Quy ước bằng chứng:** Lưu log/JSON kết quả vào thư mục cục bộ ngoài Git (không commit `.db`, ảnh/video thật hoặc tệp kết quả tạm).

---

## 3. Ma trận kịch bản kiểm thử Stage (`ST-01`–`ST-12`)

| Mã | Tầng | Tham chiếu | Thao tác / Lệnh thực hiện | Tiêu chí đạt (`Pass Criteria`) |
| --- | :---: | --- | --- | --- |
| `ST-01` | 1 | `NFR-05`, `NFR-06`, `ADR-0005` | Chạy `scripts/staging/prepare_clean_room.ps1` rồi khởi chạy `apps.desktop.launcher` trên DB rỗng. | `GET /api/health/ready` trả `200 OK` (`worker_status = NO_CAMERAS`), cửa sổ `Browser App-Mode Shell` mở sạch không lỗi console; đóng cửa sổ thì `backend/` tắt mềm và checkpoint WAL sạch. |
| `ST-02` | 1 | `FR-01`, `FR-02`, `BR-07` | Thêm camera `VIDEO_FILE`, tạo/sửa/xóa vùng `PARKING_SLOT` và `NO_PARKING` trên **Zone Editor**; thử lưu đa giác `< 3` đỉnh, tự cắt và trùng nhãn. | Đa giác chuẩn hóa `[0..1]` được lưu và nạp lại đúng vị trí; các đầu vào lỗi bị từ chối rõ ràng (`INVALID_POLYGON`, `DUPLICATE_NAME`); xóa vùng không làm mất lịch sử `Violation`. |
| `ST-03` | 1 | `FR-03`, `BR-01`–`BR-03`, `NFR-03` | Phát video có xe vào/ra trên **Live Monitor**; theo dõi SSE và MJPEG; chuyển tab rồi quay lại. | Trạng thái `EMPTY`/`OCCUPIED` đổi đúng sau debounce `5s`/`3s`; SSE cập nhật P95 `≤ 5s`; `EventSource`/MJPEG được ngắt sạch khi rời màn hình. |
| `ST-04` | 1 | `FR-04`, `BR-04`, `BR-06`, `NFR-07` | Để xe dừng trong vùng `NO_PARKING` vượt ngưỡng `T`; mở **Violations**, soi `Snapshot`, bấm `ACKNOWLEDGED` rồi `RESOLVED`. | Chỉ tạo **1** `Violation` `OPEN` cho đợt dừng liên tục; ảnh đã che mờ (`anonymized = true`) trước khi ghi đĩa; chuyển trạng thái xử lý đúng và không đổi `ended_at` đã chốt. |
| `ST-05` | 1 | `BR-06`, `FR-04`, `NFR-07` | Giả lập ảnh hết hạn TTL và vượt hạn mức `data/snapshots/` 500 MB (FIFO) rồi gọi `GET /api/v1/snapshots/{id}/image`. | Trả đúng HTTP `410 Gone` (`SNAPSHOT_EXPIRED_TTL` / `SNAPSHOT_EVICTED_QUOTA`); UI hiển thị thông báo hết hạn lưu trữ (không vỡ trang) và giữ nguyên siêu dữ liệu `Violation`. |
| `ST-06` | 2 | `BR-05`, `NFR-05`, `ADR-0005` | Khi 2 camera đang chạy và có 1 `Violation` chưa chốt `ended_at`, buộc dừng tiến trình `cv_worker/`. | Trong `≤ 10s`, Heartbeat Watchdog chuyển camera sang `OFFLINE`, toàn bộ ô sang `UNKNOWN`, chốt `ended_at = last_frame_at` (`CAMERA_OFFLINE`, giữ nguyên `Violation.status`) và tự restart có giới hạn. |
| `ST-07` | 2 | `FR-01`, `BR-05`, `NFR-05` | Khởi chạy RTSP giả lập qua `scripts/staging/rtsp-harness`; cắt luồng `> 10s`, sau đó bật lại; thử cấu hình sai mật khẩu RTSP. | Cắt luồng → `OFFLINE`/`UNKNOWN`; bật lại → tự khôi phục trong `≤ 15s`; mật khẩu bị mask trên `CameraResponse`/log và không làm gián đoạn camera còn lại. |
| `ST-08` | 2 | `FR-05`, `BR-05`, `NFR-06` | Bật `lan_readonly_enabled = true` kèm `APP_EXTERNAL_API_KEY`; gọi 3 API chỉ đọc `FR-05` từ LAN có/không `X-API-Key` và gọi endpoint UI/ghi từ LAN. | Có `X-API-Key` đúng → `200 OK` (ô camera `OFFLINE` hiển thị `UNKNOWN`, không gộp vào `EMPTY`); thiếu/sai khóa → `401`; đường dẫn UI hoặc ghi từ LAN → `403`. |
| `ST-09` | 2 | `NFR-06`, STRIDE | Gửi request `GET` có header `Host` lạ (DNS Rebinding), gọi `POST`/`PATCH` thiếu cookie `sp_session` hoặc sai `Origin`, gọi `/__launch` lại lần 2 và `/__internal/worker/*` sai `X-Worker-Token`. | `Host` lạ → `403`; thiếu cookie/sai `Origin` → `401`/`403`; launch token dùng lại → `401`; sai `X-Worker-Token` → `401`; đủ 4 security headers trên phản hồi. |
| `ST-10` | 3 | `NFR-04`, `NFR-05`, `NFR-03` | Chạy `scripts/benchmark/soak_test.py` liên tục `≥ 30` phút với 2 luồng video giả lập trên cấu hình CPU-only (và GPU nếu khả dụng). | `0` crash, RAM tăng ròng `< 10%` sau giai đoạn ổn định, API P95 `≤ 300 ms`, SSE P95 `≤ 5s`, tốc độ xử lý `1–2 FPS/camera` (CPU-only) hoặc `≥ 5 FPS/camera` (GPU). |
| `ST-11` | 4 | `NFR-01`, `BR-01`, `BR-02` | Chạy `training/eval_nfr.py` trên hai lát cắt `day_shadow` và `night_wet` (`PKLot`/`CNRPark+EXT` + video thực tế). | `day_shadow`: `F1 ≥ 88%` (mục tiêu `≥ 92%`), `Precision(EMPTY) ≥ 90%` (mục tiêu `≥ 94%`); `night_wet`: `F1 ≥ 78%` (mục tiêu `≥ 85%`). |
| `ST-12` | 4 | `NFR-02`, `BR-04` | Chạy `training/eval_nfr.py` trên tập kịch bản đỗ sai vùng cấm (có che khuất ngắn `≤ 5s` và rời vùng). | `Precision ≥ 75%`, `Recall ≥ 80%` (mục tiêu `≥ 85%`); sai số thời lượng dừng `≤ ±10s` (mục tiêu `≤ ±5s`) so với đo tay. |

---

## 4. Checklist Exploratory & Abuse-Case cho 4 màn hình UI

| Màn hình | Kiểm thử khám phá (`Exploratory`) | Kịch bản lạm dụng / ca biên (`Abuse-Case`) |
| --- | --- | --- |
| **Live Monitor** | Chuyển qua lại giữa các camera, bật/tắt stream, kiểm tra trạng thái `Empty` khi chưa có vùng và `UNKNOWN` khi mất tín hiệu. | Mạng cục bộ gián đoạn thoáng qua / khởi động lại `backend/`: SSE phải tự khôi phục hoặc hiển thị `Error` rõ ràng, không cộng nhầm `UNKNOWN` vào `EMPTY`. |
| **Zone Editor** | Vẽ nhiều ô liền kề, sửa đỉnh và ngưỡng `T` khi camera `ONLINE`; kiểm tra độ khớp tọa độ khi thu phóng cửa sổ trình duyệt (`BR-07`). | Cố vẽ khi camera `OFFLINE`; nhập `T = 0`, `T = -5`, tên vùng chứa ký tự đặc biệt/XSS (`<script>`) → bị escape/chặn an toàn và gắn lỗi cạnh trường nhập. |
| **Violations** | Lọc kết hợp ngày/camera/trạng thái, duyệt phân trang `cursor`, mở ảnh `Snapshot` và thực hiện `OPEN → ACKNOWLEDGED → RESOLVED`. | Bấm đóng ngược từ `RESOLVED → OPEN` hoặc bấm kép nút xác nhận liên tục → backend trả `409 INVALID_STATUS_TRANSITION`, UI không treo; mở ảnh hết TTL thấy thông báo rõ ràng. |
| **Camera & System Health** | Sửa tham số toàn cục (debounce, grace period, TTL), bật/tắt camera, xem log xoay vòng và chỉ số FPS/provider. | Nhập `source_uri` dạng `file:///etc/passwd`, `http://...`, tệp `.txt` hoặc TTL ngoài `7–30` ngày → bị từ chối rõ ràng; kiểm tra không lộ mật khẩu RTSP trong DOM/DevTools Network. |

---

## 5. Checklist Human-Only Checks (Kiểm chứng bắt buộc bởi con người)

- [ ] **Soi trực quan quyền riêng tư (`NFR-07`, `ADR-0004`):** Mở trực tiếp 100% ảnh `Snapshot` sinh từ bộ video thử nghiệm để xác nhận không còn đọc được biển số hoặc nhận diện khuôn mặt người đi bộ.
- [ ] **Khả năng tiếp cận & WCAG 2.2 SC 2.5.7 ([spec.md](spec.md) Mục 6):** Kiểm tra mọi trạng thái hiển thị đủ bộ **Màu + Ký hiệu + Nhãn chữ** (`✓`, `●`, `?`, `!`); xác nhận thao tác trên **Zone Editor** không bắt buộc kéo chuột liên tục (đáp ứng thao tác click/nhập từng điểm cho SC 2.5.7).
- [ ] **Kịch bản môi trường thực & rút cáp RTSP:** Chạy video thực tế ban đêm có đèn/mặt đường ướt và rút cáp/ngắt RTSP vật lý để đánh giá thông báo lỗi cho Operator.
- [ ] **Chốt nghiệm thu học thuật:** Xác nhận 4 *Open Questions* trong [spec.md](spec.md) Mục 8 với GVHD trước khi nâng trạng thái `DOC-INDEX`, `DOC-SPEC`, `DOC-ARCH`, `DOC-PLAN`, `DOC-RUNBOOK`, `DOC-TEST-PLAN` từ `draft` → `approved`.

---

## 6. Acceptance Report Template (`NFR-01`–`NFR-08`)

> Điền kết quả sau khi thực thi xong các kịch bản `ST-01`–`ST-12` và checklist Mục 4–5. Tuyệt đối **không** điền số liệu ước lượng hoặc giả lập.

| ID | Chỉ số mục tiêu (`spec.md` Mục 7) | Kết quả đo thực tế | Trạng thái | Ghi chú / Bằng chứng |
| --- | --- | :---: | :---: | --- |
| `NFR-01` | `day_shadow`: `F1 ≥ 88%` (MT `≥ 92%`), `Precision(EMPTY) ≥ 90%` (MT `≥ 94%`); `night_wet`: `F1 ≥ 78%` (MT `≥ 85%`) | — | `PENDING_STAGE_TEST` | Đính kèm báo cáo JSON từ `ST-11` (`training/eval_nfr.py`) |
| `NFR-02` | Vi phạm vùng cấm: `Precision ≥ 75%`, `Recall ≥ 80%` (MT `≥ 85%`), sai số thời lượng `≤ ±10s` (MT `≤ ±5s`) | — | `PENDING_STAGE_TEST` | Đính kèm báo cáo JSON từ `ST-12` (`training/eval_nfr.py`) |
| `NFR-03` | Độ trễ cập nhật `Live Monitor` / `FR-05` sau debounce: P95 `≤ 5s` | — | `PENDING_STAGE_TEST` | Đính kèm kết quả SSE latency từ `ST-03`, `ST-10` |
| `NFR-04` | CPU-only `1–2 FPS/cam`, GPU `≥ 5 FPS/cam`; API cục bộ P95 `≤ 300 ms` (2 cam) | — | `PENDING_STAGE_TEST` | Đính kèm thông tin phần cứng & JSON từ `ST-10` |
| `NFR-05` | Chạy liên tục `≥ 30` phút: RAM tăng ròng `< 10%`, `0` crash, tự khôi phục RTSP `≤ 15s` | — | `PENDING_STAGE_TEST` | Đính kèm log từ `ST-06`, `ST-07`, `ST-10` |
| `NFR-06` | Bind mặc định `127.0.0.1`; 100% thao tác ghi bảo vệ bằng phiên cục bộ; allowlist `Host` & mask `source_uri` | — | `PENDING_STAGE_TEST` | Đính kèm kết quả từ `ST-08`, `ST-09` |
| `NFR-07` | 100% `Snapshot` che mờ trước khi ghi; `0` video gốc lưu tích lũy; xóa TTL `7–30` ngày + FIFO 500 MB | — | `PENDING_STAGE_TEST` | Đính kèm biên bản soi trực quan Mục 5 & `ST-04`, `ST-05` |
| `NFR-08` | 100% ngưỡng (`T`, debounce, TTL, vùng) cấu hình qua UI/API; có log đổi trạng thái & lỗi luồng | — | `PENDING_STAGE_TEST` | Đính kèm kết quả từ `ST-02`, `ST-07` & kiểm tra `data/logs/` |
