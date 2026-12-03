# Phase 7 — Ồn khán giả và loa giả người nói

**Mục tiêu:** dự đoán và đo khả năng nghe rõ trong điều kiện phòng có người.
**Tag:** `v0.7-intelligibility`
**Phụ thuộc:** Phase 3, 5 (UI 6 cho phần hiển thị).

## Anh tự làm trước
- Chọn/chế loa giả người nói; đo đáp tuyến của nó.

## 7.1 — Mô hình ồn khán giả
```
/task 7.1
model/occupant_noise.py: mỗi ghế có người là một nguồn ồn (phổ theo kịch bản: im lặng / lớp học / ồn, cấu hình được);
mức tại mỗi ghế = trường trực tiếp + trường vang (từ RT60 đo, cập nhật hấp thụ của người);
ồn lọt vào từng coverage area → đi qua ma trận voice lift → ra loa → tới ghế. Test với cấu hình có nghiệm giải tích.
```

## 7.2 — Bản đồ STI có ồn
```
/task 7.2
Kết hợp IR đo (người nói→ghế, cả đường trực tiếp và đường qua voice lift) với ồn mô phỏng → STI gián tiếp tại từng ghế,
có và không có voice lift. Cảnh báo ghế mà voice lift làm SNR kém đi.
```

## 7.3 — Loa giả: hiệu chuẩn và EQ
```
/task 7.3
Use case CalibrateTalkerSimulator: M23 cách 1 m trục chính, chỉnh mức về 60 dBA (chọn được mức giọng khác),
đo đáp tuyến và tính EQ bù về phổ giọng nói chuẩn.
```

## 7.4 — Đo xác nhận
```
/task 7.4
Use case ValidateWithTalker: với từng vị trí người nói, đo tại các ghế khi tắt/bật voice lift: lift thật, IR, STIPA;
phân tích Haas (thời điểm và mức tiếng trực tiếp so với tiếng loa); so với dự đoán Phase 3 và 7.2, chỉ ra chỗ lệch.
```

## Cổng nghiệm thu
- [ ] Đo thật trong ít nhất 1 phòng: STI đo vs dự đoán lệch ≤ 0.05; lift đo vs dự đoán ≤ 2 dB
- [ ] Kiểm tra Haas phát hiện đúng một cấu hình delay sai được cài cố ý
- [ ] `/gate 7` kết luận ĐẠT
