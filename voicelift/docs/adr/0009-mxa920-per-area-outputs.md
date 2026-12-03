# ADR-0009: Dùng output riêng từng coverage area của MXA920; cố định xử lý khi đo

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Quyết định
- Voice lift lấy **output riêng từng coverage area**, không lấy automix output.
- Khi đo ma trận loa→mic: tắt/cố định automix gating, NLP, AGC; khoá vị trí lobe.
- Tham chiếu AEC của MXA920 **không chứa** tín hiệu voice lift tại chỗ.
- N = 10 × 8 = 80 kênh > 64 kênh DVS → đo theo lô hoặc chỉ các coverage đang dùng.

## Hệ quả
H(f) đo được ổn định và lặp lại được; cần kiểm tra số kênh Dante của model Tesira dự kiến.
