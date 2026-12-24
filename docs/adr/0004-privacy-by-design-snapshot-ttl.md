---
id: ADR-0004
status: accepted
owner: nvdung
date: 2026-12-24
inputs:
  - ../spec.md
---

# ADR-0004: Privacy-by-Design cho Snapshot (Không lưu video gốc, Che mờ trước khi ghi & TTL)

## 1. Context
Hệ thống xử lý luồng camera thực tế chứa thông tin cá nhân nhạy cảm (biển số xe, khuôn mặt người đi bộ/tài xế) trên máy cục bộ có dung lượng lưu trữ hữu hạn. Đặc tả quy định rõ:
- Không lưu trữ video gốc dài hạn (`BR-06`, `NFR-07`).
- Mọi ảnh bằng chứng vi phạm (`Snapshot`) phải che mờ vùng nhạy cảm trước khi lưu/hiển thị và tự động xóa khi hết hạn TTL (7–30 ngày) (`BR-06`, `NFR-07`).
- Màn hình `Violations` vẫn hiển thị siêu dữ liệu sự kiện rõ ràng ngay cả khi tệp ảnh đã hết hạn TTL (`FR-04`).

## 2. Decision
Áp dụng nguyên tắc **Privacy-by-Design** xuyên suốt đường ống dữ liệu giữa `cv_worker/` và `backend/`:
- **Không ghi video gốc:** Khung hình từ RTSP/video chỉ tồn tại trong bộ đệm RAM hữu hạn (`drop-oldest`, kích thước 1–2 khung) và bị giải phóng ngay sau khi suy luận; tuyệt đối không ghi tệp video lưu trữ (`NFR-07`).
- **Che mờ trước khi chạm đĩa (Pre-write Anonymization):** Khi `state_engine.py` phát sinh sự kiện `Violation`, mô-đun `cv_worker/privacy.py` làm mờ (Gaussian blur hoặc pixelate) vùng biển số (dải thấp phía trước/sau khung bao ô tô) và vùng đầu/khuôn mặt đối tượng người (nếu có trong khung hình) **ngay trên RAM** trước khi nén JPEG và gửi sang `backend/` lưu vào `data/snapshots/`.
- **Xóa tự động theo TTL & Hạn mức dung lượng đĩa 500 MB (FIFO):** `backend/` gán `anonymized = true` và `expires_at` (mặc định `captured_at + 14 ngày`, cấu hình 7–30 ngày trong `FR-06`) vào SQLite; tác vụ nền định kỳ xóa tệp ảnh quá hạn khỏi đĩa trong vòng 24 giờ sau mốc hết hạn. Song song với TTL, áp dụng **hạn mức dung lượng đĩa tối đa cho `data/snapshots/` (mặc định 500 MB)** để chống đầy đĩa (DoS) khi phát sinh nhiều vi phạm liên tục: khi vượt ngưỡng, tự động xóa FIFO các ảnh cũ nhất kèm ghi log cảnh báo, nhưng luôn **giữ nguyên** bản ghi `Violation` (kèm `zone_label_snapshot`) để phục vụ tra cứu lịch sử (`FR-04`).

## 3. Alternatives Considered

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Lưu video vòng lặp (rolling buffer 24h–7 ngày)** | Vi phạm trực tiếp `BR-06` và `NFR-07`; tốn lớn dung lượng ổ đĩa, tăng rủi ro lộ dữ liệu cá nhân và kéo tăng I/O trên laptop cá nhân. |
| **Lưu ảnh gốc xuống đĩa, chỉ che mờ khi render trên UI** | Ảnh gốc chưa che mờ vẫn tồn tại trên hệ thống tệp cục bộ, dễ bị truy cập trực tiếp ngoài ứng dụng và vi phạm yêu cầu che mờ trước khi ghi (`NFR-07`). |
| **Cài thêm mô hình ALPR/Face Detector hạng nặng riêng biệt** | Vượt quá phạm vi bài toán (không làm ALPR) và gây giảm FPS nghiêm trọng ở chế độ CPU-only (`NFR-04`). |

## 4. Consequences

### Positive
- Đảm bảo 0 tệp video gốc và 0 ảnh bằng chứng chưa che mờ từng được ghi xuống ổ cứng (`NFR-07`).
- Giới hạn chặt dung lượng thư mục `data/snapshots/` bằng cả TTL lẫn hạn mức 500 MB FIFO, chống rủi ro đầy đĩa khi vận hành dài ngày.
- Tách bạch vòng đời tệp ảnh và siêu dữ liệu `Violation`, đáp ứng đúng ca biên ảnh hết hạn của `FR-04`.

### Negative / Trade-offs & Giảm thiểu
- **Che mờ theo heuristic vùng biển số/đầu người có thể che hơi rộng hơn thực tế:** Đổi lại không làm ảnh hưởng đến việc xác nhận chiếc xe có đỗ trong vùng cấm hay không (vì vẫn giữ rõ dáng xe và lớp phủ đa giác vùng cấm). *Giảm thiểu:* tinh chỉnh tỷ lệ vùng che mờ trên bộ video mẫu và cho phép thay thế bằng bộ phát hiện biển số/mặt nhẹ ONNX qua cùng giao diện `privacy.py` nếu cần độ chính xác cao hơn sau MVP.
- **Không thể khôi phục ảnh gốc sau khi đã che mờ hoặc quá TTL:** Đây là đánh đổi có chủ đích vì tuân thủ quyền riêng tư.
- **Cần kiểm định trực quan trên tập mẫu:** Trước khi chốt phát hành, kiểm tra thủ công 100% ảnh `Snapshot` sinh ra từ bộ video kiểm thử để xác nhận không lọt biển số/khuôn mặt rõ nét (`NFR-07`).
