# Smart Parking (Chủ đề 12)

Ứng dụng AI nhận diện chỗ đỗ trống và xe đỗ sai quy định từ camera theo mô hình **Hybrid Local Desktop App**: vận hành cục bộ trên 1 máy (chi phí hạ tầng `$0`), tận dụng GPU laptop (RTX 3050 Ti) và bắt buộc chạy được ở chế độ **CPU-only**.

## Tài liệu nguồn sự thật (`docs/`)

| Tài liệu | Vai trò |
| --- | --- |
| [docs/README.md](docs/README.md) | Điểm vào, bản đồ tài liệu và quy ước quản trị thay đổi |
| [docs/spec.md](docs/spec.md) | Đặc tả PRD + SRS + Business Rules (`BR-01`–`BR-07`, `FR-01`–`FR-06`, `NFR-01`–`NFR-08`) |
| [docs/architecture.md](docs/architecture.md) | Kiến trúc tổng thể, `Desktop Shell Seam`, `AI Sandwich`, `STRIDE` và fitness functions |
| [docs/adr/](docs/adr/) | 6 quyết định kiến trúc đã chốt (`ADR-0001`–`ADR-0006`) |
| [docs/contracts/](docs/contracts/) | 3 hợp đồng gốc: [schema.sql](docs/contracts/schema.sql), [cv-pipeline.schema.json](docs/contracts/cv-pipeline.schema.json), [openapi.yaml](docs/contracts/openapi.yaml) |

Quy ước dành cho lập trình viên và AI coding agent xem tại [AGENTS.md](AGENTS.md) và `.agents/rules/`.

## Cấu trúc repository

```text
smart-parking/
├── .agents/rules/       # Bộ luật quản trị (00..03)
├── .github/             # CI workflow, Dependabot, CODEOWNERS, PR/Issue templates
├── docs/                # Đặc tả, kiến trúc, ADR và 3 tệp hợp đồng chuẩn
├── scripts/verify/      # Bộ kiểm định tự động (docs, contracts, AST import rules)
├── apps/
│   ├── desktop/         # Lớp vỏ desktop (Desktop Shell Seam) + tests/
│   ├── backend/         # FastAPI Modular Monolith (Single-Writer SQLite WAL) + tests/
│   ├── cv_worker/       # Tiến trình suy luận AI cô lập (AI Sandwich) + tests/
│   └── frontend/        # Giao diện React + Vite + TypeScript SPA (src/ tách biệt tests/)
├── training/            # Huấn luyện/đánh giá AI offline + tests/
└── tests/               # Kiểm thử liên-module & hệ thống (smoke/, integration/, soak/)
```

## Thiết lập môi trường cục bộ (Python 3.11 / 3.12)

Yêu cầu Python **3.11 hoặc 3.12** (không dùng Python 3.14 cho runtime CV/ONNX).

### Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### Linux / macOS

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

*(Khi bắt đầu cài phần thị giác máy tính, cài thêm extra `.[cv]`.)*

## Khởi chạy nhanh (Windows)

```powershell
# 1. (Tùy chọn) Tạo cấu hình cục bộ từ mẫu (không commit .env)
Copy-Item .env.example .env

# 2. Khởi chạy 1 lệnh (tự kiểm tra .venv, build Frontend nếu thiếu, nạp .env)
.\start.ps1

# Tùy chọn nâng cao: dùng file cấu hình riêng hoặc ép build lại Frontend
.\start.ps1 -EnvFile .env.lan -BuildFrontend
```

- Sau khi cài editable (`pip install -e ".[dev,cv]"`), có thể gọi trực tiếp entrypoint `.\.venv\Scripts\smart-parking.exe` (hoặc `smart-parking` khi đã kích hoạt `.venv`).
- **Thứ tự ưu tiên cấu hình:** biến môi trường shell `>` tệp `.env` `>` giá trị mặc định.
- **Bảo mật phiên:** không đặt `APP_LAUNCH_TOKEN`, `APP_SHUTDOWN_TOKEN`, `APP_WORKER_TOKEN` vào `.env` (launcher/backend luôn sinh mới mỗi phiên và bỏ qua nếu có). Chi tiết xem tại [docs/runbook.md](docs/runbook.md).

## Cổng kiểm định bắt buộc

Chạy toàn bộ kiểm chứng tài liệu, hợp đồng, ranh giới AST, `ruff`, `mypy`, `pytest` (`0 skipped`) và tùy chọn kèm bộ kiểm tra Frontend (`--with-frontend`):

```powershell
# Windows (Python + docs/contracts/AST + ruff/mypy/pytest)
.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools

# Windows (bao gồm luôn Frontend typecheck, lint, Vitest, build)
.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools --with-frontend

# Linux / macOS
python scripts/verify/run_all.py --strict-tools --with-frontend
```
