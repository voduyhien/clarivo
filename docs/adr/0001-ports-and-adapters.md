# ADR-0001: Kiến trúc Ports & Adapters, ép ranh giới bằng import-linter

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
Phần mềm điều khiển nhiều thiết bị (Tesira, MXA920, DVS), có toán DSP phức tạp, cần kiểm thử
không phụ thuộc phần cứng và có thể hỗ trợ DSP khác trong tương lai.

## Quyết định
- Lớp: `domain → dsp → model → ports → application → adapters/api → bootstrap` (xem CLAUDE.md §2).
- Use case chỉ phụ thuộc vào `ports` (Python `Protocol`).
- Lắp ráp adapter cụ thể duy nhất ở `bootstrap.py` (composition root), tiêm qua constructor.
- `import-linter` chạy trong CI; vi phạm ranh giới = CI đỏ.

## Hệ quả
- Kiểm thử toàn bộ quy trình bằng bộ giả lập.
- Thêm Q-SYS/Symetrix = viết adapter mới, không sửa lõi.
- Tốn thêm một ít code interface — chấp nhận.

## Phương án đã cân nhắc
- Kiến trúc phân lớp đơn giản không ép ranh giới — dễ bị code "rò" qua lớp khi phát triển nhanh với AI.
