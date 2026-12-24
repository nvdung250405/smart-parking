---
id: ADR-0003
status: accepted
owner: nvdung
date: 2026-12-24
inputs:
  - ../spec.md
---

# ADR-0003: Máy trạng thái xác định theo vùng (Debounce & Grace Period) tách khỏi Tracker ID

## 1. Context
Ở tốc độ suy luận thấp trên CPU-only (1–2 FPS, `NFR-04`) và điều kiện ánh sáng ban đêm/bóng râm/đường ướt, bộ phát hiện đối tượng có thể bỏ sót 1–2 khung hình hoặc bị che khuất thoáng qua khi người/xe đi ngang. Đặc tả yêu cầu:
- Ô đỗ phải chống nhiễu: đứng yên ≥ 5s mới chuyển `OCCUPIED`, trống ≥ 3s mới chuyển `EMPTY` (`BR-03`).
- Vùng cấm đếm thời gian dừng vượt ngưỡng `T` (mặc định 60s) để tạo `Violation`, có `grace period` 5s không reset đồng hồ khi bị che khuất thoáng qua, và tự chốt `ended_at` theo thời điểm cuối thấy xe (không cộng 5s grace period vào `duration_sec`) (`BR-04`, `NFR-02`).
- Độ trễ cập nhật UI sau debounce ≤ 5s (`NFR-03`).

## 2. Decision
Đặt toàn bộ logic chống nhiễu và đếm thời gian vào **máy trạng thái xác định theo từng `Zone`** (`cv_worker/state_engine.py`, thuộc lớp xác định của AI Sandwich):
- **Tách khỏi Tracker ID:** Quản lý trạng thái theo `zone_id` thay vì phụ thuộc vào `track_id` của bộ theo dõi đa đối tượng:
  - Mỗi `PARKING_SLOT` duy trì bộ đếm thời gian hiện diện liên tục (≥ 5s để chuyển `OCCUPIED`) và trống liên tục (≥ 3s để chuyển `EMPTY`) (`BR-03`).
  - Mỗi `NO_PARKING` duy trì đồng hồ dừng liên tục (`started_at`), mốc quan sát gần nhất (`last_seen_at`) và bộ đếm khoảng đệm che khuất (`grace period = 5s`).
- **Tách `ended_at` khỏi `Violation.status`:** Khi thời gian dừng đạt **≥ `T` giây** (mặc định 60s), sinh 1 `Violation` ở trạng thái `OPEN` và không tạo trùng lặp trong cùng đợt dừng. Hệ thống tự chốt `ended_at` trong 2 ca: (1) xe vắng mặt quá `grace period` → `ended_at = last_seen_at`, `termination_reason = VEHICLE_LEFT` (không cộng thêm 5s grace period vào `duration_sec`); (2) camera chuyển `OFFLINE` khi vi phạm chưa kết thúc (`ended_at = null`) → `ended_at = last_frame_at`, `termination_reason = CAMERA_OFFLINE`. Trạng thái xử lý `OPEN` → `ACKNOWLEDGED` → `RESOLVED` tách biệt hoàn toàn và chỉ do Operator/Admin cập nhật (`BR-04`, `BR-05`).
- **Quy tắc phụ thuộc cứng:** `state_engine.py` tuyệt đối không import `cv2`, `onnxruntime` hay `fastapi`; nhận dấu thời gian tường minh làm tham số để unit test chạy tức thì và tái lập 100%.

## 3. Alternatives Considered

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Phụ thuộc hoàn toàn vào Multi-Object Tracker (ByteTrack / DeepSORT) để đếm thời gian vi phạm** | Ở 1–2 FPS trên CPU, tracker rất dễ bị **ID switch** khi có xe/người đi ngang che khuất hoặc rung khung hình, làm reset oan đồng hồ 60s hoặc tạo nhiều bản ghi vi phạm trùng lặp (`BR-04`, `NFR-02`). |
| **Đếm theo số khung hình (frame count) thay vì thời gian thực** | Sai lệch nghiêm trọng khi FPS dao động giữa CPU-only (1–2 FPS) và GPU (≥ 5 FPS) hoặc khi luồng RTSP bị giật, phá vỡ sai số thời lượng (`NFR-02`). |
| **Đưa logic debounce lên `frontend/`** | Khiến dữ liệu truy vấn cho `External Consumer App` (`FR-05`) và lịch sử lưu SQLite không nhất quán với màn hình `Live Monitor`. |

## 4. Consequences

### Positive
- Miễn nhiễm hoàn toàn với lỗi ID switch của tracker ở tốc độ 1–2 FPS, giúp giữ sai số thời lượng trong ngưỡng `NFR-02`.
- Dễ kiểm chứng mọi ca biên (nhấp nháy 1 khung hình, che khuất 4.9s vs 5.1s, chốt `ended_at` không cộng grace period) bằng unit test thuần Python không cần video thật.
- Đảm bảo nguồn chân lý duy nhất cho cả `Live Monitor`, lịch sử `Violation` và đầu ra `FR-05`.

### Negative / Trade-offs & Giảm thiểu
- **Giới hạn theo dõi nhiều xe cùng dừng trong 1 đa giác `NO_PARKING`:** Bộ đếm hoạt động theo từng `Zone` nên không tách riêng thời lượng khi có ≥ 2 ô tô đỗ đồng thời trong cùng 1 đa giác vùng cấm (hoặc 2 xe đổi chỗ dưới 5s). *Giảm thiểu:* ghi rõ giới hạn này trong `spec.md` mục 2.3 và khuyến nghị Admin tách các đoạn lối đi dài thành nhiều đa giác `NO_PARKING` riêng khi cấu hình trên `Zone Editor`.
- **Tăng nhẹ độ trễ hiển thị đúng bằng ngưỡng debounce (5s/3s):** Đây là đánh đổi có chủ đích theo `BR-03` và vẫn đảm bảo thời gian phản ánh sau debounce ≤ 5s (`NFR-03`).
- **Mất kết nối camera (`BR-05`):** Khi camera chuyển `OFFLINE` quá 10s, toàn bộ bộ đếm trạng thái tạm bị đặt lại về `UNKNOWN`, đồng thời các `Violation` đang mở (`ended_at = null`) được tự chốt `ended_at = last_frame_at` (`CAMERA_OFFLINE`) mà vẫn giữ nguyên `Violation.status` để Operator không bị trôi cảnh báo.
