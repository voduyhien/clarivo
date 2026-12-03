# ADR-0006: Tesira dùng file thiết kế theo template với instance tag cố định

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
TTP không tạo/xoá block được; chỉ get/set thuộc tính block đã có.

## Quyết định
- Định nghĩa template trong `docs/spec/tesira-template.md`, có phiên bản (`CL_TEMPLATE_V1`).
- Bước ② kiểm tra đủ instance tag/kênh trước khi cho đo.
- Mọi chuỗi lệnh TTP nằm trong một module bảng lệnh của adapter `tesira_ttp`.

## Hệ quả
Kỹ sư phải dựng file Tesira đúng template (có hướng dẫn); đổi đổi lại, phần mềm điều khiển ổn định.
