---
id: DOC-INDEX
status: draft
owner: nvdung
updated: 2026-12-29
inputs:
  - spec.md
  - architecture.md
  - adr/
  - contracts/
---

# Smart Parking (Chủ đề 12) — Điều hướng & Quy ước Tài liệu

> **Đề tài:** Ứng dụng AI nhận diện chỗ đỗ trống và xe đỗ sai quy định từ camera (mô hình **Hybrid Local Desktop App**).

---

## 1. Mục đích & Nguyên tắc Single Source of Truth

Thư mục `docs/` là **điểm vào duy nhất** để tra cứu yêu cầu, kiến trúc và hợp đồng kỹ thuật trước khi viết hoặc chỉnh sửa mã nguồn. Tài liệu tại đây tuân thủ nguyên tắc **Single Source of Truth** — mỗi thông tin chỉ định nghĩa tại đúng một nơi để tránh mâu thuẫn:

- **Yêu cầu & Luật nghiệp vụ:** chỉ nằm trong [spec.md](spec.md).
- **Cấu trúc hệ thống & Ranh giới phụ thuộc:** chỉ nằm trong [architecture.md](architecture.md).
- **Lý do & Đánh đổi kiến trúc:** chỉ nằm trong [adr/](adr/).
- **Lược đồ dữ liệu, Thông điệp nội bộ & API:** chỉ nằm trong [contracts/](contracts/).

Trang này chỉ đóng vai trò điều hướng và quy ước quản trị thay đổi, không lặp lại chi tiết nội dung bên trong từng tài liệu.

---

## 2. Bản đồ tài liệu (Document Map)

| Tệp | ID | Trạng thái | Vai trò (Single Source of Truth) | Đầu vào (`inputs`) |
| --- | --- | :---: | --- | --- |
| [spec.md](spec.md) | `DOC-SPEC` | `draft` | Đặc tả PRD + SRS + Business Rules (`BR-01`–`BR-07`, `FR-01`–`FR-06`, `NFR-01`–`NFR-08`) và 4 Open Questions | `[]` |
| [architecture.md](architecture.md) | `DOC-ARCH` | `draft` | Kiến trúc tổng thể, luồng runtime, `Desktop Shell Seam`, kiểm soát STRIDE và 5 Architecture Fitness Functions | `spec.md` |
| [construction-plan.md](construction-plan.md) | `DOC-PLAN` | `draft` | Kế hoạch thi công 6 lát cắt dọc (`Vertical Slices`), độ phủ 31/31 OpenAPI operations, Fitness Functions và kiểm chứng thủ công | `spec.md`, `architecture.md`, `adr/`, `contracts/` |
| [scale-plan.md](scale-plan.md) | `DOC-SCALE-PLAN` | `draft` | Kế hoạch mở rộng theo module (4 phase refactor nội bộ + lộ trình hậu MVP), ma trận sở hữu ghi bảng SQLite & fitness functions | `spec.md`, `architecture.md`, `construction-plan.md`, `test-plan.md` |
| [runbook.md](runbook.md) | `DOC-RUNBOOK` | `draft` | Hướng dẫn cài đặt, khởi chạy, khắc phục sự cố, sao lưu SQLite WAL và dọn dữ liệu cục bộ | `spec.md`, `architecture.md`, `construction-plan.md` |
| [test-plan.md](test-plan.md) | `DOC-TEST-PLAN` | `draft` | Kế hoạch kiểm thử thống nhất (4 nhóm tự động + Stage `ST-01`–`ST-12`), kiểm chứng thủ công và khung báo cáo nghiệm thu `NFR-01`–`NFR-08` | `spec.md`, `architecture.md`, `construction-plan.md` |
| [adr/0001-yolo-ground-contact-detection.md](adr/0001-yolo-ground-contact-detection.md) | `ADR-0001` | `accepted` | Quyết định YOLO Object Detection kết hợp dải đáy tiếp xúc mặt đất (`BR-01`, `BR-02`) | `../spec.md` |
| [adr/0002-onnx-cpu-first-inference.md](adr/0002-onnx-cpu-first-inference.md) | `ADR-0002` | `accepted` | Quyết định suy luận ONNX Runtime CPU-first (`CUDA → OpenVINO → CPU`) và tách rời `training/` | `../spec.md` |
| [adr/0003-zone-state-machine-debounce-grace.md](adr/0003-zone-state-machine-debounce-grace.md) | `ADR-0003` | `accepted` | Quyết định máy trạng thái xác định theo vùng (debounce 5s/3s, grace period 5s, tách khỏi Tracker ID) | `../spec.md` |
| [adr/0004-privacy-by-design-snapshot-ttl.md](adr/0004-privacy-by-design-snapshot-ttl.md) | `ADR-0004` | `accepted` | Quyết định Privacy-by-Design cho `Snapshot` (che mờ trong RAM trước khi ghi, TTL 7–30 ngày, FIFO 500 MB) | `../spec.md` |
| [adr/0005-hybrid-local-desktop-sqlite-wal.md](adr/0005-hybrid-local-desktop-sqlite-wal.md) | `ADR-0005` | `accepted` | Quyết định Hybrid Local Desktop App, `Desktop Shell Seam`, SQLite WAL Single-Writer và 1 `cv_worker/` | `../spec.md` |
| [adr/0006-yolo11s-960-inter-area.md](adr/0006-yolo11s-960-inter-area.md) | `ADR-0006` | `accepted` | Nâng cấp `yolo11s@960`, thu nhỏ `cv2.INTER_AREA` & tự suy diễn `input_size` từ ONNX (*partially supersedes* giới hạn `416–640 px` của `ADR-0002`) | `../spec.md`, `0002-onnx-cpu-first-inference.md` |
| [adr/0007-yolo11s-960-finetune-topdown.md](adr/0007-yolo11s-960-finetune-topdown.md) | `ADR-0007` | `accepted` | Fine-tune `yolo11s@960` cho góc nhìn top-down (VisDrone + COCO replay), Model Card & `strip = 0.35` (*extends* `ADR-0006`) | `../spec.md`, `0001-yolo-ground-contact-detection.md`, `0006-yolo11s-960-inter-area.md` |
| [contracts/schema.sql](contracts/schema.sql) | `—` | `draft` | Lược đồ SQLite 3.39+ `STRICT`: **8 bảng**, **2 VIEW**, **11 index** (3 partial unique + 8 physical), seed mặc định | `spec.md`, `architecture.md`, `adr/` |
| [contracts/cv-pipeline.schema.json](contracts/cv-pipeline.schema.json) | `—` | `draft` | JSON Schema Draft 2020-12: **28 `$defs`**, **3 thông điệp đỉnh** cho kênh JSON `/__internal/worker/*` | `schema.sql`, `architecture.md` |
| [contracts/openapi.yaml](contracts/openapi.yaml) | `—` | `draft` | OpenAPI `3.1.0`: **23 paths**, **31 operations**, **50 schemas**, **4 `securitySchemes`** (tái sử dụng `$ref` từ JSON Schema) | `cv-pipeline.schema.json`, `schema.sql` |

---

## 3. Thứ tự đọc bắt buộc (Reading Order)

Mọi lập trình viên và coding agent phải đọc theo đúng trình tự sau trước khi thiết kế hoặc viết mã cho bất kỳ mảng nào (`desktop/`, `backend/`, `cv_worker/`, `frontend/`):

1. **[spec.md](spec.md):** nắm rõ bài toán, phạm vi MVP, luật nghiệp vụ (`BR`), chức năng (`FR`) và chỉ số phi chức năng (`NFR`).
2. **[architecture.md](architecture.md):** nắm các khối chức năng, luật phụ thuộc một chiều, hợp đồng `Desktop Shell Seam`, kiểm soát STRIDE và 5 Architecture Fitness Functions.
3. **[adr/0001](adr/0001-yolo-ground-contact-detection.md)–[0007](adr/0007-yolo11s-960-finetune-topdown.md):** đọc các ADR liên quan tới module sắp triển khai để giữ đúng lý do kỹ thuật và các đánh đổi đã chấp nhận.
4. **Hợp đồng máy kiểm chứng được:** đọc tuần tự [contracts/schema.sql](contracts/schema.sql) → [contracts/cv-pipeline.schema.json](contracts/cv-pipeline.schema.json) → [contracts/openapi.yaml](contracts/openapi.yaml).
5. **Mã nguồn & kiểm thử:** đọc [construction-plan.md](construction-plan.md) để bám đúng thứ tự lát cắt dọc (`Vertical Slices`) và *Definition of Done*, sau đó chỉ bắt đầu cài đặt code khi nắm đủ bước 1–4, tuân thủ 100% tên trường, enum, mã lỗi và ràng buộc bảo mật.

---

## 4. Quy ước định danh & Trạng thái tài liệu

### 4.1. Tiền tố định danh
| Tiền tố | Ý nghĩa | Nơi định nghĩa |
| --- | --- | --- |
| `DOC-*` | Mã tài liệu tổng thể (`DOC-INDEX`, `DOC-SPEC`, `DOC-ARCH`) | YAML frontmatter trong `docs/*.md` |
| `BR-xx` | Business Rule — luật nghiệp vụ bất biến | [spec.md](spec.md) Mục 4 |
| `FR-xx` | Functional Requirement — yêu cầu chức năng | [spec.md](spec.md) Mục 5 |
| `NFR-xx` | Non-Functional Requirement — tiêu chí đo lường được | [spec.md](spec.md) Mục 7 |
| `ADR-000x` | Architecture Decision Record — quyết định kiến trúc | YAML frontmatter trong `docs/adr/*.md` |

### 4.2. Vòng đời trạng thái
- **Tài liệu sống (`README.md`, `spec.md`, `architecture.md`):** `draft` → `approved` (chuyển sang `approved` sau khi chốt 4 điểm `Open Questions` trong `spec.md` với GVHD).
- **ADR (`docs/adr/`):** bất biến sau khi đạt `accepted`. Khi cần đổi quyết định đã chốt, **tạo tệp `ADR-000x` mới** và gắn ghi chú `Supersedes ADR-000y` thay vì ghi đè lịch sử.

### 4.3. Quy ước thuật ngữ chuẩn
Luôn dùng thống nhất các thuật ngữ kiến trúc chuẩn trong tài liệu, comment và commit:
- **Hybrid Local Desktop App**, **Browser App-Mode Shell**, **Embedded WebView Shell**, **Native Sidecar Shell**, **Desktop Shell Seam**
- **AI Sandwich**, **Single-Writer SQLite WAL**

---

## 5. Luật thay đổi một chiều (Change Governance — Contract-First)

Mọi thay đổi nghiệp vụ hoặc giao tiếp phải đi đúng chiều duy nhất:

```text
spec.md  →  architecture.md & adr/  →  contracts/  →  code & tests
```

**3 luật cấm bắt buộc đối với lập trình viên và coding agent:**
1. **Cấm sửa ngược từ code:** không tự ý thêm/đổi cột DB, trường JSON, enum, mã lỗi hay endpoint trong mã nguồn trước khi cập nhật và kiểm chứng [contracts/](contracts/).
2. **Cấm mở rộng phạm vi ngầm:** không tự thêm tính năng ngoài [spec.md](spec.md) (như đăng nhập đa người dùng, PostgreSQL, Docker, ALPR, thanh toán hay microservices).
3. **Cấm phá vỡ ranh giới cứng:** `cv_worker/spatial.py` và `cv_worker/state_engine.py` tuyệt đối không import `cv2`, `onnxruntime` hay `fastapi`; `cv_worker/` tuyệt đối không mở hoặc đọc/ghi trực tiếp tệp SQLite.

---

## 6. Checklist kiểm chứng nhanh khi sửa `contracts/`

Mỗi lần chỉnh sửa bất kỳ tệp nào trong [contracts/](contracts/), bắt buộc chạy lại 3 bước xác minh in-memory (không để lại tệp tạm trong repo):

1. **[contracts/schema.sql](contracts/schema.sql):** chạy 2 lần liên tiếp trên SQLite `:memory:` (kiểm tra idempotency); xác nhận `CHECK` constraints, partial unique indexes, bảo toàn `violations` khi soft-delete/hard-delete và các `VIEW` tính đúng `unknown_slots` theo `BR-05`.
2. **[contracts/cv-pipeline.schema.json](contracts/cv-pipeline.schema.json):** chạy `Draft202012Validator.check_schema`, phân giải 100% `$ref` và kiểm thử payload hợp lệ/bất hợp lệ (gồm `UtcTimestamp` tròn giây hậu tố `'Z'`, `anonymized: true`, `additionalProperties: false` và điều kiện `NO_PARKING` vs `PARKING_SLOT`).
3. **[contracts/openapi.yaml](contracts/openapi.yaml):** parse YAML OpenAPI `3.1.0`, phân giải 100% `$ref` nội bộ và tương đối sang `./cv-pipeline.schema.json`, xác nhận mọi thao tác ghi gắn `SessionCookieAuth`, `/__internal/worker/*` gắn `WorkerTokenAuth`, `/__internal/shutdown` gắn `ShutdownTokenAuth`, và `CameraResponse` không lộ `source_uri` thô.
