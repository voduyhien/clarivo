# ADR-0002: Mic đo M23 cắm thẳng analog input Tesira; một miền đồng hồ Dante

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
Ban đầu dự kiến dùng Scarlett 18i20 Gen4 cho M23. Scarlett có đồng hồ riêng, khác Dante;
trên Windows ASIO thường chỉ cho một driver mỗi process.

## Quyết định
- M23 → analog input Tesira (phantom 48V) → `CL_MeasIn` → Dante → DVS, không qua xử lý.
- Kích thích phát từ DVS vào Tesira; bản sao kích thích quay về DVS qua `CL_LoopbackRef`.
- Mọi phép đo là **đo hai kênh** (mic / loopback) để loại độ trễ DVS + DSP.
- Lobe MXA920 thu **trực tiếp từ Dante của MXA920 vào DVS** (không qua Tesira); M và H kết thúc tại output Dante của MXA920
  (bổ sung theo quyết định B17, `docs/decisions/2026-12-03-review-0.1.md`).
- Ngân sách kênh DVS mỗi lô: số lobe + loopback + M23 ≤ 64 → tối đa 62 lobe một lô.
- Phần mềm trừu tượng hoá "ngõ vào đo" (MeasurementInput) để sau này hỗ trợ adapter Dante analog
  đặt gần điểm đo (hội trường lớn).

## Hệ quả
- Chỉ một thiết bị âm thanh (DVS) trên PC; không trôi đồng hồ.
- Cần cáp XLR dài hoặc adapter Dante cho phòng lớn.
- Hiệu chuẩn mức phụ thuộc preamp gain của Tesira → lưu hệ số theo gain.

## Phương án đã cân nhắc
- Scarlett + DVS hai đồng hồ — sai pha/độ trễ, phức tạp driver.
