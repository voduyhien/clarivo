# ADR-0004: Lưu nội bộ theo SI (mét), hiển thị m hoặc ft-in

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Quyết định
- Value object `Length` lưu mét (float64); tạo từ `Length.from_m`, `Length.from_ft`, `Length.from_ft_in`.
- Chỉ đổi đơn vị ở lớp hiển thị/nhập liệu. Không bao giờ lưu giá trị feet.
- Các đại lượng khác dùng hậu tố đơn vị trong tên (`_ms`, `_db`, `_hz`…).

## Hệ quả
Đổi qua lại nhiều lần không cộng dồn sai số; tính toán âm học luôn dùng SI.

## Bổ sung 2026-12-03 (task 0.3, anh Hiển chọn)

**Quy ước trục và góc** — dùng thống nhất trong toàn engine; UI tự đổi khi hiển thị.
- Mặt bằng: x sang phải, y lên phía trên bản vẽ, z hướng lên (hệ tay phải).
- Azimuth (hướng ngang, `facing`, hướng loa/lobe) tính từ +x, **ngược chiều kim đồng hồ**, chuẩn hoá về [0°, 360°).
- Elevation dương là ngẩng lên, âm là chúi xuống; −90° là chúi thẳng xuống. Hướng thẳng đứng có azimuth quy ước 0°.
- Kiểu trong code: `Angle`, `Direction3D` (vector đơn vị), `Point3D` (toạ độ là `Length`) — `clarivo/domain/geometry.py`.

**Định dạng hiển thị** — `clarivo/domain/units.py`.
- Metric: `2.50 m`, số chữ số thập phân cấu hình được (0..6, mặc định 2).
- Imperial: feet và **phân số inch**, vd `8' 2-3/8"`. Độ chính xác là mẫu số 1, 2, 4, 8, 16, 32 hoặc 64 (mặc định 1/8),
  phân số rút gọn, làm tròn tới bội gần nhất (nửa thì ra xa số 0), nhớ sang foot (không bao giờ hiện `11' 12"`).
- Giá trị làm tròn thành 0 không hiện dấu trừ.

**Độ chính xác đổi đơn vị** (đo trên 200 000 giá trị trong ±1000 m): khứ hồi m ↔ ft và m ↔ ft-in sai ≤ 1 ulp,
50 vòng liên tiếp không trôi thêm. Property test kiểm giới hạn 2 ulp.
