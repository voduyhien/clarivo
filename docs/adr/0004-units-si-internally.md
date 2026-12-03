# ADR-0004: Lưu nội bộ theo SI (mét), hiển thị m hoặc ft-in

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Quyết định
- Value object `Length` lưu mét (float64); tạo từ `Length.from_m`, `Length.from_ft`, `Length.from_ft_in`.
- Chỉ đổi đơn vị ở lớp hiển thị/nhập liệu. Không bao giờ lưu giá trị feet.
- Các đại lượng khác dùng hậu tố đơn vị trong tên (`_ms`, `_db`, `_hz`…).

## Hệ quả
Đổi qua lại nhiều lần không cộng dồn sai số; tính toán âm học luôn dùng SI.
