# ADR-0010: Mô hình bốn ma trận và đáp ứng vòng kín

- Trạng thái: Đã chấp nhận (mở rộng ADR-0005; thay ADR-0005 ở quy ước ma trận và công thức).
  Sửa đổi 2026-12-03 theo rà soát 0.1 (quyết định A2, B16, B17 trong `docs/decisions/2026-12-03-review-0.1.md`).
- Ngày: 2026-12-03

## Bối cảnh
ADR-0005 chỉ dự đoán biên hồi tiếp. Để voice lift "xuất sắc" cần dự đoán cả thứ người nghe nhận được:
độ lift, màu âm, định vị, độ rõ. Tất cả suy ra được từ một mô hình tuyến tính duy nhất.

## Quyết định
- Đo bốn ma trận hàm truyền phức: D (người nói→ghế), M (người nói→lobe), S (zone→ghế), H (zone→lobe).
- G: ma trận DSP lobe→zone (gain, delay điểm giao, lọc băng, EQ, mức, độ trễ Tesira/Dante).
- **Quy ước**: hàng = đích, cột = nguồn. Kích thước: D (ghế × người nói), M (lobe × người nói), S (ghế × zone),
  H (lobe × zone), G (zone × lobe).
- Vòng hở phía zone: L_z = G·H (K × K). Phía lobe: L_l = H·G. Trị riêng khác 0 giống nhau → biên ổn định như nhau;
  **tính trên L_z** vì nhỏ hơn.
- Vòng kín tại ghế: T = D + S·(I − G·H)⁻¹·G·M (tương đương D + S·G·(I − H·G)⁻¹·M theo đồng nhất thức push-through).
- Biên ổn định(f) = −20·log10 ρ(L_z(f)) (chỉ dùng độ lớn trị riêng → bền vững với thay đổi pha).
- Regeneration(f) = 20·log10 σ_max((I − G·H)⁻¹), chuẩn 2, phía zone: mức khuếch đại xấu nhất mà vòng lặp cộng thêm vào
  tín hiệu cấp cho loa → chỉ số nhuộm màu. Báo cáo kèm −20·log10(1 − ρ) để tham khảo.
- **Ranh giới G / H** (B17): lobe thu trực tiếp từ Dante của MXA920 vào DVS; M và H kết thúc tại output Dante của MXA920.
  Kích thích S và H đưa vào tại `CL_ZoneSum`, nên S và H gồm mọi thứ sau `CL_ZoneSum` (SpkPEQ, SpkLevel, ampli, loa, phòng,
  và mic với H). G gồm mọi thứ trong Tesira từ input lobe tới `CL_ZoneSum`: InGain, InFilter, (Gate), Matrix (level + delay),
  Master, ZonePEQ, Limiter, ZoneLevel, cộng độ trễ nhận Dante và độ trễ xử lý Tesira (hằng số, đo ở Phase 1 bằng đường thử điện).
- G không đo âm học; G được **tính** từ thông số DSP đọc lại qua TTP. Phase 1 kiểm một lần rằng G tính khớp G đo bằng đường điện.
  Một trễ chung cho mọi kênh không đổi biên ổn định nhưng đổi thời điểm tới trong T, nên vẫn phải có trong G.
- **Limiter** (B16): mô hình coi limiter là gain 1 (không tác động ở mức giọng nói); ngưỡng đặt trên mức vận hành lớn nhất dự kiến.
  Khi kiểm chứng, đọc meter giảm gain của limiter; nếu có tác động → cảnh báo "dự đoán tuyến tính không còn đúng".
- Lift, precedence, STI tính từ T (IR vòng kín) so với D.
- Loa giả người nói trở thành **nguồn đo chính** (đo D và M), không chỉ để kiểm chứng.
- Tính ổn định trên H **không làm mượt**, cửa sổ IR ≥ 2 × RT60; ngân sách bất định lấy từ các lần đo lặp.

## Hệ quả
- Một mô hình, mọi chỉ số; what-if tức thời trên UI (đổi một điểm giao → thấy ngay biên, lift, STI).
- Thêm bước đo với loa giả (bước ⑥) — đổi lại dự đoán lift không còn dựa vào hình học.
- Giả định tuyến tính, bất biến thời gian → phụ thuộc ADR-0009 và cổng Phase 1.
