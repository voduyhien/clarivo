# ADR-0003: Ứng dụng desktop local-first: Tauri 2 + React/TypeScript + engine Python

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
Cần I/O âm thanh nhiều kênh (DVS), socket TCP thô tới Tesira/MXA920, chạy offline ở công trình.
Tesira Software chỉ chạy Windows → khách hàng chủ yếu dùng Windows; nhà phát triển dùng Mac.

## Quyết định
- Engine Python (numpy/scipy, sounddevice) chạy như **sidecar** cục bộ.
- UI React + TypeScript; vỏ desktop **Tauri 2**; build cho macOS và Windows.
- Giao tiếp UI ↔ engine: **WebSocket JSON-RPC** + luồng sự kiện tiến trình.
- Cùng giao diện mở được từ **iPad qua LAN** (có mã ghép nối) cho người cầm mic đo.

## Hệ quả
- Phép đo dạng sweep không cần real-time cứng → Python đủ nhanh.
- Đóng gói sidecar (PyInstaller) + ký số cần làm cẩn thận ở giai đoạn 8.
- Có thể chuyển phần lõi DSP sang Rust sau nếu cần.

## Phương án đã cân nhắc
- Web thuần — không truy cập được DVS và TCP thô.
- Native macOS (Swift) — mất thị trường Windows.
- Electron — gói nặng hơn nhiều.
