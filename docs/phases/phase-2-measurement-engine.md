# Phase 2 — Engine đo lường và bộ giả lập

**Mục tiêu:** engine đo chuẩn công nghiệp, chạy trọn quy trình ③–⑥ trên phòng ảo trong CI và trên bàn thử thật.
**Tag:** `v0.2-engine` · **Phụ thuộc:** Phase 1 đạt.

## Anh tự làm trước
- ≥ 5 IR WAV thật + kết quả REW (T30, EDT, C50, STI) đặt ở `engine/tests/data/reference/`.

## 2.1 — Phân tích IR (ISO 3382) và phổ
```
/task 2.1
dsp/: lọc octave và 1/3 octave (IEC 61260 class 1), Schroeder + bù nhiễu Lundeby, EDT/T20/T30, C50/C80/D50, INR;
làm mượt phân số octave, pha, group delay; hiệu chuẩn dBFS→dB SPL gắn với preamp gain; trọng số A/C.
IR tổng hợp có RT biết trước: sai số T30 < 2 %. CLI `clarivo-analyze <wav>`. Integration test khớp REW:
T30/EDT ±5 %, C50 ±0.5 dB. Lệch thì phân tích nguyên nhân, không nới dung sai.
```

## 2.2 — STI (IEC 60268-16:2020)
```
/task 2.2
dsp/sti.py: phương pháp gián tiếp từ IR + phổ mức tiếng nói + phổ nhiễu (MTF 7 băng × 14 tần số điều chế, masking,
ngưỡng nghe, trọng số); sinh và phân tích tín hiệu STIPA. Docstring trích điều khoản từng bước; chỗ chưa chắc ghi rõ
để anh Hiển đối chiếu. Test: không vang không ồn → ≈ 1; SNR rất thấp → ≈ 0; IR hàm mũ khớp MTF giải tích; khớp REW ±0.02.
```

## 2.3 — Ports và SafetyGuard
```
/task 2.3
ports/: AudioIO, DspController (level/delay điểm giao, PEQ, lọc, level/mute, router đo, snapshot/restore, kiểm tra template),
MicArrayController (đọc lobe, chế độ đo), Clock, ProjectRepository (khai báo). Kiểu trao đổi là value object, không dict tự do.
application/SafetyGuard: giới hạn mức, ramp, E-STOP, dò hồi tiếp; mọi đường phát âm đi qua nó. Test đầy đủ.
```

## 2.4 — Phòng ảo và thiết bị giả
```
/task 2.4
adapters/sim/: VirtualRoom (pyroomacoustics image-source, hấp thụ theo octave) sinh đủ bốn ma trận D, M, S, H từ domain Room;
lobe = điểm thu có hướng tại vị trí MXA920 (ghi rõ giả định); zone = tổng các loa; có nền ồn; mô phỏng vòng kín miền thời gian
để giả lập ring-out. FakeTesira và FakeMXA920: server TCP nói đúng các lệnh VERIFIED trong device-protocols.md.
Test: RT60 khớp Eyring; trễ khớp khoảng cách/c; ring-out mô phỏng khớp biên dự đoán ±1 dB trên 5 phòng ảo.
```

## 2.5 — Adapter thật
```
/task 2.5
adapters/audio_dvs (từ spike 1.3, viết lại sạch), adapters/tesira_ttp, adapters/shure_mxa: bảng lệnh tập trung, hàng đợi,
timeout, kết nối lại. Contract test dùng chung cho bản giả và bản thật (bản thật đánh dấu @hardware).
```

## 2.6 — Use case đo
```
/task 2.6
application/: RunLineCheck (từng loa), MeasureFeedbackPaths (H, lặp lại, ngân sách bất định), MeasureAtSeat (S + D tại một điểm,
mọi zone và mọi vị trí loa giả đang đặt), MeasureTalkerToLobes (M), CalibrateTalkerSimulator (60 dBA @ 1 m + EQ về phổ giọng chuẩn),
SelectMeasurementPoints (tập điểm tối thiểu, ADR-0011) và SelectTalkerPositions (điểm đại diện của TalkerArea và của từng nhóm người nói theo lobe, ADR-0015). Kết quả lưu qua repository trong bộ nhớ.
Integration test: phòng ảo 12 × 9 × 3.2 m, 2 MXA920 × 6 lobe, 8 loa / 4 zone — line check bắt được loa đảo cực và sai kênh cài cố ý;
bốn ma trận đo lại khớp phòng ảo.
```

## Cổng nghiệm thu
- [ ] Khớp REW trên ≥ 5 IR thật; coverage dsp ≥ 90 %
- [ ] Chạy 2.6 trên bàn thử thật ra bốn ma trận hợp lý (anh Hiển xem đồ thị)
- [ ] Contract test xanh cho thiết bị giả và thật
- [ ] `/gate 2` kết luận ĐẠT
