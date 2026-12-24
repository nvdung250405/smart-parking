# AGENTS.md — Smart Parking (Chủ đề 12)

Điểm vào gốc repository cho lập trình viên và AI coding agent.

## Thứ tự ưu tiên bắt buộc

```text
Luật (.agents/rules/)  →  Tài liệu (docs/)  →  Code & Tests (apps/, tests/)
```

Khi mã nguồn mâu thuẫn với luật hoặc tài liệu, luôn sửa mã nguồn — không sửa ngược hợp đồng hay làm yếu luật.

## Bộ luật áp dụng (`.agents/rules/`)
- [00-core-workflow.md](.agents/rules/00-core-workflow.md) — thứ tự ưu tiên, khóa phạm vi/hợp đồng, quy trình làm việc và commit.
- [01-architecture-boundaries.md](.agents/rules/01-architecture-boundaries.md) — ranh giới `AI Sandwich`, `Single-Writer SQLite WAL`, `Desktop Shell Seam`, cô lập `frontend/` và `training/`.
- [02-domain-and-security.md](.agents/rules/02-domain-and-security.md) — bất biến nghiệp vụ, bảo mật cục bộ (`STRIDE`) và quyền riêng tư.
- [03-stack-and-testing.md](.agents/rules/03-stack-and-testing.md) — chuẩn runtime Python 3.11/3.12, code hygiene, cleanup và chiến lược kiểm thử.

## Tài liệu nguồn sự thật (`docs/`)
- Điểm vào & thứ tự đọc: [docs/README.md](docs/README.md)
- Hợp đồng máy kiểm chứng được:
  - [docs/contracts/schema.sql](docs/contracts/schema.sql)
  - [docs/contracts/cv-pipeline.schema.json](docs/contracts/cv-pipeline.schema.json)
  - [docs/contracts/openapi.yaml](docs/contracts/openapi.yaml)

## Cổng kiểm định bắt buộc
Chỉ báo hoàn tất khi lệnh sau kết thúc với **exit code `0`**:
- **Windows:** `.venv\Scripts\python.exe scripts/verify/run_all.py --strict-tools`
- **Linux/macOS:** `python scripts/verify/run_all.py --strict-tools`
