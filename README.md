# Smart Parking (Chủ đề 12)

Ứng dụng AI nhận diện chỗ đỗ trống và xe đỗ sai quy định từ camera theo mô hình **Hybrid Local Desktop App**: vận hành cục bộ trên 1 máy (chi phí hạ tầng `$0`), tận dụng GPU laptop (RTX 3050 Ti) và bắt buộc chạy được ở chế độ **CPU-only**.

## Tài liệu nguồn sự thật (`docs/`)

| Tài liệu | Vai trò |
| --- | --- |
| [docs/README.md](docs/README.md) | Điểm vào, bản đồ tài liệu và quy ước quản trị thay đổi |
| [docs/spec.md](docs/spec.md) | Đặc tả PRD + SRS + Business Rules (`BR-01`–`BR-07`, `FR-01`–`FR-06`, `NFR-01`–`NFR-08`) |
| [docs/architecture.md](docs/architecture.md) | Kiến trúc tổng thể, `Desktop Shell Seam`, `AI Sandwich`, `STRIDE` và fitness functions |
| [docs/adr/](docs/adr/) | 5 quyết định kiến trúc đã chốt (`ADR-0001`–`ADR-0005`) |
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
│   ├── desktop/         # Lớp vỏ desktop (Desktop Shell Seam)
│   ├── backend/         # FastAPI Modular Monolith (Single-Writer SQLite WAL)
│   ├── cv_worker/       # Tiến trình suy luận AI cô lập (AI Sandwich)
│   └── frontend/        # Giao diện React + Vite + TypeScript SPA
└── tests/               # Bộ kiểm thử đơn vị, hợp đồng và fitness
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

## Cổng kiểm định bắt buộc

Chạy toàn bộ kiểm chứng tài liệu, hợp đồng, ranh giới AST, `ruff` và `pytest`:

```powershell
# Windows
.\.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools

# Linux / macOS
python scripts/verify/run_all.py --strict-tools
```
