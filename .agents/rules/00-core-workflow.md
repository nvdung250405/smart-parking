---
trigger: always_on
description: Thứ tự ưu tiên, khóa phạm vi/hợp đồng, quy trình làm việc và cổng kiểm định cho Smart Parking (Chủ đề 12).
---

# Quy trình cốt lõi & Quản trị thay đổi

## 1. Thứ tự ưu tiên
- Luôn đi một chiều: **Luật (`.agents/`) → Tài liệu (`docs/`) → Code & Tests**.
- Khi nghiệp vụ hoặc hợp đồng đổi, cập nhật `docs/` trước (có xác nhận của người dùng) rồi mới sửa code.
- Không sửa ngược luật hay tài liệu để hợp thức hóa code sai.
- ADR đã `accepted` trong `docs/adr/` không sửa đè; đổi quyết định thì tạo ADR mới ghi `Supersedes`.

## 2. Khóa quyền ghi hợp đồng & Phạm vi
- **KHÔNG** tự ý sửa `docs/*` hoặc `.agents/rules/*` khi đang triển khai tính năng hay sửa lỗi; nếu thấy thiếu sót hoặc mâu thuẫn, dừng lại và báo người dùng xác nhận.
- **Cấm** thêm tính năng ngoài `docs/spec.md` (đăng nhập đa người dùng, PostgreSQL, Docker, Kafka, microservices, ALPR, xe máy, thanh toán/barie).

## 3. Quy trình làm việc
1. Đọc điểm vào [docs/README.md](../../docs/README.md) và phần liên quan trong `docs/spec.md`, `docs/architecture.md`, `docs/adr/`, `docs/contracts/`.
2. Chốt kế hoạch ngắn nếu thay đổi chạm nhiều module hoặc hợp đồng.
3. Code song hành với test theo đúng ranh giới kiến trúc.
4. Chạy `py scripts/verify/run_all.py` (Windows) hoặc `python scripts/verify/run_all.py` (Linux/macOS); chỉ báo xong khi **exit code `0`**.

## 4. Giới hạn tự sửa & Commit
- Tự sửa tối đa **2–3 vòng** khi cổng kiểm định báo lỗi; nếu vẫn kẹt thì dừng, nêu rõ nguyên nhân gốc và phương án để người dùng quyết định.
- Dùng **Conventional Commits** (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`).
- Cấm commit file `.db`, ảnh/video thật, mật khẩu hay file tạm.
