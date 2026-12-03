# ADR-0011: Đo S và H theo zone, không theo từng loa

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
Ma trận voice lift điều khiển zone, mọi loa trong zone nhận cùng tín hiệu. Đo từng loa tại từng ghế
(40 loa × 30 điểm) là quá chậm và không cần cho mô hình.

## Quyết định
- S và H đo với cả zone phát cùng lúc (K ≤ ~16 lần sweep cho H; K lần tại mỗi điểm ghế cho S).
- Từng loa riêng lẻ chỉ đo ở line check (kênh, phân cực, mức, loa hỏng) và khi cần EQ riêng.
- Điểm ghế: phần mềm chọn tập **tối thiểu** đại diện (xa nhất/gần nhất mỗi zone, biên giữa hai zone,
  gần lobe), nội suy cho các ghế còn lại; kỹ sư thêm bớt được.
- Giai đoạn sau có thể dùng sweep xen kẽ (MESM) để rút ngắn thời gian — chưa làm ở v1.

## Hệ quả
Thời gian đo tại hiện trường giảm khoảng một bậc; kênh DVS cần ít hơn.
Đổi cách chia zone → S và H của zone đó phải đo lại (StalenessTracker xử lý).
