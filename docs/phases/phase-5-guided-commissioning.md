# Phase 5 — Quy trình commissioning trọn vẹn tại phòng thật

**Mục tiêu:** một kỹ sư, một iPad, một phòng thật: đi hết ① → ⑧ không cần mở công cụ khác.
**Tag:** `v0.5-commissioning` · **Phụ thuộc:** Phase 4.

## 5.1 — Wizard đo ④ ⑤ ⑥
```
/task 5.1
UI các bước đo: ④ H tự động (tiến trình, heatmap ghép âm zone–lobe, cảnh báo lobe đang nhìn vào loa);
⑤⑥ theo điểm: phần mềm sắp thứ tự điểm để đi ít nhất, tại mỗi điểm đo mọi zone và mọi vị trí loa giả; kiểm tra chất lượng
từng phép đo (SNR, méo, clip, tiếng động lạ → yêu cầu đo lại); biểu đồ IR, biên độ/pha, RT60. Số liệu cũ bị đánh dấu cần đo lại hiện rõ.
```

## 5.2 — Chế độ iPad
```
/task 5.2
Giao diện tablet qua LAN: ghép nối PIN/QR, mặt bằng với điểm kế tiếp nhấp nháy, nút Đo lớn, đạt/chưa đạt, E-STOP.
Mất kết nối giữa chừng → engine dừng an toàn, nối lại tiếp tục đúng điểm.
```

## 5.3 — Kiểm chứng ⑧
```
/task 5.3
ValidateDesign: đo T thật tại các điểm (loa giả phát, voice lift bật/tắt) → lift, EAD, precedence đo được; STIPA trực tiếp;
RingOutVerify có bảo vệ (tăng 0.5 dB/bước, dò đỉnh, tự lùi). Màn hình so sánh dự đoán – đo cho từng chỉ số, tô đỏ chỗ vượt dung sai
và gợi ý nguyên nhân (phòng thay đổi → đo lại H; loa giả lệch hướng; …).
```

## 5.4 — Chạy thử ở phòng thật
```
/task 5.4
Hỗ trợ anh Hiển commissioning một phòng thật (≥ 2 MXA920, ≥ 4 zone). Ghi lại mọi vướng mắc về thao tác và thời gian từng bước
vào docs/field/field-test-1.md; chuyển thành danh sách sửa có ưu tiên và xử lý các mục ưu tiên cao.
```

## Cổng nghiệm thu
- [ ] Một phòng thật hoàn thành ① → ⑧ trong một buổi, bởi một người
- [ ] Sai lệch dự đoán – đo: biên ≤ 2 dB, lift ≤ 2 dB, STI ≤ 0,05
- [ ] Không có lần hồi tiếp ngoài ý muốn nào trong suốt quá trình
- [ ] `/gate 5` kết luận ĐẠT
