# ADR-0007: Xây bộ giả lập trước phần cứng thật

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Quyết định
- `VirtualRoom`: sinh IR loa→ghế, loa→coverage area bằng image-source (`pyroomacoustics`),
  có nền ồn, có mô phỏng vòng kín để giả lập ring-out.
- `FakeTesira`: server TCP nói TTP (tập lệnh trong device-protocols.md), lưu trạng thái block.
- `FakeMXA920`: server TCP nói command strings.
- Contract test chạy chung cho bản giả lập và thiết bị thật (Liskov).

## Hệ quả
Toàn bộ quy trình ①–⑨ chạy trong CI không cần phần cứng; đáp án biết trước để kiểm thuật toán.
Mô hình phòng ảo đơn giản hoá (phòng hộp, coverage area xấp xỉ điểm thu có hướng) — không thay thế đo thật.
