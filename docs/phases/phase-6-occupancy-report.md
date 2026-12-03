# Phase 6 — Ồn khán giả và báo cáo nghiệm thu

**Mục tiêu:** trả lời "khi phòng đầy người thì sao?" và xuất hồ sơ nghiệm thu đưa được cho khách.
**Tag:** `v0.6-report` · **Phụ thuộc:** Phase 5.

## 6.1 — Mô hình ồn khán giả
```
/task 6.1
model/occupant_noise.py: mỗi ghế có người là một nguồn ồn (phổ và mức theo kịch bản: yên lặng / lớp học / ồn; chỉnh được).
Mức tại ghế = trường trực tiếp + trường vang (RT60 đo, cộng hấp thụ của người). Ồn lọt vào từng lobe (ước lượng từ M và hình học)
→ qua G vòng kín → ra zone → tới ghế. Kết hợp với T để ra STI theo ghế, có và không có voice lift.
Cảnh báo ghế mà voice lift làm SNR kém đi; đề xuất ngưỡng gate. Test với cấu hình có nghiệm giải tích.
```

## 6.2 — Kịch bản và heatmap
```
/task 6.2
UI: chọn số người và kịch bản ồn; heatmap STI/SNR có – không voice lift; tóm tắt "x % ghế đạt STI ≥ 0,60".
Tuỳ chọn kiểm chứng: phát babble không tương quan từ 2–3 loa nhỏ, đo lại, so với mô hình.
```

## 6.3 — Báo cáo
```
/task 6.3
Báo cáo PDF (HTML → PDF), tiếng Việt và tiếng Anh, có logo công ty kỹ sư: dự án, mặt bằng, thiết bị, điều kiện đo, RT60 và nền ồn,
ma trận G đã áp, biên và regeneration (dự đoán – đo), bản đồ EAD/lift/STI theo vị trí người nói và kịch bản khán giả, kết quả precedence,
bảng đạt/chưa đạt theo tiêu chí, chữ ký. Câu kết luận bằng ngôn ngữ khách hiểu. Test snapshot cho template.
```

## Cổng nghiệm thu
- [ ] STI đo trong phòng có người (hoặc babble) lệch mô hình ≤ 0,05
- [ ] Anh Hiển duyệt mẫu báo cáo để gửi khách
- [ ] `/gate 6` kết luận ĐẠT
