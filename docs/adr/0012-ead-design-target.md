# ADR-0012: Mục tiêu thiết kế là EAD, hai mức an toàn, băng giọng nói

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
"Lift +6 dB ở hàng cuối" là mục tiêu thô. Lý thuyết tăng âm dùng NAG/PAG và EAD (equivalent acoustic
distance); Biamp cũng yêu cầu tính PAG/NAG trước khi làm mix-minus. Voice lift tốt là thứ người nghe
không nhận ra.

## Quyết định
- Mục tiêu: mọi ghế nghe mọi vị trí người nói như ở khoảng cách ≤ EAD (mặc định 2,5 m).
  Lift cần tại ghế = mức năng lượng sớm (0–50 ms, băng giọng nói) tại EAD trừ mức đo được trong D.
  Ghế trong EAD → không cấp (mix-minus sinh ra từ số đo).
- Trần lift +10 dB; precedence: tiếng loa trễ 5–30 ms sau trực tiếp, không vượt quá 10 dB → delay từng điểm giao.
- Băng voice lift: HPF 125 Hz, LPF 8 kHz mặc định.
- Hai mức an toàn: **Ổn định** (biên ≥ 6 dB khi mọi lobe mở) và **Trong suốt** (regeneration ≤ 3 dB vận hành).
- Khi mục tiêu không khả thi, solver trả phương án tốt nhất + lý do + gợi ý vật lý; không âm thầm hạ chuẩn.

## Hệ quả
Báo cáo nói bằng ngôn ngữ khách hiểu: "ngồi cuối phòng nghe như cách người nói 2,5 m".
