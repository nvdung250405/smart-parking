---
id: ADR-0001
status: accepted
owner: nvdung
date: 2026-12-24
inputs:
  - ../spec.md
---

# ADR-0001: Chọn YOLO Object Detection kết hợp Điểm tiếp xúc mặt đất & Dải đáy

## 1. Context
Hệ thống cần xác định trạng thái `EMPTY`/`OCCUPIED` cho các ô đỗ có vạch kẻ và phát hiện ô tô đỗ trong vùng cấm từ 1–2 camera cố định dưới điều kiện ban ngày, bóng râm, ban đêm có đèn và đường ướt (`NFR-01`, `NFR-02`). Đặc tả yêu cầu:
- Chỉ tính đối tượng **ô tô**, loại trừ người đi bộ, vật thể nhỏ và bóng râm (`BR-01`).
- Phát hiện chính xác trường hợp một xe đỗ lấn vạch sang 2 ô liền kề dựa trên dải đáy tiếp xúc mặt đất chiếm ≥ 25% bề rộng đáy (`BR-02`).
- Hỗ trợ vẽ lại đa giác vùng linh hoạt theo từng góc camera mà không phải huấn luyện lại toàn bộ mô hình (`FR-02`, `BR-07`).

## 2. Decision
Sử dụng mô hình **YOLO Object Detection** làm bộ phát hiện đầu vào, tách rõ luồng đối tượng theo trách nhiệm trong AI Sandwich:
- **Lọc lớp phương tiện cho nghiệp vụ (`BR-01`):** `detector` chỉ đưa các lớp ô tô (`car`, `truck`, `bus` tùy cấu hình bãi ô tô) vào `spatial.py` và `state_engine.py`. Khung bao lớp `person` (nếu phát hiện) chỉ được chuyển riêng sang `privacy.py` để phục vụ che mờ khuôn mặt khi tạo `Snapshot` (`ADR-0004`), **tuyệt đối không** tham gia tính toán trạng thái ô đỗ hay vi phạm.
- **Quy tắc hình học dải đáy thống nhất (`BR-01`, `BR-02`, `BR-07`):** Lấy dải cạnh đáy tiếp xúc mặt đất (bottom band/edge) của khung bao ô tô theo tọa độ chuẩn hóa `[0..1]` và tính tỷ lệ bề rộng giao với từng đa giác `PARKING_SLOT`. Bất kỳ ô `PARKING_SLOT` nào bị chiếm dụng **≥ ngưỡng cấu hình (mặc định 25% bề rộng đáy)** đều được đánh dấu `OCCUPIED` — một quy tắc duy nhất tự động bao phủ cả ô đơn (kể cả xe đỗ hơi lệch) lẫn trường hợp xe đỗ lấn 2 ô liền kề, đồng thời giảm sai số phối cảnh khi camera đặt cao/chéo. Với vùng `NO_PARKING`, áp dụng cùng dải đáy để xác định ô tô dừng trong vùng cấm.
- **Tách biệt hình học thuần:** `spatial.py` không import `cv2` hay `onnxruntime`, nhận danh sách bbox ô tô + đa giác chuẩn hóa và trả kết quả chiếm dụng xác định để kiểm thử đơn vị độc lập.

## 3. Alternatives Considered

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Trừ nền (Background Subtraction / MOG2)** | Rất nhạy với bóng râm di chuyển, ánh đèn pha ban đêm, mưa/mặt đường ướt và không phân biệt được ô tô với người đi bộ (`BR-01`). |
| **Phân loại patch từng ô kiểu PKLot truyền thống (CNN classifier per slot)** | Khó phát hiện xe đỗ trong vùng cấm hình dạng tự do (`NO_PARKING`), dễ lỗi khi xe đỗ lấn 2 ô (`BR-02`), và phụ thuộc mạnh vào dữ liệu cắt đúng góc từng bãi mới. |
| **YOLO + chỉ dùng IoU toàn bộ bounding box** | Với góc camera nghiêng, phần nóc/thân xe ở hàng trước thường chồng lấn lên đa giác ô ở hàng sau, gây báo bận giả (`False Occupied`) và giảm `Precision(EMPTY)` (`NFR-01`). |

## 4. Consequences

### Positive
- Kháng nhiễu tốt với bóng râm, ánh đèn, người đi bộ nhờ phân loại đối tượng trực tiếp.
- Giải quyết đồng thời cả ô đỗ (`PARKING_SLOT`) lẫn vùng cấm hình dạng bất kỳ (`NO_PARKING`) chỉ bằng 1 lượt suy luận trên mỗi khung hình.
- Lớp `spatial.py` tách rời hoàn toàn khỏi mô hình AI, dễ tinh chỉnh ngưỡng lấn ô và viết unit test xác định.
- Đáp ứng trực tiếp mục tiêu ưu tiên `Precision(EMPTY)` (`NFR-01`) vì hạn chế báo trống nhầm khi xe đỗ lệch vạch.

### Negative / Trade-offs & Giảm thiểu
- **Khung bao trục ngang (axis-aligned bbox) có sai số góc nghiêng:** Khi xe quay chéo mạnh so với trục ảnh, cạnh đáy bbox có thể hơi rộng hơn bánh xe thực tế. *Giảm thiểu:* dùng dải đáy thu hẹp theo tỷ lệ và cho phép hiệu chỉnh ngưỡng phần trăm chiếm dụng (mặc định 25%) cùng tọa độ đa giác trong `Zone Editor`.
- **Chi phí suy luận cao hơn trừ nền:** *Giảm thiểu:* kết hợp `ADR-0002` (ONNX Runtime CPU-first, độ phân giải 416–640 px, giới hạn 1–2 FPS trên CPU).
- **Phụ thuộc chất lượng vẽ đa giác ban đầu:** Nếu Admin vẽ đa giác lệch vạch kẻ quá nhiều, điểm đáy có thể rơi sang ô kế cận. *Giảm thiểu:* hiển thị lớp phủ trực quan khi hiệu chỉnh trên `Zone Editor` (`FR-02`).
