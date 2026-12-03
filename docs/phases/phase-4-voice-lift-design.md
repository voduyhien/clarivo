# Phase 4 — Lõi thiết kế voice lift

**Mục tiêu:** phần làm nên sản phẩm: từ bốn ma trận ra ma trận G tối ưu theo EAD, có giải thích, có what-if tức thời.
**Tag:** `v0.4-design` · **Phụ thuộc:** Phase 2, 3 · **ADR:** 0010, 0012

## 4.1 — Mô hình vòng kín đầy đủ
```
/task 4.1
model/system.py: SystemModel(D, M, S, H) + G(gain, delay điểm giao, lọc băng, PEQ biquad, mức zone) →
L_z = G·H, biên ổn định(f) = −20·log10 ρ(L_z), regeneration(f) = 20·log10 σ_max((I − G·H)⁻¹),
T = D + S·(I − G·H)⁻¹·G·M (quy ước ma trận CLAUDE.md §1), IR vòng kín tại ghế. G gồm cả độ trễ Tesira/Dante đo ở Phase 1; limiter = 1. Từ T và D: lift năng lượng sớm theo băng,
EAD đạt được, chỉ số precedence (thời điểm và mức tiếng loa so với trực tiếp), STI gián tiếp có nhiễu.
Biên theo tập con lobe mở (mọi lobe mở; từng lobe; tập do gating). Ngân sách bất định từ các lần đo lặp.
Test trên phòng ảo: T dự đoán khớp mô phỏng miền thời gian vòng kín.
```

## 4.2 — Solver
```
/task 4.2
model/solver.py theo ADR-0012. Vào: SystemModel, mục tiêu EAD, mức an toàn (ổn định/trong suốt), trần lift, băng voice lift.
Ra: G + lời giải thích có cấu trúc. Cách giải theo tầng, xác định (deterministic):
(1) delay từng điểm giao để thoả precedence (ADR-0012, quyết định B12). Với mỗi (người nói p, zone k): tập ghế được phục vụ = ghế cần lift
    từ p và có đóng góp của zone k trong 10 dB so với đóng góp tăng âm mạnh nhất tại ghế đó. Δ(ghế) = thời điểm tiếng zone k tới −
    thời điểm tiếng trực tiếp tới (từ IR đo D, M, S, cộng độ trễ G).
    - Cứng: min Δ trên tập ghế được phục vụ ≥ 5 ms. Delay điểm giao = max(0, 5 ms − Δ_min khi delay = 0).
    - Mềm: Δ ≤ 30 ms; ghế vượt được báo cáo, không ép (quy tắc mức "không lớn hơn trực tiếp quá 10 dB" bảo vệ ghế đó).
    - Nhiều người nói chung một lobe: Δ_min lấy trên mọi vị trí đại diện của lobe đó.
    - Độ trễ nền riêng nó đã làm Δ > 30 ms ở ghế gần → cảnh báo giới hạn phần cứng;
(2) gain điểm giao: tối thiểu hoá thiếu hụt EAD trên mọi cặp (người nói, ghế) với ràng buộc biên và regeneration (scipy.optimize),
    ưu tiên nghiệm thưa (điểm giao không cần thì tắt hẳn);
(3) nếu một đỉnh hẹp chặn biên → đề xuất notch trên zone liên quan, giới hạn số notch;
(4) nếu không khả thi → phương án tốt nhất + cặp zone–lobe gây giới hạn + gợi ý vật lý.
Property test: nghiệm luôn thoả ràng buộc; tăng EAD mục tiêu không bao giờ làm biên xấu đi.
```

## 4.3 — Áp xuống DSP
```
/task 4.3
ComputeDesign, ApplyDesign (snapshot trước, mute → đặt delay/gain → ramp mở qua SafetyGuard, đọc lại xác minh), RevertDesign.
Integration test trọn vòng trên phòng ảo: đo → thiết kế → áp → ring-out mô phỏng khớp dự đoán.
```

## 4.4 — Màn hình Thiết kế
```
/task 4.4
UI theo ui-design.md: bảng ma trận G (lobe × zone) tô màu theo gain, ô hiện gain + delay, sửa tay được; đồ thị biên và regeneration
theo tần số có vạch mục tiêu; heatmap trên mặt bằng chọn được: EAD đạt được, lift, STI, precedence — theo từng vị trí người nói;
bảng "vì sao" từ solver; so sánh hai phương án cạnh nhau. What-if: kéo một gain → mọi chỉ số cập nhật < 200 ms (tính trong engine,
gửi qua API). Nút Áp có xác nhận.
```

## Cổng nghiệm thu
- [ ] 5 phòng ảo: solver đạt mục tiêu khi khả thi, báo đúng lý do khi không
- [ ] Trên bàn thử: áp thiết kế, ring-out thật khớp dự đoán ≤ 2 dB, không cần sửa tay
- [ ] Anh Hiển nghe thử: tự nhiên, không nhận ra loa, không "ù" (đây là tiêu chí của tai, ghi nhận xét vào gate)
- [ ] `/gate 4` kết luận ĐẠT
