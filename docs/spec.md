---
id: DOC-SPEC
status: draft
owner: nvdung
updated: 2026-12-27
inputs: []
---

# Đặc tả Hệ thống Smart Parking (Chủ đề 12)

> **Đề tài:** Ứng dụng AI nhận diện chỗ đỗ trống và xe đỗ sai quy định từ camera.

---

## 1. Overview & Problem Statement

### 1.1. Bối cảnh & Vấn đề
Tại các bãi đỗ xe ô tô vừa và nhỏ (trường học, tòa nhà, khu dân cư), việc kiểm đếm chỗ trống và phát hiện xe đỗ sai vị trí (chặn lối đi, đỗ ở vùng cấm) hiện chủ yếu thực hiện thủ công bằng mắt thường hoặc tuần tra định kỳ. Cách làm này gây ra 3 vấn đề:
- Tài xế mất thời gian đi vòng tìm chỗ trống, gây ùn ứ nội khu.
- Bảo vệ phản ứng chậm khi có xe đỗ sai quy định gây cản trở giao thông hoặc lối thoát hiểm.
- Thiếu dữ liệu trạng thái bãi xe theo thời gian thực để chia sẻ cho các ứng dụng bên ngoài (bảng điện tử, ứng dụng dẫn đường).

### 1.2. Mục tiêu (Purpose – Advantage – Measurement)
- **Purpose:** Tự động hóa việc giám sát trạng thái từng ô đỗ và phát hiện hành vi đỗ xe sai quy định từ luồng video camera cố định.
- **Advantage:** Giảm thao tác kiểm đếm thủ công của bảo vệ, rút ngắn thời gian phát hiện vi phạm, và cung cấp dữ liệu chỗ trống đáng tin cậy ngay trên máy cục bộ với chi phí hạ tầng $0.
- **Measurement:** Đạt độ chính xác nhận diện ô đỗ và vi phạm theo tiêu chí `NFR-01`–`NFR-02`, cập nhật giao diện sau chống nhiễu trong ≤ 5 giây (`NFR-03`), và chạy ổn định liên tục ≥ 30 phút không tràn bộ nhớ (`NFR-05`).

### 1.3. Các bên liên quan & Phân quyền

| Vai trò | Mô tả ngắn | Xem Live & Thống kê | Cấu hình Camera & Vùng | Xử lý Vi phạm | Truy vấn dữ liệu chỗ trống ngoài |
| --- | --- | :---: | :---: | :---: | :---: |
| **Operator (Bảo vệ)** | Theo dõi trực tiếp bãi xe, tiếp nhận và xác nhận xử lý cảnh báo đỗ sai | Có | Không | Có (Xác nhận/Đóng) | Không |
| **Admin (Quản trị)** | Thiết lập nguồn camera, vẽ/hiệu chỉnh vùng đỗ & vùng cấm, cấu hình ngưỡng | Có | Có | Có | Không |
| **External Consumer App** | Ứng dụng/hệ thống bên ngoài lấy số lượng và trạng thái chỗ trống | Không | Không | Không | Có (Chỉ đọc) |

> **Lưu ý phạm vi MVP:** Phiên bản MVP vận hành cục bộ không xây dựng hệ thống tài khoản/đăng nhập đa người dùng; việc tách tài khoản riêng giữa Operator và Admin nằm ngoài phạm vi MVP. Các thao tác ghi được bảo vệ bằng cơ chế phiên cục bộ chống truy cập trái phép từ nguồn bên ngoài.

---

## 2. Scope, Non-goals & Limitations

### 2.1. Trong phạm vi (In-Scope)
- `[ASSUMPTION]` Giám sát 1 bãi đỗ ô tô thuần túy có vạch kẻ từng ô rõ ràng, sử dụng 1–2 góc camera cố định (không xoay PTZ), bao gồm các ô đỗ (`PARKING_SLOT`) và tối thiểu 1 vùng cấm đỗ (`NO_PARKING` như lối đi, lòng đường, vỉa hè).
- `[ASSUMPTION]` Hỗ trợ đầu vào từ luồng camera trực tiếp (RTSP) hoặc tệp video tự quay/công khai phát giả lập luồng; sử dụng bộ dữ liệu chuẩn công khai (`PKLot`, `CNRPark+EXT`) để đối chiếu đánh giá độ chính xác.
- `[ASSUMPTION]` Vận hành trong các điều kiện: ban ngày, có bóng râm, ban đêm có đèn chiếu sáng, mặt đường ướt hoặc mưa nhẹ.
- Cung cấp giao diện vận hành cục bộ và giao diện truy vấn dữ liệu chỗ trống cho ứng dụng bên ngoài.

### 2.2. Ngoài phạm vi (Non-Goals)
- `[ASSUMPTION]` Không hỗ trợ xe máy, xe đạp hoặc nhận diện phân loại phương tiện hỗn hợp ngoài ô tô.
- `[ASSUMPTION]` Không đọc biển số xe (ALPR/OCR), không nhận diện danh tính người lái.
- `[ASSUMPTION]` Không bao gồm nghiệp vụ thanh toán, barie tự động, đặt chỗ trước hay dẫn đường trong bãi.
- `[ASSUMPTION]` Không xử lý camera di động/PTZ tự xoay góc và không cam kết độ chính xác trong môi trường tối đen không đèn hoặc mưa lớn làm mờ ống kính.

### 2.3. Ràng buộc & Giới hạn thực tế (Constraints & Limitations)
- **Nhân lực & Thời gian:** 1 người thực hiện (có hỗ trợ từ AI coding assistant), mục tiêu hoàn thành phần lõi trong 8–10 tuần.
- **Chi phí & Hạ tầng:** Chi phí hạ tầng $0; triển khai và vận hành hoàn toàn cục bộ trên laptop cá nhân (16 GB RAM, GPU RTX 3050 Ti) và bắt buộc có chế độ chạy được trên máy chỉ có CPU.
- **Môi trường & Góc nhìn:** Hiệu quả nhận diện phụ thuộc vào góc lắp camera cố định ít bị che khuất liên tục bởi tán cây/cột và chất lượng ánh sáng ban đêm.
- **Giới hạn theo dõi vùng cấm:** Bộ đếm thời gian đỗ sai hoạt động theo từng đa giác `Zone` (`NO_PARKING`), không phân biệt nhiều ô tô đỗ đồng thời trong cùng một đa giác vùng cấm.
- **Quyền riêng tư:** Không lưu trữ video gốc dài hạn; chỉ lưu ảnh bằng chứng vi phạm đã che mờ thông tin nhạy cảm và có thời hạn tự xóa.

---

## 3. Glossary & Domain Model

### 3.1. Thực thể cốt lõi

| Thực thể | Định nghĩa ngắn | Thuộc tính chính |
| --- | --- | --- |
| `ParkingLot` | Bãi đỗ xe được quản lý (hệ thống khởi tạo sẵn 1 bãi mặc định; không có CRUD `ParkingLot` ở MVP) | `lot_id`, `name`, `total_slots`, `camera_ids` |
| `Camera` | Nguồn video cố định gắn với bãi xe | `camera_id`, `lot_id`, `name`, `source_type` (`RTSP` / `VIDEO_FILE`), `source_uri`, `enabled`, `connectivity` (`ONLINE` / `OFFLINE`), `last_frame_at` |
| `Zone` | Đa giác định nghĩa trên khung hình camera | `zone_id`, `camera_id`, `label`, `zone_type` (`PARKING_SLOT` / `NO_PARKING`), `polygon`, `violation_threshold_sec` (chỉ dùng cho `NO_PARKING`) |
| `SlotState` | Trạng thái hiện tại của một ô đỗ | `zone_id`, `status` (`EMPTY` / `OCCUPIED` / `UNKNOWN`), `updated_at`, `confidence` |
| `Violation` | Sự kiện xe đỗ sai trong vùng cấm vượt ngưỡng thời gian | `violation_id`, `camera_id`, `zone_id`, `zone_label_snapshot`, `started_at`, `detected_at`, `ended_at`, `termination_reason` (`VEHICLE_LEFT` / `CAMERA_OFFLINE`), `duration_sec`, `status` (`OPEN` / `ACKNOWLEDGED` / `RESOLVED`), `snapshot_id` |
| `Snapshot` | Ảnh chụp bằng chứng của một vi phạm đã xử lý riêng tư | `snapshot_id`, `violation_id`, `captured_at`, `anonymized` (`true`), `expires_at` |

### 3.2. Quan hệ thực thể & Vòng đời trạng thái
- **Quan hệ cốt lõi:**
  - `ParkingLot` (1) — (N) `Camera`: Một bãi đỗ quản lý 1–2 camera cố định.
  - `Camera` (1) — (N) `Zone`: Mỗi camera chứa nhiều đa giác `PARKING_SLOT` và ít nhất một `NO_PARKING`.
  - `Zone[PARKING_SLOT]` (1) — (1) `SlotState`: Mỗi ô đỗ có đúng một trạng thái hiện hành.
  - `Zone[NO_PARKING]` (1) — (N) `Violation` (1) — (0..1) `Snapshot`: Mỗi sự kiện vi phạm gắn tối đa một ảnh bằng chứng (có thể rỗng sau khi hết hạn TTL).
- **Trạng thái ô đỗ (`SlotState`):** Khởi tạo `UNKNOWN` → chuyển `EMPTY` hoặc `OCCUPIED` sau khi có khung hình hợp lệ và qua bộ lọc chống nhiễu (`BR-03`). Khi camera mất kết nối quá ngưỡng (`BR-05`), mọi ô thuộc camera chuyển về `UNKNOWN`.
- **Trạng thái kết nối (`Camera.connectivity`):** `ONLINE` (nhận khung hình đều) ↔ `OFFLINE` (mất kết nối hoặc hết khung hình vượt ngưỡng chờ).
- **Vòng đời vi phạm (`Violation.status` & `ended_at`):** Hệ thống tự động chốt `ended_at` trong hai trường hợp: (1) xe rời vùng cấm quá `grace period` → chốt `ended_at = last_seen_at` (`termination_reason = VEHICLE_LEFT`, không cộng thêm 5 giây `grace period` vào `duration_sec`); (2) camera chuyển `OFFLINE` khi vi phạm chưa kết thúc (`ended_at = null`) → tự chốt `ended_at = last_frame_at` (`termination_reason = CAMERA_OFFLINE`). Trạng thái xử lý `Violation.status` (`OPEN` → `ACKNOWLEDGED` → `RESOLVED`) tách biệt hoàn toàn với `ended_at`, không bị thay đổi khi camera mất tín hiệu và chỉ do Operator/Admin cập nhật.

### 3.3. Thuật ngữ vận hành
- **Điểm tiếp xúc mặt đất (Ground Contact Point):** Vùng đáy tiếp giáp mặt đường của ô tô dùng để đối chiếu với đa giác ô đỗ, tránh sai lệch do góc nhìn phối cảnh của camera.
- **Debounce:** Khoảng thời gian ổn định tối thiểu trước khi xác nhận chuyển trạng thái ô đỗ nhằm lọc nhiễu tức thời.
- **Grace Period:** Khoảng đệm thời gian giữ nguyên đồng hồ đếm vi phạm khi xe tạm thời bị che khuất.
- **TTL (Time-To-Live):** Thời hạn lưu trữ tối đa của ảnh bằng chứng vi phạm trước khi bị xóa tự động.

---

## 4. Business Rules (`BR-01`–`BR-07`)

- **`BR-01` — Quy tắc hình học xác định ô đỗ bận:** Chỉ tính đối tượng **ô tô** (loại trừ người đi bộ, vật thể nhỏ và bóng râm). Bất kỳ ô `PARKING_SLOT` nào có **dải đáy tiếp xúc mặt đất (bottom band/edge)** của ô tô chiếm dụng **≥ ngưỡng cấu hình (mặc định 25% bề rộng đáy)** đều được đánh dấu `OCCUPIED`.
- **`BR-02` — Xe đỗ lệch & lấn 2 ô (hệ quả trực tiếp của `BR-01`):** Nhờ áp dụng thống nhất quy tắc dải đáy ≥ 25% bề rộng đáy của `BR-01`, hệ thống tự động bao phủ cả trường hợp xe đỗ hơi lệch trong ô đơn lẫn trường hợp xe đỗ lấn vạch sang 2 ô `PARKING_SLOT` liền kề (đánh dấu **cả 2 ô đều là `OCCUPIED`** để tránh báo sai chỗ trống không thể đỗ vào).
- **`BR-03` — Chống nhiễu trạng thái ô đỗ (Debounce):** Để loại bỏ nhiễu từ xe đi ngang hoặc dao động nhận diện giữa các khung hình:
  - Ô đang `EMPTY` chỉ chuyển sang `OCCUPIED` khi có ô tô hiện diện liên tục tối thiểu **5 giây**.
  - Ô đang `OCCUPIED` chỉ chuyển sang `EMPTY` khi ô trống liên tục tối thiểu **3 giây**.
- **`BR-04` — Phát hiện đỗ sai vùng cấm & Khoảng đệm che khuất:** Với mỗi vùng `NO_PARKING`, hệ thống đếm thời gian dừng liên tục của ô tô trong vùng:
  - Khi thời gian dừng đạt **≥ `T` giây** (mặc định **60 giây**, cho phép cấu hình riêng theo từng vùng `[ASSUMPTION]`), hệ thống tạo mới 1 bản ghi `Violation` ở trạng thái `OPEN` kèm `Snapshot`.
  - Áp dụng khoảng đệm che khuất (`grace period`) **5 giây**: nếu xe tạm bị khuất bởi người hoặc xe khác đi ngang trong ≤ 5 giây, đồng hồ đếm thời gian dừng không bị đặt lại về 0.
  - Không tạo trùng lặp nhiều bản ghi `Violation` đang `OPEN` cho cùng một đợt dừng liên tục trong cùng một vùng; hệ thống cập nhật `duration_sec` và tự chốt `ended_at` theo thời điểm cuối cùng thấy xe khi xe rời vùng quá `grace period` (`termination_reason = VEHICLE_LEFT`, không cộng thêm 5 giây `grace period` vào `duration_sec`). Nếu camera chuyển `OFFLINE` khi vi phạm chưa kết thúc (`ended_at = null`), hệ thống tự chốt `ended_at = last_frame_at` (`termination_reason = CAMERA_OFFLINE`) và giữ nguyên `Violation.status` để Operator không bị trôi cảnh báo. Trạng thái `OPEN` → `ACKNOWLEDGED` → `RESOLVED` chỉ do Operator/Admin cập nhật.
- **`BR-05` — Mất tín hiệu camera:** Nếu camera mất kết nối hoặc không nhận được khung hình mới quá ngưỡng chờ (mặc định **10 giây**), hệ thống đánh dấu camera là `OFFLINE`, chuyển toàn bộ ô thuộc camera đó sang trạng thái `UNKNOWN` (tuyệt đối không hiển thị thành `EMPTY`) và tự chốt `ended_at = last_frame_at` (`termination_reason = CAMERA_OFFLINE`) cho mọi `Violation` đang mở của camera đó mà không thay đổi `Violation.status`.
- **`BR-06` — Quyền riêng tư & Thời hạn lưu trữ:** Hệ thống không lưu trữ video gốc dài hạn. Mọi `Snapshot` bằng chứng vi phạm bắt buộc phải che mờ vùng nhạy cảm (biển số xe và khuôn mặt người nếu có) trước khi hiển thị/lưu lâu dài, đồng thời tự động xóa khi hết hạn TTL (mặc định **7–30 ngày**, cấu hình được `[ASSUMPTION]`).
- **`BR-07` — Tính bất biến tọa độ vùng theo độ phân giải:** Tọa độ đa giác của `Zone` phải được lưu theo tỷ lệ chuẩn hóa (0..1) so với kích thước khung hình để không bị lệch vùng khi thay đổi độ phân giải luồng vào hoặc khi chuyển đổi chế độ suy luận nhẹ trên CPU.

---

## 5. Functional Requirements (`FR-01`–`FR-06`)

### `FR-01` — Quản lý nguồn Camera
- **Mô tả:** Cho phép Admin thêm, sửa, xóa và bật/tắt các nguồn camera trực tiếp (RTSP) hoặc tệp video mẫu phát giả lập luồng cho bãi xe.
- **Nguồn:** `BR-05`
- **Luồng chính:** Admin nhập tên camera, chọn loại nguồn (`RTSP` hoặc `VIDEO_FILE`), cung cấp địa chỉ/đường dẫn nguồn và lưu; hệ thống kiểm tra kết nối, cập nhật trạng thái `ONLINE` và bắt đầu nhận khung hình.
- **Luồng lỗi/ca biên:** Địa chỉ nguồn không hợp lệ, sai thông tin đăng nhập RTSP hoặc tệp video hỏng/không đọc được → hiển thị thông báo lỗi cụ thể, giữ cấu hình ở trạng thái `OFFLINE` và không làm gián đoạn các camera khác; với nguồn `VIDEO_FILE` khi chạy hết tệp (EOF), hỗ trợ chế độ lặp lại (`loop`, mặc định bật khi phát giả lập) và **bắt buộc đặt lại toàn bộ bộ đếm trạng thái tạm** của luồng đó khi quay về đầu clip để không cộng dồn thời lượng xuyên biên vòng lặp; khi tắt/xóa camera, các ô thuộc camera đó ngừng cập nhật hoặc chuyển `UNKNOWN`, nhưng **không được xóa lịch sử `Violation` đã ghi nhận** (giữ nguyên bản ghi kèm nhãn vùng tại thời điểm vi phạm).

### `FR-02` — Quản lý Vùng (`Zone`) & Ngưỡng vi phạm
- **Mô tả:** Cho phép Admin vẽ mới, chỉnh sửa tọa độ đa giác, gắn nhãn loại vùng (`PARKING_SLOT` / `NO_PARKING`), xóa vùng trên ảnh tĩnh mới nhất của camera và cấu hình ngưỡng `T` cho từng vùng cấm.
- **Nguồn:** `BR-01`, `BR-02`, `BR-04`, `BR-07`
- **Luồng chính:** Admin chọn camera, tải khung hình tham chiếu, vẽ/kéo đỉnh đa giác cho từng ô đỗ hoặc vùng cấm, đặt nhãn và giá trị `violation_threshold_sec` (nếu là `NO_PARKING`), sau đó lưu; cấu hình mới có hiệu lực ngay cho luồng giám sát.
- **Luồng lỗi/ca biên:** Đa giác có ít hơn 3 đỉnh, tự cắt, trùng nhãn trong cùng camera hoặc ngưỡng `T ≤ 0` → từ chối lưu và nêu rõ vị trí lỗi; nếu camera đang `OFFLINE` chưa có khung hình tham chiếu → thông báo không thể vẽ mới cho tới khi lấy được ảnh tĩnh; khi xóa hoặc đổi tên `Zone`, **không được xóa lịch sử `Violation` đã ghi nhận** (giữ nguyên nhãn vùng tại thời điểm vi phạm).

### `FR-03` — Giám sát trực tiếp (Live Monitor)
- **Mô tả:** Hiển thị trạng thái thời gian thực của từng ô đỗ (`EMPTY`/`OCCUPIED`/`UNKNOWN`), tổng số chỗ trống/đã đỗ/không xác định, danh sách cảnh báo đỗ sai đang mở và trạng thái kết nối từng camera (`ONLINE`/`OFFLINE`).
- **Nguồn:** `BR-01`, `BR-02`, `BR-03`, `BR-04`, `BR-05`
- **Luồng chính:** Operator mở màn hình giám sát, xem lớp phủ đa giác trạng thái trên từng camera, bộ đếm chỗ trống cập nhật liên tục sau chống nhiễu và nhận cảnh báo nổi bật khi có `Violation` mới ở trạng thái `OPEN`.
- **Luồng lỗi/ca biên:** Khi camera mất tín hiệu quá ngưỡng (`BR-05`), giao diện hiển thị trạng thái `OFFLINE` trên thẻ camera và chuyển toàn bộ ô thuộc camera đó sang `UNKNOWN` (tách riêng khỏi tổng `EMPTY`); khi bãi chưa cấu hình vùng nào, hiển thị hướng dẫn chuyển sang `Zone Editor`.

### `FR-04` — Quản lý & Tra cứu lịch sử vi phạm
- **Mô tả:** Cho phép Operator và Admin tra cứu danh sách vi phạm đã ghi nhận, lọc theo khoảng thời gian, camera hoặc trạng thái xử lý, xem ảnh bằng chứng đã che mờ và cập nhật trạng thái xác nhận/đóng cảnh báo.
- **Nguồn:** `BR-04`, `BR-06`
- **Luồng chính:** Người dùng chọn bộ lọc (từ ngày–đến ngày, camera, trạng thái), xem danh sách `Violation` gồm thời điểm, vùng cấm, thời lượng đỗ sai; nhấn vào bản ghi để xem `Snapshot` đã che mờ và bấm xác nhận (`ACKNOWLEDGED`) hoặc đóng (`RESOLVED`).
- **Luồng lỗi/ca biên:** Không có vi phạm khớp bộ lọc → hiển thị trạng thái rỗng rõ ràng; ảnh bằng chứng đã hết hạn TTL bị xóa tự động (`BR-06`) → vẫn giữ siêu dữ liệu sự kiện và hiển thị thông báo ảnh đã hết hạn lưu trữ thay vì lỗi vỡ trang.

### `FR-05` — Cung cấp dữ liệu chỗ trống cho ứng dụng bên ngoài
- **Mô tả:** Cung cấp giao diện truy vấn chỉ đọc cho `External Consumer App` để lấy tổng số chỗ trống, số chỗ đã đỗ, số chỗ `UNKNOWN` và trạng thái từng ô theo bãi xe hoặc theo camera.
- **Nguồn:** `BR-03`, `BR-05`
- **Luồng chính:** Ứng dụng bên ngoài gửi yêu cầu truy vấn theo mã bãi hoặc mã camera; hệ thống trả về dữ liệu trạng thái mới nhất kèm dấu thời gian cập nhật (`updated_at`) và chỉ số tin cậy/trạng thái kết nối camera.
- **Luồng lỗi/ca biên:** Truy vấn mã bãi/camera không tồn tại → trả mã lỗi không tìm thấy rõ ràng; khi camera đang `OFFLINE`, dữ liệu trả về bắt buộc ghi nhận các ô tương ứng là `UNKNOWN` (không gộp vào `EMPTY`) để ứng dụng ngoài không dẫn sai tài xế.

### `FR-06` — Theo dõi sức khỏe hệ thống & Tham số vận hành
- **Mô tả:** Cho phép Admin xem tình trạng hoạt động của từng luồng camera (kết nối, tốc độ xử lý FPS, thời điểm nhận khung hình gần nhất, chế độ chạy CPU/GPU) và điều chỉnh các tham số vận hành toàn cục (debounce, grace period, TTL ảnh và giới hạn tốc độ suy luận `worker_max_fps`).
- **Nguồn:** `BR-03`, `BR-04`, `BR-05`, `BR-06`, `BR-07`
- **Luồng chính:** Admin mở mục sức khỏe hệ thống để kiểm tra trạng thái các nguồn video đang chạy, xem cảnh báo suy giảm hiệu năng hoặc mất kết nối, và cập nhật tham số ngưỡng hoặc giới hạn tốc độ suy luận `worker_max_fps` (`null` = tự động theo phần cứng/môi trường, `0` = không giới hạn, hoặc `0.5–30 FPS/camera`, áp dụng nóng ngay không cần khởi động lại) khi cần hiệu chỉnh bãi xe.
- **Luồng lỗi/ca biên:** Nhập tham số ngoài miền hợp lệ (`TTL` ngoài **7–30 ngày**, `debounce < 1 giây`, `grace_period < 0 giây`, ngưỡng `T < 5 giây`, `worker_max_fps` không thuộc `{null, 0} ∪ [0.5, 30.0]`) → từ chối lưu và giữ nguyên giá trị cũ; khi không có GPU khả dụng, hệ thống tự thông báo đang vận hành ở chế độ CPU-only mà không gián đoạn giám sát.

---

## 6. UI Screens Summary

| Màn hình | Mục đích chính | Các trạng thái bắt buộc | Yêu cầu Khả năng tiếp cận (Accessibility) |
| --- | --- | --- | --- |
| **Live Monitor** | Theo dõi trực tiếp bãi xe, số chỗ trống/đã đỗ và cảnh báo vi phạm đang mở | `Loading`, `Empty` (chưa có camera/vùng), `Error` (lỗi kết nối hệ thống), `UNKNOWN` (mất tín hiệu camera) | Không chỉ dựa vào màu sắc: mỗi trạng thái dùng bộ **Màu + Ký hiệu + Nhãn chữ** (vd. Xanh + `✓` + `Trống`, Đỏ + `●` + `Đã đỗ`, Xám + `?` + `Không xác định`, Vàng/Cam + `!` + `Vi phạm`). |
| **Zone Editor** | Vẽ, chỉnh sửa đa giác ô đỗ/vùng cấm và cấu hình ngưỡng `T` trên ảnh camera | `Loading` (tải ảnh tham chiếu), `Empty` (chưa có vùng), `Error` (đa giác lỗi/camera `OFFLINE`), `UNKNOWN` | Hỗ trợ nhãn chữ rõ trên từng vùng, tương phản cao giữa đường viền đa giác và nền ảnh, thông báo lỗi xác thực gắn cạnh trường nhập. |
| **Violations** | Tra cứu lịch sử đỗ sai, xem ảnh bằng chứng đã che mờ và xác nhận/đóng cảnh báo | `Loading`, `Empty` (không có vi phạm), `Error` (lỗi tải/ảnh hết TTL) | Trạng thái xử lý (`Mở`, `Đã xác nhận`, `Đã đóng`) hiển thị bằng nhãn chữ + biểu tượng; ảnh bằng chứng có mô tả thay thế (`alt`). |
| **Camera & System Health** | Quản lý danh sách camera, bật/tắt nguồn và theo dõi sức khỏe xử lý (FPS, kết nối) | `Loading`, `Empty` (chưa khai báo camera), `Error` (lỗi nguồn RTSP/file), `OFFLINE` | Trạng thái camera (`ONLINE`/`OFFLINE`) kèm biểu tượng và chữ rõ ràng; thao tác xóa/tắt có hộp thoại xác nhận. |

---

## 7. Non-Functional Requirements (`NFR-01`–`NFR-08`)

| ID | Nhóm | Phát biểu yêu cầu | Fit Criterion (Chỉ số đo lường) |
| --- | --- | --- | --- |
| `NFR-01` | Độ chính xác AI (Ô đỗ) | Nhận diện chính xác trạng thái `EMPTY`/`OCCUPIED` tách theo hai lát cắt điều kiện ánh sáng | Trên tập đánh giá (`PKLot`/`CNRPark+EXT` + video thực tế): **Ban ngày/bóng râm:** tối thiểu **F1 ≥ 88%** (mục tiêu **≥ 92%**), **`Precision(EMPTY)` tối thiểu ≥ 90%** (mục tiêu **≥ 94%**); **Ban đêm có đèn/đường ướt:** tối thiểu **F1 ≥ 78%** (mục tiêu **≥ 85%**). |
| `NFR-02` | Độ chính xác AI (Đỗ sai) | Phát hiện đúng sự kiện xe đỗ sai trong vùng cấm và đo thời lượng dừng sát thực tế | Trên kịch bản kiểm thử vùng cấm: tối thiểu **Precision ≥ 75%**, **Recall ≥ 80%** (mục tiêu **≥ 85%** cho cả hai); sai số thời lượng dừng tối thiểu **≤ ±10 giây** (mục tiêu **≤ ±5 giây**) so với thời gian thực đo bằng tay. |
| `NFR-03` | Hiệu năng & Độ trễ | Phản ánh kịp thời thay đổi trạng thái ô đỗ lên giao diện vận hành và đầu ra bên ngoài | Độ trễ hiển thị trên `Live Monitor` và dữ liệu truy vấn ngoài sau khi thỏa mãn thời gian debounce (`BR-03`) **≤ 5 giây** ở phân vị P95. |
| `NFR-04` | Hiệu năng phần cứng | Vận hành mượt trên cấu hình mục tiêu, chạy được trên CPU-only và giữ phản hồi API nhanh | Xử lý ổn định tối thiểu **1–2 FPS/camera trên CPU-only** (1–2 camera), tận dụng GPU (RTX 3050 Ti) đạt **≥ 5 FPS/camera**; độ phản hồi API truy vấn/điều khiển cục bộ **P95 ≤ 300 ms** khi 2 camera đang chạy suy luận, không làm treo giao diện. |
| `NFR-05` | Độ tin cậy & Ổn định | Chạy liên tục trong phiên giám sát dài mà không rò rỉ bộ nhớ hay sập tiến trình | Chạy liên tục **≥ 30 phút** với 1–2 nguồn video: mức sử dụng RAM tăng ròng **< 10%** sau giai đoạn ổn định, **0 lần crash**, tự khôi phục luồng trong **≤ 15 giây** khi nguồn RTSP chập chờn rồi hoạt động lại. |
| `NFR-06` | Bảo mật nội bộ | Hạn chế phơi bày dịch vụ ra mạng ngoài mặc định và bảo vệ thao tác ghi ở mức phiên cục bộ | Dịch vụ mặc định chỉ lắng nghe trên địa chỉ nội bộ cục bộ (`localhost`); không xây dựng hệ thống tài khoản/đăng nhập đa người dùng ở MVP, nhưng **100% thao tác ghi** (sửa camera, sửa vùng, xác nhận/đóng vi phạm) được bảo vệ bằng cơ chế phiên cục bộ chống truy cập trái phép từ nguồn ngoài và bị từ chối khi thiếu phiên hợp lệ. |
| `NFR-07` | Quyền riêng tư dữ liệu | Bảo vệ thông tin cá nhân trên ảnh bằng chứng và không lưu video gốc dài hạn | **100%** `Snapshot` lưu trữ có vùng biển số/khuôn mặt nhìn rõ được che mờ trước khi ghi; **0 tệp video gốc** được lưu tích lũy ngoài bộ đệm tạm; 100% ảnh quá hạn TTL (7–30 ngày) bị xóa tự động trong vòng 24 giờ sau mốc hết hạn. |
| `NFR-08` | Khả năng bảo trì & Truy vết | Mọi quy tắc nghiệp vụ và ngưỡng quan trọng đều cấu hình được mà không sửa mã nguồn | 100% tham số ngưỡng (`T`, debounce, TTL, danh sách vùng) thay đổi được qua cấu hình/giao diện và có log sự kiện tối thiểu cho mọi lần đổi trạng thái camera hoặc lỗi luồng. |

---

## 8. Assumptions & Open Questions

| # | Điểm cần GVHD xác nhận | Gắn nhãn giả định hiện tại | Phương án mặc định nếu không có yêu cầu khác |
| --- | --- | --- | --- |
| 1 | **Phạm vi bãi xe & số lượng camera:** Đồ án chấm trên 1 bãi ô tô hay cần hỗ trợ thêm xe máy / nhiều bãi cùng lúc? | `[ASSUMPTION]` 1 bãi đỗ ô tô có vạch kẻ rõ, 1–2 camera cố định (không PTZ), ≥ 1 vùng cấm. | Giữ phạm vi 1 bãi ô tô, 1–2 góc camera cố định, loại trừ xe máy và ALPR để đảm bảo hoàn thành lõi trong 8–10 tuần. |
| 2 | **Nguồn video & bộ dữ liệu kiểm thử:** Có yêu cầu bắt buộc kết nối camera RTSP thực tế tại buổi bảo vệ hay chấp nhận video tự quay phát giả lập luồng? | `[ASSUMPTION]` Hỗ trợ cả RTSP và video giả lập; dùng `PKLot`/`CNRPark+EXT` để đối chiếu đánh giá. | Triển khai hỗ trợ cả hai nguồn; buổi demo ưu tiên video tự quay phát giả lập luồng ổn định (kèm RTSP thực nếu có mạng/camera tại phòng bảo vệ). |
| 3 | **Điều kiện môi trường & ngưỡng đỗ sai `T`:** Mức mục tiêu ánh sáng/thời tiết và ngưỡng thời gian `T` mặc định cho vùng cấm có phù hợp không? | `[ASSUMPTION]` Ngày, bóng râm, đêm có đèn, đường ướt/mưa nhẹ; `T = 60 giây`, `grace period = 5 giây`. | Giữ mặc định `T = 60 giây` (cho phép cấu hình theo từng vùng) và giới hạn rõ ngoài phạm vi với tối đen không đèn/mưa lớn mờ ống kính. |
| 4 | **Quyền riêng tư & tích hợp ngoài:** Yêu cầu mức độ che mờ ảnh bằng chứng, thời hạn TTL và định dạng chia sẻ dữ liệu cho ứng dụng bên ngoài như thế nào? | `[ASSUMPTION]` Che mờ biển số/khuôn mặt trên `Snapshot`, TTL 7–30 ngày; chỉ mở truy vấn chỉ đọc chỗ trống cho ứng dụng ngoài. | Áp dụng che mờ mặc định trên ảnh vi phạm, TTL mặc định 14 ngày (cấu hình được 7–30 ngày) và cung cấp đầu ra chỉ đọc trạng thái chỗ trống (`FR-05`). |
