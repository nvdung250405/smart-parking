---
id: ADR-0006
status: accepted
owner: nvdung
date: 2026-12-25
inputs:
  - ../spec.md
  - 0002-onnx-cpu-first-inference.md
---

# ADR-0006: Nâng cấp `yolo11s@960`, Thu nhỏ `cv2.INTER_AREA` & Tự suy diễn `input_size` từ ONNX

> **Trạng thái quan hệ:** *Partially supersedes* giới hạn độ phân giải đầu vào `416–640 px` trong [ADR-0002](0002-onnx-cpu-first-inference.md); giữ nguyên toàn bộ các nguyên tắc cốt lõi khác của `ADR-0002` (ONNX Runtime CPU-first `CUDA → OpenVINO → CPU`, `batch_size = 1`, Python 3.11/3.12 và tách rời `training/` khỏi runtime).

## 1. Context
Trong giai đoạn đánh giá Stage B trên dữ liệu thực tế (`CNRPark+EXT` và bộ video OpenPK `suceava_seq01/02`, `baia_mare_seq01`, `targu_mures_seq02`, lưu tại `data/reports/bench-abc.md` và `data/reports/st11-diag.md`), cấu hình mặc định ban đầu (`yolo11n@640`, `letterbox_bgr` dùng `cv2.INTER_LINEAR`, `worker.py` ép `APP_WORKER_INPUT_SIZE=640`) bộc lộ 3 điểm yếu có thể đo lường rõ ràng:

1. **Bỏ sót nghiêm trọng cảnh đêm có đèn và các ô xa:** `yolo11n@640` chỉ phát hiện trung bình `2.31` xe/frame trên cảnh đêm `suceava_seq02` (bỏ lọt hoàn toàn xe đỗ trong vùng `#2`, tỷ lệ nhận diện `#1` = `0.00`), và đạt Recall rất thấp trên nhóm ô xa (`far W < 160` trên `CNR-EXT`: `0.4467` ở `conf=0.25, strip=0.10`).
2. **Nâng kích thước mạng ở cùng `640 px` không giải quyết được vật thể nhỏ:** Thử nghiệm `yolo11s@640` thậm chí tụt mạnh Recall trên nhóm ô xa (`0.2818`, F1 `0.4293` ở `conf=0.25, strip=0.10`) và vẫn bỏ sót hoàn toàn xe đỗ trong `#2` ban đêm (`suceava_seq02`: `3.56` xe/frame).
3. **Aliasing khi thu nhỏ ảnh `1080p` bằng `cv2.INTER_LINEAR`:** Kiểm tra invariance đa độ phân giải (`1080p` / `720p` / `416px`) trên 10 khung hình `suceava_seq01` (`yolo11n@640`) ghi nhận `11/50` sai khác (đồng nhất 3 mức chỉ `78.0%`, `1080p vs 720p` = `80.0%`), trong đó `8/11` sai khác tập trung tại vùng xa `zone_6` (`1/10` OCC ở `1080p` so với `9/10` ở `720p` và `416px`) do lấy mẫu nội suy tuyến tính gây nhiễu răng cưa khi thu nhỏ gấp 3 lần.

## 2. Decision
1. **Mở rộng dải độ phân giải đầu vào CPU-only từ `416–640 px` lên `416–960 px` và chọn `yolo11s@960` (FP32 static `[1, 3, 960, 960] -> [1, 84, 18900]`, giữ nguyên `conf_threshold = 0.25`) làm mô hình mặc định cho `models/yolo.onnx`:**
   - **Partially supersedes** giới hạn `416–640 px` của [ADR-0002](0002-onnx-cpu-first-inference.md); giữ nguyên nguyên tắc ONNX Runtime CPU-first, `batch_size = 1`, Python 3.11/3.12 và tách rời hoàn toàn `training/`.
   - Số liệu đối chứng A/B/C (`bench-abc.md`, `st11-eval-yolo11s960-area.md`): `yolo11s@960` nâng cảnh đêm `suceava_seq02` từ `2.31` lên **`8.80` xe/frame** (bắt lại xe đỗ `#2`, `#1 = 98%`, `#9 = 98%`); cải thiện mặc định `eval_nfr.py` (`conf=0.25, strip=0.10`) trên `day_rainy` (`F1: 0.7201 → 0.8368`), `day_shadow` (`0.7863 → 0.8170`) và `night_wet` (`0.5663 → 0.6786`); đạt `F1 = 0.818` trên `baia_mare_seq01` (so với `0.533` của `yolo11n@640` và `0.700` của `yolo11s@640`) trong khi giữ nguyên `0` FP trên `targu_mures_seq02` (`0..600s`).
2. **Chuyển `letterbox_bgr` trong `apps/cv_worker/detector.py` sang `cv2.INTER_AREA` khi thu nhỏ:**
   - Khi `new_w < orig_w` hoặc `new_h < orig_h`, dùng `cv2.INTER_AREA` để chống aliasing; giữ `cv2.INTER_LINEAR` khi phóng to.
   - Đã kiểm chứng xóa sạch `8/8` sai khác trên `zone_6` (`yolo11n@640`: đồng nhất `1080p vs 720p` tăng `80.0% → 100.0%`, 3 mức `78.0% → 94.0%`), và trên `yolo11s@960` đạt **`50/50 (100.0%)`** cho `1080p vs 720p` cùng **`48/50 (96.0%)`** cho cả 3 mức `1080p`/`720p`/`416px`.
3. **Tự suy diễn static square `input_size` từ metadata đồ thị ONNX:**
   - `OnnxYoloDetector.__init__` chấp nhận `input_size: int | None = None`; khi `None`, tự suy diễn `H` từ tensor đầu vào 4D `[N, C, H, W]` khi `H == W > 0` (fallback `640` nếu shape động hoặc bất thường).
   - `apps/cv_worker/worker.py` (`_build_detector_from_env`) chỉ ép kích thước khi người vận hành đặt tường minh `APP_WORKER_INPUT_SIZE`; khi bỏ trống, tự khớp kích thước mô hình trong `models/yolo.onnx` mà không cần sửa biến môi trường khi thay model.

## 3. Alternatives Considered

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Giữ nguyên `yolo11n@640` và hạ `conf_threshold` xuống `0.15`** | Dù cải thiện một phần trên `CNR-EXT`, cảnh đêm `suceava_seq02` vẫn chỉ đạt `3.25` xe/frame và tiếp tục bỏ sót hoàn toàn xe đỗ tại vùng `#2`; đồng thời tăng rủi ro báo giả trên nền đường có bóng/vạch kẻ. |
| **Chuyển sang `yolo11s@640`** | Chi phí suy luận tăng `2.3×` so với `yolo11n@640` (`76.24 ms` vs `32.53 ms`) nhưng Recall nhóm ô xa `W < 160` tụt còn `0.2818` và vẫn không phát hiện được xe đỗ tại `#2` ban đêm (`suceava_seq02`). |
| **Export ONNX dynamic input shape `[1, 3, -1, -1]`** | Giảm khả năng tối ưu tĩnh bộ nhớ đệm trong ONNX Runtime CPU, tăng độ phức tạp kiểm chứng và không cần thiết vì mỗi lần thay model chỉ cần đặt tệp static `.onnx` mới vào `models/yolo.onnx` để runtime tự suy diễn kích thước. |

## 4. Consequences

### Positive
- Khắc phục triệt để hiện tượng aliasing `zone_6` khi thu nhỏ luồng `1080p` (`1080p vs 720p = 100.0%`).
- Nâng đáng kể độ nhạy ban đêm có đèn (`suceava_seq02`: `2.31 → 8.80` xe/frame, bắt lại `#2`), cải thiện đồng thời độ che mờ quyền riêng tư ban đêm (`NFR-07`: `12` xe được che mờ ở `t = 81.12s` so với `4` xe của `yolo11n@640`) và nâng `ST-12` trên `baia_mare_seq01` lên `F1 = 0.818` mà vẫn giữ `0` FP trên `targu_mures_seq02`.
- Đạt trọn vẹn mục tiêu `NFR-04` và `NFR-05` trên CPU-only (`i5-12450H`, 15.63 GB RAM, `ST-10` 1800s trên 2 video `1080p` thật + MJPEG): `avg_fps_per_camera = 2.409 FPS` (`min 2.039`, `max 2.503`), `api_p95_ms = 15.675 ms`, `sse_p95_sec = 1.182 s`, `max_wal_size_mb = 0.008 MB`, `0` crash qua ~6 vòng `EOF_LOOP_RESET`.

### Negative / Trade-offs & Giảm thiểu
- **Tăng mức RAM của tiến trình `cv_worker/`:** `worker_rss_mb` tăng từ ~`189 MB` (`yolo11n@640`) lên ~`689 MB` (`yolo11s@960`, `baseline 697.73 MB`, `final 688.797 MB`, `max 714.551 MB`, tăng ròng `-1.28%`, tốc độ biến thiên giảm tốc rõ sau `t = 261s` và đi ngang ở `Q4`), và dung lượng tệp `.onnx` tăng từ `10.24 MB` lên `36.49 MB`. *Giảm thiểu:* vẫn chiếm `< 5%` tổng RAM laptop mục tiêu `16 GB`, giữ `batch_size = 1` và một ONNX session dùng chung cho cả 2 camera.
- **Giảm trần FPS trên CPU yếu hơn `i5-12450H`:** Độ trễ suy luận tăng từ `32.53 ms` lên `174.21 ms` mỗi khung `1080p`. *Giảm thiểu:* nhờ cơ chế tự suy diễn `input_size`, máy cấu hình thấp có thể thay trực tiếp tệp `yolo11n@640` vào `models/yolo.onnx` mà không cần sửa mã nguồn hay biến môi trường.
