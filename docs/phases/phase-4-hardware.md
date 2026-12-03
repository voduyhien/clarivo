# Phase 4 — Phần cứng thật và thử nghiệm kiểm chứng ⚠️ (cổng quyết định)

**Mục tiêu:** chạy với DVS, Tesira, MXA920 thật trên bàn thử; chứng minh mô hình dự đoán đúng ngoài đời.
**Tag:** `v0.4-bench`
**Phụ thuộc:** Phase 3.

## Anh tự làm trước
- Dựng bàn thử: 1 Tesira, 1–2 MXA920, 4–8 loa, M23 vào analog input, PC có DVS.
- Dựng file Tesira đúng `docs/spec/tesira-template.md` (VL_TEMPLATE_V1).
- Tra tài liệu chính thức Biamp TTP và Shure MXA920 Command Strings, cập nhật cột Trạng thái
  trong `docs/spec/device-protocols.md` (TO VERIFY → VERIFIED, sửa tên attribute nếu khác).
- Ghi lại cấu hình bàn thử vào `docs/bench/bench-setup.md`.

## 4.1 — Adapter DVS
```
/task 4.1
adapters/audio_dvs/: cài AudioIO bằng sounddevice (PortAudio): chọn thiết bị DVS, map kênh, phát/thu đồng bộ,
phát hiện xrun/underflow, kiểm tra sample rate. Dùng loopback để đo độ trễ hệ thống và báo cáo.
Hardware test (@pytest.mark.hardware): loopback qua Tesira, trễ ổn định giữa 10 lần đo (độ lệch ≤ 1 mẫu).
```

## 4.2 — Tesira thật
```
/task 4.2
Chạy contract test của tesira_ttp với Tesira thật (cấu hình địa chỉ qua biến môi trường, không hard-code).
Xử lý đàm phán Telnet, mã hoá, ký tự xuống dòng, phản hồi bất đồng bộ (subscribe). Kiểm tra template thật.
Mọi lệnh dùng phải là VERIFIED trong device-protocols.md; lệnh nào chưa thì dừng lại hỏi anh Hiển.
```

## 4.3 — MXA920 thật
```
/task 4.3
Như 4.2 cho shure_mxa: freeze/restore xử lý, gain, mute. Xác nhận freeze thật sự làm H(f) lặp lại được
(đo 3 lần, độ lệch biên độ ≤ 0.5 dB trong 200 Hz–8 kHz).
```

## 4.4 — Thử nghiệm kiểm chứng mô hình
```
/task 4.4
Viết use case/script BenchValidation: line check → đo H(f) → tính biên dự đoán với 3 cấu hình gain khác nhau →
ring-out có bảo vệ (SafetyGuard, tăng 0.5 dB/bước, dừng ngay khi phát hiện đỉnh phổ tăng) → so sánh.
Xuất báo cáo Markdown + PNG vào docs/bench/validation-<ngày>.md. Hỏi anh trước mỗi lần phát âm lớn.
```

## Cổng nghiệm thu (QUYẾT ĐỊNH TIẾP TỤC)
- [ ] Hardware tests xanh trên bàn thử
- [ ] Contract test xanh với cả thiết bị giả và thật
- [ ] **Sai lệch biên dự đoán so với ring-out thật ≤ 2 dB** ở cả 3 cấu hình
- [ ] Nếu không đạt: viết ADR mới phân tích nguyên nhân và hướng sửa mô hình trước khi đi tiếp
- [ ] `/gate 4` kết luận ĐẠT
