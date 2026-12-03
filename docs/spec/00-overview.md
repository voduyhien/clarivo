# Đặc tả tổng quan — Clarivo (bản 2)

> Tài liệu gốc về chức năng. Mọi giai đoạn phát triển đối chiếu với file này.
> Bản 2 thay bản 1: mô hình bốn ma trận, mục tiêu EAD, MXA920 chế độ Steerable Coverage,
> đo theo zone, delay theo từng điểm giao, và thứ tự giai đoạn mới.

## 1. Mục tiêu sản phẩm

Phần mềm desktop (macOS + Windows) giúp kỹ sư AV **đo, thiết kế, áp cấu hình và nghiệm thu**
hệ thống voice lift dùng Shure MXA920 + Biamp Tesira. Điểm khác biệt:

1. **Dự đoán trước khi bật**: biên hồi tiếp, độ nhuộm màu (coloration), độ lift, định vị âm và STI
   được tính từ số đo, rồi mới áp xuống DSP.
2. **Kiểm chứng sau khi bật**: đo lại bằng loa giả người nói và ring-out có bảo vệ; báo cáo ghi cả
   con số dự đoán lẫn con số đo.
3. **Voice lift đúng nghĩa**: người nghe không nhận ra có loa, chỉ thấy người nói "gần hơn".

## 2. Phần cứng mục tiêu

| Thành phần | Phạm vi |
|---|---|
| Microphone | Shure MXA920, N = 1..10, **Steerable Coverage**, tối đa 8 lobe cố định mỗi mic, mỗi lobe một kênh (ADR-0009) |
| DSP | Biamp Tesira, file thiết kế theo template (`tesira-template.md`), **Matrix Mixer with Delay** |
| Loa | M = 4..40, gom thành K zone (mỗi zone một output của ma trận) |
| Mic đo | Earthworks M23 vào analog input của Tesira (ADR-0002) |
| I/O PC | Dante Virtual Soundcard (tối đa 64 kênh; nhiều hơn thì đo theo lô) |
| Loa giả người nói | Loa một driver ≤ 100 mm, có dây từ output Tesira, đặt đúng cao độ miệng và quay theo `facing`; **là nguồn đo chính**. Hiệu chuẩn = độ nhạy (dBA Leq @ 1 m trên trục của sweep Clarivo phát ở 0 dBFS đỉnh, quyết định 1.0-Q2 ngày 2026-12-03) + đáp tuyến. 60 dBA @ 1 m là **mức giọng tham chiếu** (BÌNH THƯỜNG) để tính EAD và STI, không phải mức phát; sweep phát mặc định 75 dBA @ 1 m, có trần trong SafetyGuard (B15) |

## 3. Mô hình hệ thống — bốn ma trận (ADR-0010)

Mọi thứ là hàm truyền phức theo tần số, đo bằng sweep, tham chiếu loopback.

| Ký hiệu | Từ → tới | Đo bằng | Ý nghĩa |
|---|---|---|---|
| **D** | người nói → ghế | loa giả phát, M23 tại ghế, voice lift tắt | tiếng tự nhiên không trợ giúp |
| **M** | người nói → lobe | loa giả phát, thu mọi lobe | mic bắt người nói tốt tới đâu |
| **S** | zone → ghế | sweep từng zone, M23 tại ghế | loa phủ ghế thế nào |
| **H** | zone → lobe | sweep từng zone, thu mọi lobe (không cần người di chuyển) | đường hồi tiếp |

`G` = ma trận DSP lobe → zone (gain + delay từng điểm giao, EQ, lọc băng, mức zone, độ trễ Tesira/Dante).

**Quy ước** (A2): hàng = đích, cột = nguồn. D (ghế × người nói), M (lobe × người nói), S (ghế × zone), H (lobe × zone),
G (zone × lobe).

**Ranh giới G / H** (B17): lobe thu trực tiếp từ Dante của MXA920 vào DVS — M và H kết thúc tại output Dante của MXA920.
Kích thích S và H đưa vào tại `CL_ZoneSum`, nên S và H gồm mọi thứ sau `CL_ZoneSum` (SpkPEQ, SpkLevel, ampli, loa, phòng, và mic với H).
G gồm mọi thứ trong Tesira từ input lobe tới `CL_ZoneSum` (InGain, InFilter, Gate nếu dùng, Matrix, Master, ZonePEQ, Limiter = 1, ZoneLevel)
cộng độ trễ nhận Dante và xử lý Tesira (hằng số, đo ở Phase 1 bằng đường thử điện). G được **tính** từ thông số DSP đọc lại qua TTP,
không đo âm học.

- Vòng hở phía zone: `L_z(f) = G(f)·H(f)` (K × K). Phía lobe `L_l = H·G` có cùng trị riêng khác 0 → tính trên `L_z`.
- **Đáp ứng vòng kín tại ghế**: `T(f) = D + S·(I − G·H)⁻¹·G·M` (= `D + S·G·(I − H·G)⁻¹·M`, đồng nhất thức push-through)
- **Biên ổn định**(f) = −20·log10 ρ(L_z(f)), ρ = bán kính phổ. Dùng |λ| (không dùng pha) để bền vững
  khi pha đổi theo nhiệt độ, người, đồ đạc.
- **Độ nhuộm màu (regeneration)**(f) = 20·log10 σ_max((I − G·H)⁻¹) (chuẩn 2, phía zone) — đỉnh cộng hưởng vòng kín gây
  "ù/vang kim loại" trước khi rít thật. Báo cáo kèm −20·log10(1 − ρ) để tham khảo.
- **Lift tại ghế** = mức năng lượng sớm (0–50 ms) của T so với D, theo băng giọng nói.
- **Định vị (precedence)**: từ IR của T — tiếng trực tiếp tới trước, tiếng loa tới sau 5–30 ms và không
  lớn hơn trực tiếp quá ~10 dB.
- **STI**: phương pháp gián tiếp trên IR của T + nhiễu nền (đo) + ồn khán giả (mô phỏng).

Yêu cầu đo để mô hình tin được:
- Độ phân giải tần số của H đủ mịn: cửa sổ IR ≥ 2 × RT60; **không làm mượt** khi tính ổn định.
- Lặp lại H ≥ 2 lần (và ở điều kiện khác: cửa mở/đóng) để có **ngân sách bất định**; biên mục tiêu cộng thêm phần này.
- MXA920: lobe cố định, tắt AGC/NR/AEC/automix nội bộ trên các kênh dùng cho voice lift (xác minh ở Phase 1).
- Khi đo H, D, M, S: ma trận voice lift **mute** (vòng hở).

## 4. Mục tiêu thiết kế voice lift (ADR-0012)

- **EAD** (equivalent acoustic distance): mọi ghế nghe mọi người nói như thể cách ≤ EAD (mặc định 2,5 m,
  chỉnh được). Ghế đã ở trong EAD của người nói → không cấp tiếng (đây chính là mix-minus, suy ra từ số đo
  chứ không vẽ tay).
- **Mức tham chiếu tại EAD** (B11, chuẩn hoá theo quyết định Q1 trong `docs/decisions/2026-12-03-glossary-q1-q3.md`): trường tự do, ngoại suy từ
  đáp ứng trực tiếp 1 m của loa giả (`talker_reference_1m`, R). Trên ma trận chuẩn hoá `D̂ = D / R`, mức 1 m là 0 dB, nên
  `L_ref(b) = −20·log10(EAD / 1 m)` dB (EAD 2,5 m → −8 dB). Mức tại ghế = năng lượng 0–50 ms theo băng của IR `D̂`
  (khi chưa có lift) hoặc `T̂` (khi có). Không cần hiệu chuẩn tuyệt đối; dB SPL chỉ dùng cho STI và báo cáo.
  Điểm đo D gần EAD (nếu có) chỉ hiển thị để đối chiếu, không dùng làm mục tiêu.
- Lift cần = phần thiếu của mức năng lượng sớm tại ghế so với mức tại EAD; giới hạn trên mặc định +10 dB.
- **Băng voice lift**: HPF 125 Hz, LPF 8 kHz (chỉnh được); ưu tiên vùng 1–4 kHz cho độ rõ phụ âm.
- **Hai mức an toàn**:
  - *Ổn định*: biên ≥ 6 dB khi **mọi lobe cùng mở**, và với mọi tập con lobe có thể mở cùng lúc nếu dùng gate. Với hệ nhiều
    kênh, mọi lobe mở **không** phải trường hợp xấu nhất: tắt một lobe có thể làm biên giảm (ADR-0010, quyết định 1.2-N1
    ngày 2026-12-03).
  - *Trong suốt*: regeneration ≤ 3 dB (tương đương biên khoảng 10 dB) ở trạng thái vận hành.
  - **Trạng thái vận hành** (B13): cho tới khi chốt `CL_Gate` ở Phase 1, vận hành = mọi lobe mở. Nếu sau Phase 1 dùng gate:
    trường hợp xấu nhất trên các tập con tới `NOM_MAX` nhóm người nói cùng mở (mặc định 2), lobe còn lại suy giảm theo
    off-attenuation — khi đó viết ADR mới.
- Không AGC trong nhánh voice lift; có limiter (mô hình coi = 1, B16). Với Steerable Coverage, kênh lobe dùng cho voice lift chạy với
  xử lý IntelliMix tắt/bypass (ADR-0009), nên không có khái niệm trước/sau AEC ở phía mic. Nếu phòng có hội nghị, AEC làm trong Tesira
  trên một nhánh riêng — ngoài phạm vi v1. Khả năng thật của MXA920 xác minh ở Phase 1 (task 1.4) (B19).
- Solver giải thích được: mỗi điểm giao vì sao có giá trị đó, ràng buộc nào đang chặn, cặp zone–lobe nào
  là "thủ phạm" giới hạn biên, và gợi ý vật lý (dời lobe, chia lại zone, giảm mức loa gần mic).

## 5. Mô hình dữ liệu

```
Project (tên, khách hàng, địa điểm, kỹ sư, đơn vị hiển thị m | ft)
 └─ Room (kích thước, trần, ghi chú bề mặt)
     ├─ FloorRegion[] (vùng sàn có cao độ: bục, bậc, sàn dốc — ADR-0014)
     ├─ Furniture[] (Table chữ nhật/vuông/tròn/oval/chữ U, Board, Lectern, Obstacle — ADR-0015)
     ├─ Layout: Seat[] (vị trí, hướng mặt, vai trò NGHE | NÓI VÀ NGHE) · TalkerArea[] → TalkerPosition[] ·
     │          SpeakerZone[]→Speaker[] · MicArray[]→Lobe[] · MeasurementPoint[]
     ├─ DeviceConfig (Tesira IP, template version, ánh xạ lobe→input, zone→output, DVS)
     ├─ Session[] (ngày, kỹ sư, điều kiện phòng) → Measurement[] (loại D/M/S/H/line/noise, IR WAV, hash)
     ├─ Design[] (mục tiêu, ma trận G, dự đoán, giải thích)
     └─ TesiraSnapshot[] (trước/sau khi áp)
```

Vẽ trên mặt bằng 2D, lưu 3D: mọi đối tượng có cao độ với mặc định hợp lý (tai 1,2 m; miệng 1,2/1,6 m; loa trần và
MXA920 bằng trần); ghế, người nói, điểm đo tính cao độ so với sàn tại chỗ (ADR-0014). Lưu nội bộ bằng mét. Số loa/mic đếm từ bản vẽ. Measurement gắn hash hình học + hash cấu hình;
dời đối tượng → số liệu liên quan bị đánh dấu **cần đo lại**.

## 6. Quy trình làm việc (wizard)

| Bước | Tên | Người làm | Máy làm |
|---|---|---|---|
| ① | Mặt bằng | Chọn mẫu phòng; vẽ bàn, ghế, bảng, khu vực người nói, loa/zone, MXA920/lobe | Sinh điểm đo tối thiểu, kiểm tra hợp lệ |
| ② | Kết nối | Nhập IP, cắm M23, chụp máy hiệu chuẩn | Kiểm tra template, DVS, hiệu chuẩn, snapshot |
| ③ | Line check | Nghe/xác nhận; kiểm thủ công loa đấu chung kênh (có thể bỏ qua) | Kênh, phân cực, mức từng kênh output (B18); nền ồn phòng và từng lobe |
| ④ | Đo tự động **H** | Giữ yên lặng | Sweep từng zone, thu mọi lobe; lặp lại; heatmap ghép âm |
| ⑤ | Đo tại ghế **S** | Dời M23 theo chỉ dẫn (iPad) | Sweep các zone tại mỗi điểm; RT60, EQ zone, độ phủ |
| ⑥ | Đo người nói **D, M** | Đặt loa giả tại từng vị trí người nói | Hiệu chuẩn 1 m; thu lobe và các điểm ghế |
| ⑦ | Thiết kế | Chọn EAD, mức an toàn, kịch bản khán giả; duyệt | Solver → G; dự đoán biên, coloration, lift, Haas, STI |
| ⑧ | Áp và kiểm chứng | Nghe, đi quanh phòng | Áp có ramp; đo lại T tại ghế; STIPA; ring-out có bảo vệ; so dự đoán |
| ⑨ | Báo cáo | Ký nghiệm thu | PDF, preset, lưu dự án |

Ghép ⑤ và ⑥ theo vị trí M23 để người vận hành đi ít nhất: tại mỗi điểm ghế đo luôn mọi zone và mọi
vị trí loa giả đang đặt. Trạng thái wizard được lưu; mở dự án là quay lại đúng bước đang dở.

## 7. Tiêu chí nghiệm thu mặc định (chỉnh được)

| Chỉ tiêu | Mặc định |
|---|---|
| Biên ổn định, mọi lobe mở | ≥ 6 dB |
| Regeneration vận hành | ≤ 3 dB |
| EAD đạt được tại mọi ghế | ≤ 2,5 m |
| STI tại ghế (có ồn khán giả) | ≥ 0,60 |
| Precedence | Trực tiếp tới trước; loa trễ 5–30 ms; không vượt trực tiếp quá 10 dB |
| Độ đồng đều S trong zone (500 Hz–4 kHz) | ±3 dB |
| Sai lệch dự đoán – đo | biên ≤ 2 dB; lift ≤ 2 dB; STI ≤ 0,05 |

## 8. An toàn

Giới hạn mức phát, ramp gain, E-STOP (laptop + iPad), dò hồi tiếp luôn chạy khi vòng kín đang mở;
mất kết nối hoặc lỗi → mute kích thích và ma trận, khôi phục snapshot an toàn.

## 9. Giao diện (chi tiết ở `ui-design.md`, viết trong Phase 3)

Desktop Tauri, giao diện tối, một hệ thiết kế thống nhất. Thân thiện với người mới: bắt đầu từ mẫu phòng, kéo–thả từ bảng công cụ,
mặc định thông minh, mỗi bước có hướng dẫn ngắn và trạng thái "còn thiếu gì". Ba vùng làm việc: **Vẽ** (mặt bằng chính xác, cao độ từng đối tượng, mặt cắt đứng, xem 3D),
**Đo** (wizard + biểu đồ), **Thiết kế** (ma trận G, đồ thị biên/coloration, heatmap EAD/lift/STI, so sánh
phương án, what-if tức thời). Chế độ iPad qua LAN cho người cầm mic đo.

## 10. Ngoài phạm vi phiên bản 1

DSP khác Tesira; mic khác MXA920; Automatic Coverage; tự động route Dante; mô phỏng ray-tracing trước khi có phòng.
