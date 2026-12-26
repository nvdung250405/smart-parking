---
id: ADR-0007
status: accepted
owner: nvdung
date: 2026-12-26
inputs:
  - ../spec.md
  - 0001-yolo-ground-contact-detection.md
  - 0006-yolo11s-960-inter-area.md
---

# ADR-0007: Fine-tune `yolo11s@960` cho góc nhìn Top-Down (VisDrone + COCO Replay) & Model Card

> **Trạng thái quan hệ:** *Extends* [ADR-0006](0006-yolo11s-960-inter-area.md) (giữ nguyên kiến trúc `yolo11s@960`, FP32 static `[1, 3, 960, 960] -> [1, 84, 18900]`, `cv2.INTER_AREA`, tự suy diễn `input_size`) và ghi nhận cập nhật `DEFAULT_STRIP_HEIGHT_RATIO = 0.35` trong `apps/cv_worker/spatial.py` (mở rộng từ [ADR-0001](0001-yolo-ground-contact-detection.md) để ôm đủ cả bánh gần và bánh xa dưới phối cảnh cao).

## 1. Context
Sau khi nâng cấp lên `yolo11s@960` pretrained COCO theo [ADR-0006](0006-yolo11s-960-inter-area.md) và mở rộng dải tiếp xúc mặt đất `DEFAULT_STRIP_HEIGHT_RATIO = 0.35`, kiểm chứng thực tế trên 2 camera mẫu và tập chuẩn `ST-11` bộc lộ 2 giới hạn do **Covariate Shift** của trọng số COCO gốc:

1. **Tụt độ tin cậy và gộp bounding box ở góc nhìn top-down (~45°):** Trên camera **Cổng B** (`targu_mures_seq02.mp4`, xe nhỏ kích thước `~38–46 × 22–26 px`, bitrate webcam mềm), bản Champion pretrained chỉ nhận đúng `7–9/11` ô qua 5 mốc `t = 5..300s`. Chẩn đoán trực quan (`data/reports/cong-b-diag/summary.md`) xác nhận đa giác và dải đáy `35%` đều chính xác, nhưng 3 ô `A-02`, `A-10`, `A-11` bị tụt dưới ngưỡng `conf = 0.25` (`A-10: 0.139`, `A-11: 0.149`, `A-02: 0.190` kèm box gộp đôi `0.367` trùm `A-02 + A-03`).
2. **`Precision(EMPTY)` trên `ST-11` chưa đạt ngưỡng tối thiểu `≥ 90%`:** Ở cấu hình runtime `conf = 0.25, bbr = 0.25, strip = 0.35`, bản pretrained đạt `day_shadow: F1 = 90.76%, Precision(EMPTY) = 77.50%` và `day_rainy: F1 = 95.03%, Precision(EMPTY) = 87.68%` (tổng `307` FN trên `76` ảnh `CNRPark+EXT`).

## 2. Decision
1. **Ưu tiên *Data Iteration* thay vì nâng kích thước mạng, giữ nguyên 100% hợp đồng runtime `80` lớp COCO:**
   - Giữ nguyên kiến trúc `yolo11s@960` và đầu ra 80 lớp `[1, 84, 18900]` (chỉ ánh xạ nhãn về `{0: person, 2: car, 5: bus, 7: truck}`) để không phá `NFR-04` trên CPU-only, không cần sửa bất kỳ dòng mã nào trong `apps/cv_worker/detector.py`, và bảo toàn lớp `0: person` phục vụ che mờ khuôn mặt `NFR-07`.
2. **Fine-tune 2 giai đoạn trên Google Colab (T4 15 GB) từ `yolo11s.pt` với dữ liệu trộn chống *catastrophic forgetting*:**
   - **Tập dữ liệu huấn luyện:** Trộn **VisDrone2019-DET** (góc cao và ban đêm, ánh xạ nhãn `0/1 -> 0`, `3/4 -> 2`, `5 -> 7`, `8 -> 5`) cùng **COCO2017 replay** (`3,000` ảnh train / `300` ảnh val, tách cứng tập `train`/`val` chống *data leakage*) nhằm giữ vững khả năng nhận diện góc nghiêng truyền thống (`Cổng A`, `CNRPark+EXT`) và lớp `person`.
   - **Giai đoạn 1 (Warm-up head):** `freeze=10`, `15` epochs, `batch=12`, `AdamW`, `lr0=5e-4`, `cos_lr`, `flipud=0` → đạt đỉnh tại Epoch 14: `mAP50 = 0.5978`, `mAP50-95 = 0.3727`.
   - **Giai đoạn 2 (Unfreeze toàn mạng):** `freeze=0`, `30` epochs, `batch=12`, `AdamW`, `lr0=1.2e-4`, `close_mosaic=10`, `patience=10` → `best.pt` đạt **`P = 0.7396`, `R = 0.5772`, `mAP50 = 0.6408`, `mAP50-95 = 0.4140`** (tăng mạnh so với baseline `smoke_960`: `mAP50 = 0.3956`, `mAP50-95 = 0.2548`).
3. **Xuất ONNX tĩnh FP32 và Promote qua cổng kiểm định 5 cổng:**
   - Xuất `models/yolo.onnx` với `imgsz=960, half=False, dynamic=False, simplify=True, opset=17`.
   - Phê duyệt promote sau khi vượt qua `6/6` gate checks của `data/stage-b/compare_champion_challenger.py` (`verdict = PROMOTE`), đo bổ sung `NFR-02` (`data/stage-b/eval_nfr02_promoted.py`), và xác minh trực tiếp trên Desktop App (`Cổng A` + `Cổng B`).

## 3. Model Card (Vận hành Runtime)

### 3.1. Định danh Artifact & Rollback
- **Model đang dùng (Promoted):** `models/yolo.onnx` (`38,261,665 B` ≈ `36.49 MB`, `sha256: dec1916bf237813cd49feb9223c1daf1eeef28d29e8cb1ec797bd93f5fc60f97`).
- **Model dự phòng (Rollback Champion `ADR-0006`):** `data/stage-b/models-cand/yolo11s_960.onnx` (`38,261,678 B`, `sha256: bb2b9e61daaade74d1416963b0fd9d3b5df0a9e0996c852b30cfcff3b32fbb14`).
- **Lệnh rollback 1 dòng (PowerShell):**
  ```powershell
  Copy-Item -Force "data/stage-b/models-cand/yolo11s_960.onnx" "models/yolo.onnx"
  ```

### 3.2. Hợp đồng suy luận & Ngưỡng mặc định
- **Tensor I/O:** Input `images` FP32 `[1, 3, 960, 960]` → Output FP32 `[1, 84, 18900]`; tiền xử lý `letterbox_bgr` dùng `cv2.INTER_AREA` khi thu nhỏ.
- **Ngưỡng vận hành:** `conf_threshold = 0.25`, `strip_height_ratio = 0.35`, `bottom_band_ratio = 0.25`.
- **Tốc độ CPU (`i5-12450H`, `CPUExecutionProvider`):** `verify-only` đạt `141.1–157.5 ms/frame`; benchmark song song `251` khung hình (`compare_champion_challenger.py`) cho `p95 = 511.79 ms` so với `507.86 ms` của Champion (`+0.8%`, không suy giảm thông lượng).

### 3.3. Bảng đối chứng Champion vs Promoted Model
*(Nguồn: `data/reports/champion-vs-challenger/comparison_report.json` và `data/reports/nfr02-promoted/nfr02_promoted_summary.json`)*

| Hạng mục kiểm định | Champion (`ADR-0006`) | Promoted (`ADR-0007`) | Hiệu số (`Δ`) |
| --- | --- | --- | --- |
| `ST-11 day_shadow` (`strip=0.35`) | `F1=0.9076` / `P(EMP)=0.7750` | **`F1=0.9725` / `P(EMP)=0.9380`** | `+0.0649` / `+0.1630` |
| `ST-11 day_rainy` (`strip=0.35`) | `F1=0.9503` / `P(EMP)=0.8768` | **`F1=0.9870` / `P(EMP)=0.9689`** | `+0.0367` / `+0.0921` |
| `ST-11 night_wet` (`22` ảnh) | `F1=0.7918` / `P(EMP)=0.6835` | **`F1=0.8590` / `P(EMP)=0.7593`** | `+0.0672` / `+0.0758` |
| `ST-11 night_wet_lit` (`14` ảnh) | `F1=0.8824` / `P(EMP)=0.7121` | **`F1=0.9149` / `P(EMP)=0.7809`** | `+0.0325` / `+0.0688` |
| `ST-11 all_slices` (`76` ảnh) | `FN=307`, `FP=25` | **`FN=134`, `FP=32`** | `-173` FN / `+7` FP |
| Cổng B top-down (`t=5..300s`, 5 mốc) | `7–9/11` (`t=5s`: `mean_conf=0.5737`) | **`11/11` mọi mốc (`t=5s`: `0.8219`)** | `+2..+4` ô / `+0.2482` |
| Cổng B 3 ô từng trượt (`t=5s`) | `A-02 / A-10 / A-11`: `EMPTY` | **`0.7005 / 0.8545 / 0.8337`** (`OCC`) | Khắc phục `3/3` |
| Cổng A góc nghiêng (`suceava_seq01`) | `12/12` OCC, `avg_persons=1.00` | **`12/12` OCC, `avg_persons=1.00`** | Không quên góc nghiêng |
| Cảnh đêm `suceava_seq02` & `NFR-07` | `8.60` xe/f; `255.26 KB` (`12` xe, `0` người) | **`12.73` xe/f; `258.02 KB` (`12` xe, `1` người)** | `+4.13` xe/f, `≤ 512 KB` |
| `NFR-02 targu_mures_seq02` (`0..300s`) | `0` FP | **`0` FP** | Giữ sạch báo giả |
| `NFR-02 suceava_seq01` (`#2, #4`) | `P=1.00 / R=1.00 / F1=1.00` | **`P=1.00 / R=1.00 / F1=1.00`** | Bảo toàn `100%` |
| `NFR-02 baia_mare_seq01` (GT máy) | `P=0.8182 / R=0.8182`, `MAE=97.44s` | **`P=0.8889 / R=0.7273`, `MAE=0.88s` (`@0.10`) / `12.87s` (`@0.35`)** | `+0.0707` P, giảm mạnh MAE |

### 3.4. Giới hạn đã biết & Hướng dẫn vận hành
1. **Dương tính giả nền kiến trúc góc cao (*background FP*):** Trên góc nhìn gần thẳng đứng có dính mặt tiền tòa nhà (cửa sổ/ban công chữ nhật, vòm cổng trắng-đen), mô hình có thể sinh bbox `car`/`truck` trên chi tiết kiến trúc ngoài lòng đường (đã ghi nhận trên `targu_mures_seq02.mp4`). *Hướng dẫn vận hành:* vẽ đa giác `PARKING_SLOT` và `NO_PARKING` gọn trong mặt bãi/lòng đường, tránh chờm mép lên bậc thềm hoặc mặt tiền tòa nhà (đã xác minh triệt tiêu hoàn toàn báo giả trên Cổng B `NP-01`).
2. **Đánh đổi hình học `strip = 0.35` trên vùng cấm rất hẹp:** Trên bộ nhãn máy `baia_mare_seq01`, `zone_17` kết thúc sớm `89s` ở `strip = 0.35` (so với `MAE = 0.88s` ở `strip = 0.10`) và `zone_18` ở khoảng cách xa còn `3` FN (`Recall = 72.73%`).
3. **Phạm vi ngoài hỗ trợ:** Giữ nguyên giới hạn trong [spec.md](../spec.md) (môi trường tối đen không đèn chiếu sáng, mưa lớn mờ ống kính, xe máy, ALPR).

## 4. Alternatives Considered & Consequences

### 4.1. Các phương án đã cân nhắc và loại bỏ

| Phương án | Lý do loại bỏ |
| --- | --- |
| **Nâng kích thước mạng lên `yolo11m@960`** | Chi phí suy luận CPU tăng vượt trần `NFR-04` (`1–2 FPS/cam` trên laptop không GPU), trong khi vấn đề chính là *covariate shift* góc top-down chứ không phải thiếu dung lượng mạng. |
| **Huấn luyện đầu ra mới 4 lớp (`person, car, bus, truck`)** | Phá hợp đồng `[1, 84, 18900]` của `apps/cv_worker/detector.py` và `training/export_onnx.py`, buộc phải sửa mã runtime và mất khả năng hoán đổi rollback tức thì sang model COCO chuẩn. |
| **Fine-tune 100% bằng VisDrone2019-DET (không COCO replay)** | Gây *catastrophic forgetting* trên camera góc nghiêng tầm thấp (`Cổng A`, `CNRPark+EXT`) và làm tụt độ nhạy nhận diện `person` cho `NFR-07`. |
| **Fine-tune tiếp vòng 2 bổ sung hard-negative kiến trúc ngay lập tức** | Chưa cần chặn nghiệm thu MVP vì toàn bộ `6/6` cổng đối chứng đều `PASS`, lỗi nền kiến trúc nằm ngoài mặt đường và khắc phục sạch bằng quy tắc vẽ vùng vận hành; ghi nhận làm hướng nâng cấp hậu MVP nếu mở rộng sang bãi xe sát mặt tiền nhà. |

### 4.2. Hệ quả (Consequences)
- **Positive:** Đưa `ST-11` vượt ngưỡng tối thiểu và tiệm cận/đạt mục tiêu trên cả `day_shadow`, `day_rainy` và `night_wet` (`F1` tăng `+3.25%` đến `+6.72%`, `Precision(EMPTY)` tăng tới `+16.30%`); xử lý dứt điểm 3 ô bỏ sót trên Cổng B (`11/11` ổn định xuyên suốt `5..300s`); giữ nguyên tốc độ CPU (`+0.8%` P95), không cần sửa một dòng code runtime nào và có thể rollback trong 1 lệnh.
- **Negative / Trade-offs:** Tăng nhẹ dương tính giả nền ở kiến trúc góc cao ngoài bãi xe (có thể gây blur thừa trên cửa sổ tòa nhà trong ảnh `NFR-07`, không gây rò rỉ riêng tư) và giảm nhẹ `Recall` trên vùng xa `zone_18` của `baia_mare_seq01` (`0.8182 → 0.7273`, đổi lại `Precision` tăng lên `0.8889` và `MAE` giảm từ `97.44s` xuống `0.88s`/`12.87s`).
