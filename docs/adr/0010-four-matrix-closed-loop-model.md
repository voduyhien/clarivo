# ADR-0010: Mô hình bốn ma trận và đáp ứng vòng kín

- Trạng thái: Đã chấp nhận (mở rộng ADR-0005)
- Ngày: 2026-12-03

## Bối cảnh
ADR-0005 chỉ dự đoán biên hồi tiếp. Để voice lift "xuất sắc" cần dự đoán cả thứ người nghe nhận được:
độ lift, màu âm, định vị, độ rõ. Tất cả suy ra được từ một mô hình tuyến tính duy nhất.

## Quyết định
- Đo bốn ma trận hàm truyền phức: D (người nói→ghế), M (người nói→lobe), S (zone→ghế), H (zone→lobe).
- G: ma trận DSP lobe→zone (gain, delay điểm giao, lọc băng, EQ, mức).
- Vòng hở L = H·G. Vòng kín tại ghế: T = D + S·G·(I − H·G)⁻¹·M.
- Biên ổn định(f) = −20·log10 ρ(L(f)) (chỉ dùng độ lớn trị riêng → bền vững với thay đổi pha).
- Regeneration(f) = 20·log10 ‖(I − L(f))⁻¹‖₂ → chỉ số nhuộm màu.
- Lift, precedence, STI tính từ T (IR vòng kín) so với D.
- Loa giả người nói trở thành **nguồn đo chính** (đo D và M), không chỉ để kiểm chứng.
- Tính ổn định trên H **không làm mượt**, cửa sổ IR ≥ 2 × RT60; ngân sách bất định lấy từ các lần đo lặp.

## Hệ quả
- Một mô hình, mọi chỉ số; what-if tức thời trên UI (đổi một điểm giao → thấy ngay biên, lift, STI).
- Thêm bước đo với loa giả (bước ⑥) — đổi lại dự đoán lift không còn dựa vào hình học.
- Giả định tuyến tính, bất biến thời gian → phụ thuộc ADR-0009 và cổng Phase 1.
