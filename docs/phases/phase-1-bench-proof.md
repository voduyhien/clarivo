# Phase 1 — Chứng minh trên bàn thử ⚠️ (cổng đi / dừng)

**Mục tiêu:** trả lời sớm nhất, rẻ nhất câu hỏi quyết định cả sản phẩm: *mô hình vòng hở L_z = G·H có dự đoán đúng
ngưỡng hồi tiếp của MXA920 + Tesira thật không?* Chưa cần giao diện, chưa cần kiến trúc đầy đủ.
**Tag:** `v0.1-bench-proof` · **Phụ thuộc:** Phase 0 · **ADR:** 0009, 0010, 0013, 0016

## Anh tự làm trước
- Bàn thử: 1 Tesira, 1 MXA920 (**Steerable Coverage**, 4–8 lobe), 4–8 loa chia ≥ 2 zone, M23 vào analog input,
  1 loa nhỏ làm loa giả, PC có DVS. Phòng càng giống phòng thật càng tốt.
- File Tesira tối giản theo `docs/spec/tesira-template.md` (Matrix Mixer with Delay, router đo, loopback).
- Tra tài liệu chính thức, điền các lệnh cần dùng vào `docs/spec/device-protocols.md` và đổi sang VERIFIED.
- Viết `docs/bench/bench-setup.md`: sơ đồ, khoảng cách, model loa, ảnh.
- Loa giả người nói: loa một driver ≤ 100 mm, đặt đúng cao độ miệng, quay theo `facing` (quyết định B15).

## 1.0 — SafetyGuard tối thiểu (code thật, có test, nằm trong src/) — làm trước 1.3
```
/task 1.0
Trong application/: SafetyGuard tối thiểu, logic thuần, đồng bộ (ADR-0016, quyết định A1):
- Giới hạn mức: mức phát tối đa theo từng đường ra (dBFS), gồm trần riêng cho loa giả người nói (sweep mặc định 75 dBA @ 1 m,
  quyết định B15); vượt trần → từ chối, không tự hạ. Giới hạn là hằng số có tên; giá trị chốt với anh Hiển trong plan.
- Ramp: mọi thay đổi gain > 3 dB được tách thành chuỗi bước có ramp; hàm trả kế hoạch ramp, không tự phát âm.
- E-STOP: `trip()` an toàn luồng (`threading.Event`), `is_tripped()`; sau khi trip chỉ mở lại bằng thao tác reset rõ ràng.
Không dùng ports, không I/O. Test trước (unit + property): không bao giờ có bước > 3 dB; mọi mức trả ra ≤ trần;
trip từ luồng khác được thấy ngay ở lần kiểm kế tiếp. Coverage application ≥ 90 %.
Phase 2.3 mở rộng (dò hồi tiếp, tích hợp ports). Mọi script phát âm trong spike/ phải dùng SafetyGuard này.
```

## 1.1 — DSP tối thiểu (code thật, có test, nằm trong src/)
```
/task 1.1
Trong dsp/: exponential sine sweep + inverse filter (Farina 2000), deconvolution, hàm truyền hai kênh
mic/loopback có regularization, ước lượng trễ sub-sample. TDD với tín hiệu tổng hợp có đáp án biết trước
(IR tổng hợp chập sweep + nhiễu → khôi phục; trễ 123.4 mẫu → ±0.1 mẫu). Chỉ những gì Phase 1 cần.
```

## 1.2 — Toán vòng hở tối thiểu (code thật, có test)
```
/task 1.2
Trong model/: dựng G(f) từ gain + delay điểm giao (+ độ trễ chung của Tesira/Dante); quy ước ma trận theo CLAUDE.md §1
(hàng = đích, cột = nguồn; G là zone × lobe, H là lobe × zone). L_z = G·H (K × K); biên ổn định theo tần số = −20·log10 ρ(L_z);
tần số nguy hiểm nhất; regeneration = 20·log10 σ_max((I − G·H)⁻¹), kèm −20·log10(1 − ρ) để tham khảo.
Test thêm: ρ(G·H) = ρ(H·G). Test: 1×1 khớp vòng đơn; ma trận hạng 1 có nghiệm giải tích;
bất biến khi hoán vị kênh; đổi delay không đổi biên của hệ 1×1 nhưng đổi được biên của hệ nhiều kênh.
```

## 1.3 — Script đo trên bàn (spike/, không cần kiến trúc)
```
/task 1.3
Trong spike/ (được import clarivo.*; mọi lần phát đi qua SafetyGuard của 1.0, hỏi trước khi phát, kiểm cờ E-STOP ở mỗi block
và phát im lặng khi đã trip; có phím E-STOP gọi trip()): script dùng sounddevice mở DVS, phát sweep qua router đo tới từng zone, thu đồng thời mọi lobe +
loopback (lobe thu trực tiếp từ Dante của MXA920 vào DVS; mỗi lô ≤ 62 lobe vì lobe + loopback + M23 ≤ 64 kênh), lưu IR (WAV float32) và H(f) (npz). Tesira và MXA920 điều khiển bằng tay hoặc bằng vài lệnh TTP đã VERIFIED.
In báo cáo: trễ hệ thống, SNR từng kênh, độ lặp lại giữa 3 lần đo liên tiếp (dB, theo 1/3 octave và băng hẹp).
Đo thêm đường thử điện của G (quyết định B17): kích thích DVS → `CL_GTestIn` (thay một kênh lobe) → nhánh voice lift → `CL_ZoneSum_<k>`
→ `CL_GTestTap` → DVS, so với loopback: ra độ trễ nhận Dante + xử lý Tesira (hằng số), và kiểm một lần rằng G tính từ thông số
đọc qua TTP khớp G đo bằng đường điện.
```

## 1.4 — Khảo sát MXA920
```
/task 1.4
Kịch bản đo (anh Hiển thao tác, script ghi số liệu): H với AGC/NR/automix của MXA920 bật vs tắt; H khi có người
đi lại; H khi cửa mở/đóng; H ở 2 mức phát cách nhau 10 dB (kiểm tra tuyến tính). Kết luận viết vào
docs/bench/mxa920-findings.md: cấu hình nào cho H lặp lại ≤ 0.5 dB (200 Hz–8 kHz), ngân sách bất định nên lấy bao nhiêu dB.
```

## 1.5 — Dự đoán so với ring-out thật
```
/task 1.5
Script: với 3 cấu hình G khác nhau (gain đều; mix-minus thủ công; mix-minus + delay), tính biên dự đoán và tần số
nguy hiểm. Sau đó ring-out thật: bật ma trận, tăng CL_Master 0.5 dB/bước có ramp, dò đỉnh phổ đang lớn dần trên kênh
M23 và các lobe, dừng và lùi ngay khi phát hiện; ghi mức ngưỡng và tần số. Lặp lại với mọi lobe mở và với từng tập con.
Xuất docs/bench/validation-<ngày>.md (bảng + PNG). Nếu lệch > 2 dB: phân tích nguyên nhân, không chỉnh số cho khớp.
```

## 1.6 — Thử vòng kín tại ghế (nếu 1.5 đạt)
```
/task 1.6
Đo D, M (loa giả), S tại 3–4 điểm ghế; dự đoán T = D + S·(I − G·H)⁻¹·G·M; bật voice lift và đo T thật.
So sánh mức theo 1/3 octave và IR (thời điểm, mức các lần tới). Báo cáo sai lệch.
So nhanh loa giả với người thật nói tại cùng vị trí (quyết định B15): ghi chênh lệch D và M như bất định đã biết của loa giả.
```

## Cổng nghiệm thu (QUYẾT ĐỊNH ĐI TIẾP)
- [ ] H lặp lại ≤ 0,5 dB ở cấu hình MXA920 đã chọn; cấu hình đó ghi vào ADR-0009
- [ ] **Ngưỡng hồi tiếp: dự đoán lệch thực tế ≤ 2 dB, đúng tần số (±1/12 octave), ở cả 3 cấu hình**
- [ ] Vòng kín tại ghế: mức 1/3 octave lệch ≤ 2 dB trong 250 Hz–4 kHz
- [ ] Đã chốt: tên attribute delay điểm giao, tài nguyên DSP, có dùng `CL_Gate` hay không, độ trễ tổng
- [ ] Đã đo độ trễ nền MXA920 + Dante + Tesira và độ trễ trong G (đường thử điện `CL_GTestIn` → `CL_GTestTap`); G tính khớp G đo (B17)
- [ ] Đã xác minh Tesira cho mở thêm một kết nối TTP riêng cho an toàn song song với kết nối lệnh thường (ADR-0016)
- [ ] SafetyGuard 1.0 được mọi script phát âm trong spike/ sử dụng
- [ ] Không đạt → viết ADR phân tích và đổi hướng trước khi làm Phase 2
- [ ] `/gate 1` kết luận ĐẠT
