# Frontend SPA Placeholder

Thư mục này dành cho giao diện web **React + Vite + TypeScript** (strict mode) của **Smart Parking (Chủ đề 12)**, được dựng ở lát cắt Frontend tiếp theo.

- **4 màn hình chính:** `Live Monitor`, `Zone Editor`, `Violations`, `Camera & System Health` (xem `docs/spec.md` mục 6).
- **Hợp đồng giao tiếp:** chỉ gọi `backend/` cùng origin qua REST/SSE/MJPEG đúng `docs/contracts/openapi.yaml`.
- **Đầu ra đóng gói:** biên dịch tĩnh vào `apps/frontend/dist/` để `backend/` phục vụ trực tiếp trên `127.0.0.1:<port>`.
- **Khả năng tiếp cận:** mọi trạng thái luôn kết hợp **Màu + Ký hiệu + Nhãn chữ**.
