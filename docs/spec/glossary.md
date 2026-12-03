# Thuật ngữ Việt–Anh (glossary)

Nguồn: `00-overview.md` §3–4, ADR-0009 … ADR-0013 và quyết định `docs/decisions/2026-12-03-glossary-q1-q3.md`.
Bản ngắn nằm ở `CLAUDE.md` §11.
Mỗi mục gồm: định nghĩa, đơn vị, tên dùng trong code.

Ruff bật bộ luật đặt tên `N`, nên biến và tham số Python phải viết thường. Vì vậy trong code các ma trận
**không** đặt tên bằng một chữ hoa (`D`, `H` …) mà dùng tên mô tả `nguồn_to_đích`. Ký hiệu một chữ chỉ dùng
trong tài liệu, công thức, docstring và giao diện.

Các tên đánh dấu *(đề xuất)* chưa có trong code. Chúng sẽ được chốt khi viết `model/` (Phase 1–2).

## Quy ước chung cho ma trận (ADR-0010)

- **Hàng = đích, cột = nguồn.** Mỗi ma trận là hàm của tần số.
- Trong code, mảng có dạng `NDArray[np.complex128]`, kích thước `(n_tần_số, số_hàng, số_cột)`, trục tần số đứng đầu.
- Mảng luôn đi kèm `freqs_hz` (CLAUDE.md §4).
- Biến đổi thuận dùng `numpy.fft.rfft`, nhân e^(−j2πft): độ trễ dương làm pha giảm dần theo tần số.
- Tính ổn định và regeneration thì **không làm mượt**; làm mượt chỉ để hiển thị.
- Kiểu dữ liệu *(đề xuất)*: `TransferMatrix`, gồm `freqs_hz`, `values`, `row_ids` và `column_ids`.
  - `row_ids`/`column_ids` là id domain: `SeatId`, `TalkerPositionId`, `LobeId`, `ZoneId`.
  - Nhờ đó không bao giờ phải đoán hàng nào là ghế nào.

| Ký hiệu | Kích thước | Tên code *(đề xuất)* |
|---|---|---|
| D | ghế × người nói | `talker_to_seat` |
| M | lobe × người nói | `talker_to_lobe` |
| S | ghế × zone | `zone_to_seat` |
| H | lobe × zone | `zone_to_lobe` |
| G | zone × lobe | `lobe_to_zone` |
| L_z = G·H | zone × zone (K × K) | `open_loop_zone` |
| L_l = H·G | lobe × lobe | `open_loop_lobe` |
| T | ghế × người nói | `closed_loop` |

## Chuẩn hoá theo loa giả và hiệu chuẩn (quyết định Q1)

- **Lưu trữ:** mọi ma trận đo (D, M, S, H) và T đều lưu dạng **tỉ số FS/FS không thứ nguyên**. **Không** lưu Pa/FS.
- **Tham chiếu loa giả ở 1 m — R** · *talker reference at 1 m*
  - Là đáp ứng **trực tiếp** của loa giả, đo bằng M23 cách 1 m trên trục.
  - IR được cắt cửa sổ thời gian để bỏ phản xạ phòng.
  - Đơn vị: FS/FS, đo qua `CL_MeasIn`. Là hàm của tần số, một bản cho mỗi loa giả.
  - Code *(đề xuất)*: `talker_reference_1m`.
- **Ma trận chuẩn hoá:** `D̂ = D / R`, `M̂ = M / R`, chia từng cột (người nói), từng tần số.
  - Thay vào công thức vòng kín: `T̂ = D̂ + S·(I − G·H)⁻¹·G·M̂ = T / R`.
  - Code *(đề xuất)*: `normalized_talker_to_seat`, `normalized_talker_to_lobe`.
- **Dùng ở đâu:**
  - EAD, lift cần, lift thiết kế và lift đo được tính trên ma trận chuẩn hoá, **không cần hiệu chuẩn tuyệt đối**.
  - Trên trục, cách 1 m, `D̂` ứng với 0 dB, nên mức tham chiếu tại EAD là `−20·log10(EAD / 1 m)` dB.
  - **dB SPL tuyệt đối chỉ dùng cho STI và báo cáo.**
- **Hiệu chuẩn:**
  - Lưu **riêng** và **có phiên bản**. Code *(đề xuất)*: `Calibration`, `CalibrationId`.
  - Mỗi `Measurement` ghi preamp gain của `CL_MeasIn` lúc đo và id bản hiệu chuẩn. Code *(đề xuất)*: `meas_in_gain_db`, `calibration_id`.
  - **Không bao giờ nhân sẵn hệ số hiệu chuẩn vào số liệu lưu.**
- **Preamp gain:** mọi phép đo kết thúc ở M23 (D, S và T đo ở bước ⑧) phải cùng preamp gain `CL_MeasIn` với phép đo R,
  hoặc được bù về gain của R: `× 10^((g_R − g_đo) / 20)`. Ví dụ: `D̂ = (D / R) · 10^((g_R − g_D) / 20)`.
- **Phép chia cho R:**
  - Trước khi chia, bỏ độ trễ thuần của R (độ trễ hệ thống + 1 m truyền âm), để trục thời gian của IR chuẩn hoá không bị dời.
  - Chỉ chia trong băng voice lift 125 Hz – 8 kHz và có điều chuẩn, vì loa giả ≤ 100 mm phát yếu ngoài dải đó.
    Ngưỡng điều chuẩn TO VERIFY, chốt ở Phase 1.
- **Một R cho mỗi loa giả và mỗi mức phát.** Mỗi phép đo D/M ghi id của R đã dùng. Code *(đề xuất)*: `talker_reference_id`.

---

## Bốn ma trận đo và ma trận DSP

### D — người nói → ghế · *talker-to-seat (direct) transfer*
- **Định nghĩa:** hàm truyền âm học từ loa giả đặt tại vị trí người nói tới M23 tại ghế. Đo khi ma trận voice lift **mute**.
  Đây là tiếng tự nhiên, chưa có trợ giúp.
- **Đơn vị:** phức, không thứ nguyên (FS/FS). Là tỉ số tín hiệu thu trên tín hiệu kích thích, tham chiếu loopback.
  Dạng chuẩn hoá `D̂ = D / R` dùng cho EAD và lift (xem phần "Chuẩn hoá theo loa giả").
- **Code:** `talker_to_seat` *(đề xuất)*, dạng chuẩn hoá `normalized_talker_to_seat` *(đề xuất)*.
  Hàng là `SeatId` hoặc `MeasurementPointId`, cột là `TalkerPositionId`.

### M — người nói → lobe · *talker-to-lobe transfer*
- **Định nghĩa:** hàm truyền từ loa giả tại vị trí người nói tới output Dante của từng lobe MXA920. Cho biết mic bắt người nói tốt tới đâu.
  Kết thúc tại output Dante của MXA920 (B17).
- **Đơn vị:** phức, không thứ nguyên (FS/FS, tham chiếu loopback). Dạng chuẩn hoá `M̂ = M / R`.
- **Code:** `talker_to_lobe` *(đề xuất)*, dạng chuẩn hoá `normalized_talker_to_lobe` *(đề xuất)*.
  Hàng là `LobeId`, cột là `TalkerPositionId`.

### S — zone → ghế · *zone-to-seat transfer*
- **Định nghĩa:** hàm truyền từ điểm kích thích `CL_ZoneSum` của một zone tới M23 tại ghế. Gồm mọi thứ sau `CL_ZoneSum`:
  SpkPEQ, SpkLevel, ampli, loa và phòng (B17). Đo theo zone, cả zone phát cùng lúc (ADR-0011).
- **Đơn vị:** phức, không thứ nguyên (FS/FS).
- **Code:** `zone_to_seat` *(đề xuất)*. Hàng là `SeatId`, cột là `ZoneId`.

### H — zone → lobe · *zone-to-lobe (feedback-path) transfer*
- **Định nghĩa:** hàm truyền từ `CL_ZoneSum` của một zone tới output Dante của từng lobe. Đây là **đường hồi tiếp**.
  Đo khi vòng hở, không cần người di chuyển. Đo lặp ≥ 2 lần để có ngân sách bất định.
  Cửa sổ IR ≥ 2 × RT60, không làm mượt.
- **Đơn vị:** phức, không thứ nguyên (FS/FS).
- **Code:** `zone_to_lobe` *(đề xuất)*. Hàng là `LobeId`, cột là `ZoneId`.

### G — ma trận DSP lobe → zone · *DSP matrix (lobe-to-zone)*
- **Định nghĩa:** mọi thứ trong Tesira, từ input lobe tới `CL_ZoneSum`:
  - InGain, InFilter, Gate (nếu dùng);
  - Matrix (level + delay mỗi điểm giao);
  - Master, ZonePEQ, Limiter (= 1, B16), ZoneLevel;
  - độ trễ nhận Dante và độ trễ xử lý của Tesira.

  G **được tính** từ thông số DSP đọc lại qua TTP, không đo âm học. Phase 1 kiểm một lần bằng đường thử điện.
- **Đơn vị:** phức, không thứ nguyên (FS/FS). Biên độ thường nhập/hiển thị bằng dB; delay bằng ms (`_ms`).
- **Code:** `lobe_to_zone` *(đề xuất)*. Hàng là `ZoneId`, cột là `LobeId`.
  Thông số điểm giao dùng hậu tố đơn vị: `level_db`, `delay_ms`.

---

## Ma trận suy ra

### L — ma trận vòng hở · *open-loop matrix*
- **Định nghĩa:**
  - Phía zone: `L_z(f) = G(f)·H(f)`, kích thước K × K.
  - Phía lobe: `L_l = H·G`.
  - Hai ma trận có cùng trị riêng khác 0, nên biên ổn định như nhau. **Luôn tính trên `L_z`** vì nhỏ hơn.
- **Đơn vị:** phức, không thứ nguyên.
- **Code:** `open_loop_zone`, `open_loop_lobe` *(đề xuất)*. Hàm *(đề xuất)*: `model.open_loop(lobe_to_zone, zone_to_lobe)`.

### T — đáp ứng vòng kín tại ghế · *closed-loop response*
- **Định nghĩa:** thứ người nghe nhận được khi voice lift chạy:
  `T(f) = D + S·(I − G·H)⁻¹·G·M`, tương đương `D + S·G·(I − H·G)⁻¹·M` theo đồng nhất thức push-through.
  Lift, precedence, STI và EAD đạt được đều tính từ T (IR vòng kín) so với D.
- **Đơn vị:** như D: phức, không thứ nguyên. Dạng chuẩn hoá là `T̂ = T / R`.
  Chỉ đổi sang dB SPL tuyệt đối khi tính STI và làm báo cáo.
- **Code:** `closed_loop` *(đề xuất)*. Kích thước và id giống D.

---

## Chỉ số và mục tiêu

### Biên ổn định · *stability margin / feedback margin*
- **Định nghĩa:** `−20·log10 ρ(L_z(f))`, với ρ là bán kính phổ (|trị riêng| lớn nhất). Chỉ dùng độ lớn, không dùng pha.
  Mức an toàn **Ổn định**: biên ≥ 6 dB ở mọi tần số khi **mọi lobe cùng mở**.
- **Đơn vị:** dB (theo tần số).
- **Code:** `stability_margin_db` *(đề xuất)*.

### Regeneration · độ nhuộm màu · *regeneration (coloration)*
- **Định nghĩa:** `20·log10 σ_max((I − G·H)⁻¹)`, chuẩn 2, phía zone. Là mức khuếch đại xấu nhất mà vòng lặp cộng thêm vào tín hiệu cấp cho loa.
  Nó gây tiếng "ù/vang kim loại" trước khi rít thật.
  - Báo cáo kèm `−20·log10(1 − ρ)` để tham khảo.
  - Mức an toàn **Trong suốt**: regeneration ≤ 3 dB ở trạng thái vận hành, tức mọi lobe mở cho tới khi chốt `CL_Gate`, B13.
- **Đơn vị:** dB (theo tần số).
- **Code:** `regeneration_db` *(đề xuất)*; giá trị tham khảo là `regeneration_from_radius_db` *(đề xuất)*.

### EAD — khoảng cách âm học tương đương · *equivalent acoustic distance*
- **Định nghĩa:** mỗi ghế phải nghe mỗi người nói to như thể chỉ cách người nói **EAD**. Mặc định 2,5 m, chỉnh được.
  - Mức tham chiếu là trường tự do, ngoại suy từ mức 1 m của loa giả, theo từng băng octave (B11).
    - Trên ma trận chuẩn hoá (Q1), mức 1 m là 0 dB, nên `L_ref(b) = −20·log10(EAD / 1 m)` dB. EAD 2,5 m cho −8 dB.
    - Mức này giống nhau ở mọi băng và không cần hiệu chuẩn tuyệt đối.
  - Ghế đã ở trong EAD của người nói thì không cấp tiếng. Mix-minus vì thế được suy ra từ số đo.
- **Đơn vị:** EAD tính bằng m (`Length`); `L_ref` tính bằng dB, tương đối so với mức 1 m của loa giả.
- **Code:** `ead: Length` *(đề xuất)*, hằng số `DEFAULT_EAD = Length.from_m(2.5)` *(đề xuất)*;
  mức tham chiếu `reference_level_db` *(đề xuất)*.

### Bốn đại lượng lift (quyết định Q2)

- **Trên giao diện** dùng bốn tên: Lift cần, Lift tối đa, Lift thiết kế, Lift đo được.
- **NAG/PAG** chỉ xuất hiện trong tooltip và trong phần thuật ngữ của báo cáo.
- **Cách tính chung:** lift tính trên ma trận chuẩn hoá (Q1).
  - Mức tại ghế là năng lượng sớm 0–50 ms của IR, theo từng băng.
  - Kết quả tính cho từng (ghế, người nói, băng).

| Giao diện | Thuật ngữ cổ điển | Code | Nguồn |
|---|---|---|---|
| Lift cần | NAG | `needed_lift_db` | `L_ref(b) − L_D̂(b)` |
| Lift tối đa | PAG (còn gọi PBG, GBF) | `potential_lift_db` | giới hạn trên của riêng một cặp (người nói, ghế), đã trừ biên an toàn |
| Lift thiết kế | — | `designed_lift_db` | `L_T̂(b) − L_D̂(b)`, dự đoán từ mô hình với G do solver chọn |
| Lift đo được | — | `measured_lift_db` | mức T đo (voice lift bật) trừ mức D đo (tắt), cùng ghế, cùng người nói |

### Lift cần · NAG · *needed acoustic gain*
- **Định nghĩa cổ điển:** `NAG = 20·log10(D0 / EAD)`, với D0 là khoảng cách người nói → người nghe.
- **Trong Clarivo:** tính từ số đo: `lift cần = L_ref(b) − L_D̂(b)`.
  - `L_D̂` là mức năng lượng sớm 0–50 ms của IR `D̂` tại ghế.
  - Kết quả âm thì ghế không cần lift.
  - Trần lift là +10 dB.
- **Đơn vị:** dB.
- **Code:** `needed_lift_db` *(đề xuất)*.

### Lift tối đa · PAG (còn gọi PBG, GBF) · *potential acoustic gain / gain before feedback*
- **Định nghĩa cổ điển** (một mic, một loa):
  `PAG = 20·log10((D0·D1) / (Ds·D2)) − 10·log10(NOM) − FSM` (Davis & Davis).
  - D1: mic → loa; Ds: người nói → mic; D2: loa → người nghe.
  - NOM: số mic đang mở.
  - FSM: biên ổn định mong muốn.
- **Trong Clarivo** (nhiều lobe, nhiều zone): không dùng công thức khoảng cách.
  - Lift tối đa của một cặp (người nói, ghế) là **giới hạn trên khi xét riêng cặp đó**.
  - Nó đã trừ biên an toàn và được tính từ số đo D, M, S, H.
- **Hệ đủ khả năng hay không** do kết quả solver giải **đồng thời mọi ghế** quyết định.
  Không so PAG ≥ NAG từng ghế, vì một G phải phục vụ mọi ghế cùng lúc.
- **Tooltip** ghi rõ: lift tối đa đã trừ biên an toàn và được tính từ số đo.
- **Đơn vị:** dB.
- **Code:** `potential_lift_db` *(đề xuất)*.

### Lift thiết kế · *designed lift*
- **Định nghĩa:** lift dự đoán tại ghế với ma trận G do solver chọn: `L_T̂(b) − L_D̂(b)`.
- **Đơn vị:** dB.
- **Code:** `designed_lift_db` *(đề xuất)*.

### Lift đo được · *measured lift*
- **Định nghĩa:** lift đo ở bước ⑧ sau khi áp G.
  - Lấy mức năng lượng sớm của T đo khi voice lift bật, trừ mức của D đo khi voice lift tắt, cùng ghế và cùng vị trí người nói.
  - So với lift thiết kế để kiểm chứng mô hình.
- **Đơn vị:** dB.
- **Code:** `measured_lift_db` *(đề xuất)*.

---

## Thiết bị và cách chia

### Lobe · búp thu · *lobe*
- **Định nghĩa:** một búp thu cố định của MXA920 ở chế độ **Steerable Coverage**. Mỗi lobe là một kênh Dante và một input của ma trận (ADR-0009).
  - Mỗi MXA920 có tối đa 8 lobe; cả hệ thống tối đa 80 lobe (B14).
  - Trên các kênh voice lift, AGC, giảm nhiễu, AEC và automix nội bộ đều tắt (xác minh ở Phase 1).
  - Vòng phủ trên mặt bằng là hình nón, chỉ dùng để gán nhóm người nói. Mức thu thật lấy từ M.
- **Đơn vị:** góc mở toàn phần tính bằng độ (`beam_width_deg`); điểm ngắm là `Point2D` cộng cao độ so với sàn (m).
- **Code:** `Lobe`, `LobeId` (`domain/devices.py`); `MicArray.lobes`; `MXA920_MAX_LOBES = 8`; `ChannelMap` (lobe → Tesira input).

### Zone · vùng loa · *speaker zone*
- **Định nghĩa:** nhóm loa được cấp bởi **một** output của ma trận voice lift. Mọi loa trong zone nhận cùng tín hiệu.
  - Một zone gồm một hoặc nhiều kênh output Tesira; một kênh output có thể cấp nhiều loa, vd line 70/100 V (B18).
  - S và H đo theo zone, không theo từng loa (ADR-0011).
  - Số zone K từ 2 đến 16; cần ít nhất 2 zone mới có mix-minus.
- **Đơn vị:** — (số đếm).
- **Code:** `SpeakerZone`, `ZoneId`, `OutputChannel` (`domain/channels.py`); `MIN_ZONES`, `MAX_ZONES` (`domain/limits.py`).

---

## Thuật ngữ liên quan (tham khảo nhanh)

| Tiếng Việt | English | Code |
|---|---|---|
| Ghế (vai trò NGHE / NÓI VÀ NGHE) | seat (LISTEN / SPEAK_AND_LISTEN) | `Seat`, `SeatRole` |
| Vị trí người nói | talker position | `TalkerPosition` |
| Khu vực người nói | talker area | `TalkerArea` |
| Loa giả người nói | talker simulator | *(Phase 1)* |
| Mức giọng (NHỎ / BÌNH THƯỜNG / TO / RẤT TO) | vocal effort | `VocalEffort` (TO VERIFY) |
| Điểm đo | measurement point | `MeasurementPoint` |
| Mix-minus | mix-minus | — (sinh ra từ G) |
| Tham chiếu loa giả ở 1 m | talker reference at 1 m | `talker_reference_1m` *(đề xuất)* |
| Bản hiệu chuẩn | calibration | `Calibration` *(đề xuất)* |
| Hiệu ứng ưu tiên / Haas | precedence (Haas) effect | *(Phase 2–3)* |
| Bán kính phổ | spectral radius | `spectral_radius` *(đề xuất)* |
| Giá trị suy biến lớn nhất | largest singular value | `largest_singular_value` *(đề xuất)* |
