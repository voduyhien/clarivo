# Phase 4 — Lõi thiết kế voice lift

**Mục tiêu:** phần làm nên sản phẩm: từ bốn ma trận ra ma trận G tối ưu theo EAD, có giải thích, có what-if tức thời.
**Tag:** `v0.4-design` · **Phụ thuộc:** Phase 2, 3 · **ADR:** 0010, 0012

## 4.1 — Mô hình vòng kín đầy đủ
```
/task 4.1
model/system.py: SystemModel(D, M, S, H) + G(gain, delay điểm giao, lọc băng, PEQ biquad, mức zone) →
L, biên ổn định(f), regeneration(f), T = D + S·G·(I − H·G)⁻¹·M, IR vòng kín tại ghế. Từ T và D: lift năng lượng sớm theo băng,
EAD đạt được, chỉ số precedence (thời điểm và mức tiếng loa so với trực tiếp), STI gián tiếp có nhiễu.
Biên theo tập con lobe mở (mọi lobe mở; từng lobe; tập do gating). Ngân sách bất định từ các lần đo lặp.
Test trên phòng ảo: T dự đoán khớp mô phỏng miền thời gian vòng kín.
```

## 4.2 — Solver
```
/task 4.2
model/solver.py theo ADR-0012. Vào: SystemModel, mục tiêu EAD, mức an toàn (ổn định/trong suốt), trần lift, băng voice lift.
Ra: G + lời giải thích có cấu trúc. Cách giải theo tầng, xác định (deterministic):
(1) delay từng điểm giao từ thời gian tới đo được trong D, M, S để thoả precedence;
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
