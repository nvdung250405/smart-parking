# Training & Evaluation (Cô lập khỏi runtime)

Thư mục `training/` chứa công cụ ngoại tuyến để xuất mô hình YOLO sang ONNX, đánh giá `NFR-01`/`NFR-02` theo lát cắt điều kiện ánh sáng và tạo video giả lập cho kiểm thử soak/smoke.

## Tách môi trường (ADR-0002)

- **Không** cài `torch` hoặc `ultralytics` vào `.venv` runtime hay khai báo trong `pyproject.toml`.
- Tạo môi trường riêng khi cần xuất mô hình `.pt` → `.onnx`:
  ```powershell
  py -3.12 -m venv .venv-train
  .venv-train\Scripts\pip install ultralytics onnx onnxslim
  ```
- Đầu ra mặc định (`data/reports/`, `*.onnx`, `*.avi`) nằm ngoài git; không commit dữ liệu thật hay artifact tạm.

## Schema manifest JSON (`eval_nfr.py`)

Hỗ trợ 2 chế độ:

1. **Direct mode** (so sánh nhãn có sẵn):
   ```json
   {
     "slot_records": [
       {"slice_name": "day_shadow", "zone_id": "S1", "ground_truth": "OCCUPIED", "predicted": "OCCUPIED"}
     ],
     "violations_gt": [{"zone_id": "NP1", "start_sec": 10.0, "end_sec": 85.0}],
     "violations_pred": [{"zone_id": "NP1", "start_sec": 12.0, "end_sec": 84.0}]
   }
   ```
2. **ONNX inference mode** (khi truyền `--model` và manifest có `slot_images`, phù hợp `PKLot`/`CNRPark+EXT` + clip thực tế):
   ```json
   {
     "slot_images": [
       {
         "slice_name": "night_wet",
         "image_path": "images/frame_001.jpg",
         "zones": [
           {"zone_id": "S1", "polygon": [[0.1, 0.2], [0.3, 0.2], [0.3, 0.5], [0.1, 0.5]], "ground_truth": "EMPTY"}
         ]
       }
     ],
     "violations_gt": [],
     "violations_pred": []
   }
   ```

Đường dẫn ảnh tương đối được phân giải theo thư mục chứa file manifest. Chế độ suy luận tái sử dụng trực tiếp `OnnxYoloDetector` và `evaluate_zones_occupancy` từ `apps/cv_worker/` để tránh lệch train-serving.

## Lệnh CLI

Xuất `.pt` → `.onnx` (chạy trong `.venv-train`, mặc định `960` theo `ADR-0006`):
```powershell
.venv-train\Scripts\python.exe -m training.export_onnx --weights best.pt --output models/yolo.onnx --imgsz 960
```

Kiểm tra tương thích mô hình `.onnx` với pipeline runtime trên CPU (tự suy diễn độ phân giải từ ONNX graph):
```powershell
.venv\Scripts\python.exe -m training.export_onnx --verify-only models/yolo.onnx
```

Đánh giá `NFR-01` & `NFR-02` (mặc định ghi `data/reports/eval_nfr.json` và `data/reports/eval_nfr.md`):
```powershell
.venv\Scripts\python.exe -m training.eval_nfr --manifest path/to/manifest.json
.venv\Scripts\python.exe -m training.eval_nfr --manifest path/to/manifest.json --model models/yolo.onnx
```

Sinh video bãi xe giả lập (`.avi`, MJPG):
```powershell
.venv\Scripts\python.exe -m training.synthetic_fixture --output data/reports/synthetic_parking.avi --duration 20 --fps 4
```
