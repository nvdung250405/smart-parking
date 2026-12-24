---
id: ADR-0002
status: accepted
owner: nvdung
date: 2026-12-24
inputs:
  - ../spec.md
---

# ADR-0002: Suy luận ONNX Runtime CPU-first & Tách rời `training/` khỏi Runtime

## 1. Context
Hệ thống vận hành hoàn toàn cục bộ với chi phí hạ tầng $0 trên laptop mục tiêu (16 GB RAM, GPU RTX 3050 Ti) và **bắt buộc chạy mượt trên máy chỉ có CPU** đạt tối thiểu 1–2 FPS/camera, đồng thời tận dụng GPU đạt ≥ 5 FPS/camera khi có (`NFR-04`). Ngoài ra:
- Ứng dụng phải chạy ổn định liên tục ≥ 30 phút không tràn RAM (`NFR-05`).
- Cần dễ dàng thay thế hoặc nâng cấp phiên bản mô hình AI sau khi tinh chỉnh trên `PKLot`/`CNRPark+EXT` + video thực tế mà không sửa logic nghiệp vụ (`NFR-01`, `NFR-08`).
- Trên máy Windows phát triển, Python 3.14 chưa đầy đủ wheel dựng sẵn cho OpenCV/ONNX/CUDA nên cần khóa phiên bản môi trường phù hợp.

## 2. Decision
- Áp dụng **Strategy Interface** cho lớp `detector` trong `cv_worker/` và chạy suy luận qua **ONNX Runtime** với chuỗi Execution Provider ưu tiên tự động: `CUDAExecutionProvider` → `OpenVINOExecutionProvider` → `CPUExecutionProvider`.
- **Tách hoàn toàn thư mục `training/` khỏi runtime:** Quá trình huấn luyện, tinh chỉnh và đánh giá dùng môi trường riêng rồi xuất mô hình `.onnx` (`FP16` cho GPU RTX 3050 Ti, `FP32`/`INT8` cho CPU) vào `models/`. Runtime chỉ nạp tệp `.onnx` và **không** cài đặt `torch` hay `ultralytics`.
- Khóa môi trường phát triển và runtime ở **Python 3.11 hoặc 3.12** trong `.venv` riêng; giới hạn `batch_size = 1` và kích thước đầu vào 416–640 px để giữ ổn định bộ nhớ RAM/VRAM.
- Công khai Execution Provider thực tế đang chạy và FPS suy luận lên màn hình `Camera & System Health` (`FR-06`, `NFR-08`).

## 3. Alternatives Considered

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Đóng gói trực tiếp PyTorch + Ultralytics vào runtime** | Kích thước môi trường nặng (nhiều GB), tiêu tốn RAM cao hơn đáng kể trên máy 16 GB, thời gian khởi động chậm và kéo theo nhiều phụ thuộc không cần thiết cho suy luận. |
| **Chỉ hỗ trợ TensorRT / CUDA thuần** | Không thỏa mãn ràng buộc bắt buộc chạy được trên máy chỉ có CPU (`NFR-04`); phức tạp hóa quá trình cài đặt cục bộ trên Windows. |
| **Gọi API suy luận đám mây (Cloud Inference)** | Vi phạm ràng buộc chi phí $0, vận hành cục bộ và rủi ro quyền riêng tư khi đẩy khung hình bãi xe ra ngoài (`BR-06`, `NFR-07`). |

## 4. Consequences

### Positive
- Giảm mạnh dung lượng gói chạy và mức tiêu thụ RAM, giúp đạt độ ổn định ≥ 30 phút không rò rỉ bộ nhớ (`NFR-05`).
- Tự động chạy được trên mọi máy Windows CPU-only (1–2 FPS) và tăng tốc ngay khi phát hiện RTX 3050 Ti (≥ 5 FPS) mà không sửa mã nguồn (`NFR-04`).
- Tạo điều kiện nâng cấp mô hình mới chỉ bằng thay tệp `.onnx` hoặc chuyển sang worker Rust (`ort`) về sau.

### Negative / Trade-offs & Giảm thiểu
- **Phải tự triển khai tiền xử lý (letterbox/resize) và hậu xử lý (NMS) ngoài Ultralytics:** Dễ lệch nhẹ điểm tin cậy nếu viết khác pipeline huấn luyện. *Giảm thiểu:* chuẩn hóa hàm tiền/hậu xử lý gọn nhẹ và đối chiếu đầu ra ONNX với mô hình gốc bằng test kiểm chứng trước khi chốt tệp `.onnx`.
- **Tương thích CUDA/cuDNN trên Windows phụ thuộc phiên bản:** *Giảm thiểu:* luôn có cơ chế fallback an toàn về `OpenVINO`/`CPU` và hiển thị rõ provider đang dùng trên màn hình `Camera & System Health` (`FR-06`).
- **Tăng bước xuất mô hình khi thử nghiệm:** Mỗi lần fine-tune phải xuất lại tệp `.onnx`. *Giảm thiểu:* chuẩn hóa 1 script xuất và kiểm định tự động trong `training/`.
