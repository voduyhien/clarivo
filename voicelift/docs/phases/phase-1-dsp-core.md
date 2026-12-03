# Phase 1 — Lõi DSP

**Mục tiêu:** bộ xử lý tín hiệu đo lường chính xác, kiểm chứng được bằng tín hiệu tổng hợp và đối chiếu REW.
**Tag:** `v0.1-dsp`
**Phụ thuộc:** Phase 0.

## Anh tự làm trước
- Chuẩn bị ≥ 5 file IR WAV thật (từ REW/Smaart, các phòng khác nhau) + kết quả T30/EDT/C50/STI mà REW tính,
  để trong `engine/tests/data/reference/` (thư mục này được commit; không chứa thông tin khách hàng).
- Nếu có, bản tiêu chuẩn IEC 60268-16:2020 và ISO 3382-1/2 để đối chiếu khi review.

## 1.1 — Tín hiệu kích thích
```
/task 1.1
Trong dsp/signals.py: exponential sine sweep theo Farina (2000) với fade in/out, inverse filter
có bù biên độ; pink noise (seed); tham số qua dataclass SweepSpec(f_start_hz, f_end_hz,
duration_s, fs_hz, fade_s, level_dbfs). Test: tần số tức thời đúng theo thời gian,
sweep * inverse ≈ xung Dirac (đỉnh, mức sidelobe có ngưỡng biện giải), pink noise có độ dốc −3 dB/octave ±0.5 dB.
```

## 1.2 — Deconvolution và đo hai kênh
```
/task 1.2
Trong dsp/deconvolution.py: tính IR từ bản ghi + kích thích (phương pháp Farina) và từ cặp
mic/loopback (hàm truyền H = Y/X có regularization, ADR-0002). Tách các bậc méo hài.
Ước lượng độ trễ (cross-correlation có nội suy sub-sample). Test: chập một IR tổng hợp đã biết
với sweep, cộng nhiễu, khôi phục IR (sai số có ngưỡng); trễ giả lập 123.4 mẫu được ước lượng đúng ±0.1 mẫu;
loopback bù được trễ DVS giả lập.
```

## 1.3 — Phân tích IR (ISO 3382)
```
/task 1.3
Trong dsp/ir_analysis.py: lọc octave/1/3 octave (IEC 61260 class 1, zero-phase khi hợp lý),
tích phân ngược Schroeder, bù nhiễu Lundeby, EDT, T20, T30, C50, C80, D50, mức nền nhiễu, INR.
Test với IR tổng hợp có RT đã biết theo từng band (nhiễu trắng × e^{-6.9 t / RT}): sai số T30 < 2 %.
Tạo CLI `voicelift-analyze <file.wav>` in bảng kết quả theo octave để anh so với REW.
```

## 1.4 — Hàm truyền, làm mượt, hiệu chuẩn
```
/task 1.4
Trong dsp/spectrum.py: FFT có cửa sổ, làm mượt 1/1, 1/3, 1/6, 1/12, 1/24 octave; pha, group delay;
RTA (trung bình theo thời gian). Trong dsp/calibration.py: hệ số dBFS→dB SPL từ bản ghi máy hiệu chuẩn
94 dB @ 1 kHz, gắn với giá trị preamp gain; trọng số A/C. Test với tín hiệu biết trước.
```

## 1.5 — STI theo IEC 60268-16:2020
```
/task 1.5
Trong dsp/sti.py: (a) phương pháp gián tiếp từ IR: MTF theo 7 band × 14 tần số điều chế, hiệu chỉnh
theo mức tín hiệu và nhiễu nền (input: phổ mức tiếng nói, phổ mức nhiễu theo octave), auditory masking,
ngưỡng nghe tuyệt đối, trọng số α/β; (b) phương pháp trực tiếp STIPA từ bản ghi tín hiệu STIPA
(và hàm sinh tín hiệu STIPA). Docstring trích điều khoản của tiêu chuẩn cho từng bước.
Test: phòng lý tưởng không vang không ồn → STI ≈ 1; SNR rất thấp → STI → 0; IR hàm mũ với RT đã biết
so với công thức giải tích của MTF; kết quả STIPA và gián tiếp nhất quán trên cùng IR mô phỏng.
Ghi rõ mọi chỗ chưa chắc về tiêu chuẩn để anh Hiển đối chiếu.
```

## 1.6 — Đối chiếu dữ liệu thật
```
/task 1.6
Viết integration test đọc các IR trong tests/data/reference/, so kết quả với giá trị REW kèm theo.
Dung sai đề xuất: T30/EDT ±5 % (hoặc ±0.02 s nếu RT ngắn), C50 ±0.5 dB, STI ±0.02.
Nếu lệch, phân tích nguyên nhân (lọc, điểm bắt đầu IR, bù nhiễu) và báo cáo, đừng nới dung sai.
```

## Cổng nghiệm thu
- [ ] Toàn bộ test tổng hợp xanh; coverage dsp ≥ 90 %
- [ ] Khớp REW trên ≥ 5 IR thật theo dung sai ở 1.6
- [ ] Anh Hiển chạy `voicelift-analyze` trên vài file của mình và thấy hợp lý
- [ ] `/gate 1` kết luận ĐẠT
