# Smart Parking Frontend SPA

Giao diện web **React 19 + Vite + TypeScript strict** (không `any`) cho **Smart Parking (Chủ đề 12)**, phục vụ tĩnh tại `apps/frontend/dist/` bởi `apps/backend/`.

## 4 màn hình
- `/` — `Live Monitor`: KPI thời gian thực (`UNKNOWN` tách biệt khỏi `EMPTY`), luồng MJPEG, lớp phủ đa giác SVG và cảnh báo vi phạm (`aria-live="polite"`).
- `/zones` — `Zone Editor`: vẽ/chỉnh đa giác chuẩn hóa `[0.0, 1.0]` hỗ trợ cả kéo thả lẫn chỉnh tọa độ số (`WCAG 2.2 SC 2.5.7`).
- `/violations` — `Violations`: lọc, phân trang cursor, xem ảnh bằng chứng đã che mờ và xử lý `410 Gone` (TTL / FIFO).
- `/health` — `Camera & System Health`: giám sát worker (`CUDA`/`OPENVINO`/`CPU-only`), CRUD camera, cấu hình toàn cục và nhật ký lỗi luồng.

## Cấu trúc mã nguồn & kiểm thử
- `src/` — 100% mã nguồn sản phẩm (`tsconfig.app.json`, chỉ nhận type `vite/client`, bị ESLint cấm import từ `tests/`).
- `tests/{unit,integration,e2e}/` — Tách biệt hoàn toàn khỏi `src/` (`tsconfig.test.json`), gồm Vitest (`unit/`, `integration/`) và Playwright Full-Stack E2E (`e2e/`).

## Lệnh phát triển & kiểm định
```bash
npm ci
npm run typecheck
npm run lint
npm run test
npm run build
npm run test:e2e
```

## Bảo mật & Khả năng tiếp cận
- Không dùng inline `<script>`, `eval`, `dangerouslySetInnerHTML` hay CDN ngoài — tương thích CSP `script-src 'self'`.
- Mọi trạng thái luôn kết hợp **Màu + Ký hiệu + Nhãn chữ** (`WCAG 2.2 SC 1.4.1`).
- Tự đóng `EventSource`, hủy `fetch` (`AbortController`), giải phóng MJPEG (`img.src = ""`) và `clearInterval` khi unmount.
