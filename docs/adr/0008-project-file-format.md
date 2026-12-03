# ADR-0008: File dự án dạng gói: SQLite + WAV + snapshot

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Quyết định
- Dự án là thư mục `<tên>.clarivo/` gồm `project.sqlite`, `ir/*.wav` (float32), `snapshots/*.json`,
  `reports/`. Xuất/nhập dạng `.clarivo.zip` để gửi/lưu hồ sơ.
- Schema có version + migration; không bao giờ phá file cũ.
- Tự động lưu; undo/redo ở lớp application (command pattern).
- Measurement lưu hash hình học + hash cấu hình Tesira để phát hiện số liệu cần đo lại.

## Hệ quả
Dễ sao lưu, dễ đọc lại IR bằng công cụ khác (REW, Smaart) để đối chiếu.
