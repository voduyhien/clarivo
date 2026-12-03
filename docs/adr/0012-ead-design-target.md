# ADR-0012: Mục tiêu thiết kế là EAD, hai mức an toàn, băng giọng nói

- Trạng thái: Đã chấp nhận. Sửa đổi 2026-12-03 theo rà soát 0.1 (quyết định B11, B12, B13 trong
  `docs/decisions/2026-12-03-review-0.1.md`). Sửa đổi 2026-12-03 lần 2: mức tham chiếu tại EAD tính trên ma trận
  chuẩn hoá theo loa giả (quyết định Q1 trong `docs/decisions/2026-12-03-glossary-q1-q3.md`).
- Ngày: 2026-12-03

## Bối cảnh
"Lift +6 dB ở hàng cuối" là mục tiêu thô. Lý thuyết tăng âm dùng NAG/PAG và EAD (equivalent acoustic
distance); Biamp cũng yêu cầu tính PAG/NAG trước khi làm mix-minus. Voice lift tốt là thứ người nghe
không nhận ra.

## Quyết định
- Mục tiêu: mọi ghế nghe mọi vị trí người nói như ở khoảng cách ≤ EAD (mặc định 2,5 m).
  Lift cần tại ghế = mức năng lượng sớm (0–50 ms, băng giọng nói) tại EAD trừ mức đo được trong `D̂` (D chuẩn hoá theo loa giả).
  Ghế trong EAD → không cấp (mix-minus sinh ra từ số đo).
- **Mức tham chiếu tại EAD** (B11, chuẩn hoá theo quyết định Q1 trong `docs/decisions/2026-12-03-glossary-q1-q3.md`): trường tự do, ngoại suy từ
  đáp ứng trực tiếp 1 m của loa giả (`talker_reference_1m`, R). Trên ma trận chuẩn hoá `D̂ = D / R`, mức 1 m là 0 dB, nên
  `L_ref(b) = −20·log10(EAD / 1 m)` dB (EAD 2,5 m → −8 dB). Mức tại ghế = năng lượng 0–50 ms theo băng của IR `D̂`
  (khi chưa có lift) hoặc `T̂` (khi có). Không cần hiệu chuẩn tuyệt đối; dB SPL chỉ dùng cho STI và báo cáo.
  Lý do: xác định, không phụ thuộc phòng, đúng định nghĩa NAG cổ điển, không cần thêm phép đo. Phản xạ sớm có ích tại ghế
  được tính cho ghế (phòng tốt thì cần ít lift hơn). Nếu có điểm đo D gần EAD thì hiển thị để đối chiếu, không dùng làm mục tiêu.
- Trần lift +10 dB; precedence: tiếng loa trễ 5–30 ms sau trực tiếp, không vượt quá 10 dB → delay từng điểm giao.
- **Precedence với một delay cho mỗi cặp (lobe, zone)** (B12). Với mỗi (người nói p, zone k), tập **ghế được phục vụ** = ghế cần lift từ p
  và mức đóng góp của zone k nằm trong 10 dB so với đóng góp tăng âm mạnh nhất tại ghế đó.
  Δ(ghế) = thời điểm tiếng zone k tới − thời điểm tiếng trực tiếp tới (lấy từ IR đo: D, M, S, cộng độ trễ G).
  - Ràng buộc **cứng**: min Δ trên tập ghế được phục vụ ≥ 5 ms (loa không bao giờ tới trước).
    Delay điểm giao = max(0, 5 ms − Δ_min khi delay = 0).
  - Ràng buộc **mềm**: Δ ≤ 30 ms. Ghế vượt được báo cáo, không ép; với ghế đó quy tắc mức (tiếng loa không lớn hơn trực tiếp
    quá 10 dB) là thứ bảo vệ.
  - Nhiều người nói dùng chung một lobe: lấy Δ_min trên tất cả các vị trí đại diện của lobe đó.
  - Độ trễ nền (MXA920 + Dante + Tesira) đo ở Phase 1; nếu riêng nó đã làm Δ > 30 ms ở ghế gần thì đó là giới hạn phần cứng,
    hiện cảnh báo.
- Băng voice lift: HPF 125 Hz, LPF 8 kHz mặc định.
- Hai mức an toàn: **Ổn định** (biên ≥ 6 dB khi mọi lobe mở) và **Trong suốt** (regeneration ≤ 3 dB vận hành).
- **"Trạng thái vận hành"** (B13): cho tới khi chốt `CL_Gate` (Phase 1), vận hành = mọi lobe mở; mức Trong suốt = regeneration ≤ 3 dB
  với mọi lobe mở. Nếu sau Phase 1 dùng gate: vận hành = trường hợp xấu nhất trên các tập con tới `NOM_MAX` nhóm người nói cùng mở
  (mặc định 2), lobe còn lại suy giảm theo off-attenuation; khi đó viết ADR mới.
- Khi mục tiêu không khả thi, solver trả phương án tốt nhất + lý do + gợi ý vật lý; không âm thầm hạ chuẩn.

## Hệ quả
Báo cáo nói bằng ngôn ngữ khách hiểu: "ngồi cuối phòng nghe như cách người nói 2,5 m".
