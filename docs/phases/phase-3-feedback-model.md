# Phase 3 — Mô hình hồi tiếp và solver

**Mục tiêu:** đo ma trận loa→mic, tính biên hồi tiếp nhiều kênh, tìm cấu hình mix-minus tối ưu — kiểm chứng trên phòng ảo.
**Tag:** `v0.3-model`
**Phụ thuộc:** Phase 2.

## 3.1 — Đo ma trận H(f)
```
/task 3.1
Use case MeasureSpeakerToMic: freeze xử lý MXA920 (ADR-0009), sweep từng loa, thu đồng thời mọi coverage
(chia lô nếu > 64 kênh), dựng tensor H[f, coverage, speaker] (complex). Lưu kèm metadata.
Hàm phân tích: mức ghép âm từng cặp theo band, xếp hạng cặp nguy hiểm.
```

## 3.2 — Biên hồi tiếp
```
/task 3.2
Trong model/feedback.py (thuần numpy, ADR-0005): dựng G(f) từ ma trận gain, delay zone, PEQ (đáp ứng biquad),
level loa; L(f) = G(f)·H(f) (chú ý thứ tự chiều); trị riêng theo từng bin; biên(f) = −20 log10 max|λ|;
biên hệ thống và tần số nguy hiểm nhất. Test: hệ 1×1 khớp công thức vòng đơn; ma trận đường chéo = max các vòng
đơn; ma trận hạng 1 có nghiệm giải tích; bất biến khi hoán vị kênh.
```

## 3.3 — Mô phỏng ring-out vòng kín
```
/task 3.3
Trong adapters/sim/virtual_room/: mô phỏng miền thời gian vòng kín (xử lý theo block, có trễ DSP)
loa→coverage→Tesira giả→loa. Tăng master từng bước tới khi mất ổn định (năng lượng tăng không giới hạn ở một tần số).
Test: ngưỡng ring-out mô phỏng khớp biên dự đoán 3.2 trong ±1 dB cho ≥ 5 cấu hình phòng ảo khác nhau.
```

## 3.4 — Solver mix-minus
```
/task 3.4
Trong model/solver.py: input = layout, H(f), IR loa→ghế, mục tiêu (lift dB tại ghế, biên tối thiểu,
STI mục tiêu tuỳ chọn), ràng buộc (gain tối đa, cắt hẳn điểm giao khi loa quá gần coverage).
Biến: gain điểm giao coverage→zone; delay zone tính từ hình học (khoảng cách người nói chính→zone/c + offset Haas
cấu hình được); đề xuất notch PEQ khi biên bị giới hạn bởi một đỉnh hẹp.
Dùng scipy.optimize, kết quả xác định (deterministic), có giải thích (vì sao gain này, ràng buộc nào đang chặn).
Test trên phòng ảo: kết quả luôn thoả biên ≥ mục tiêu (property test), lift đạt mục tiêu khi khả thi,
báo rõ khi không khả thi.
```

## 3.5 — Use case ComputeVoiceLiftPlan và ApplyPlan
```
/task 3.5
ComputeVoiceLiftPlan (gọi solver, lưu Plan) và ApplyPlan (snapshot trước, ramp qua SafetyGuard, đẩy xuống
DspController, đọc lại để xác minh). Integration test trọn vòng trên phòng ảo: đo → tính → áp → ring-out mô phỏng.
```

## Cổng nghiệm thu
- [ ] Dự đoán vs ring-out mô phỏng ±1 dB trên ≥ 5 phòng ảo
- [ ] Solver luôn thoả ràng buộc biên (property test)
- [ ] Anh Hiển xem các heatmap/bảng kết quả (xuất PNG từ test) và thấy hợp lý về mặt âm học
- [ ] `/gate 3` kết luận ĐẠT
