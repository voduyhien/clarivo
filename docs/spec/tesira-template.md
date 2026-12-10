# Đặc tả file thiết kế Tesira mẫu (template) — bản 2

Phần mềm không tạo block trong Tesira (TTP chỉ get/set). Kỹ sư dựng file theo template này;
Clarivo điều khiển qua **instance tag cố định**. Phiên bản template: `CL_TEMPLATE_V1`.
Bước ② kiểm tra đủ tag và đủ số kênh.

## 1. Sơ đồ tín hiệu

```
Lobe MXA920 (Dante, IntelliMix tắt/bypass — B19) ─► [CL_GTestIn] ─► CL_InGain ─► CL_InFilter (HPF/LPF băng voice lift)
      ─► [CL_Gate: gating automixer, direct out — tuỳ chọn, chốt ở Phase 1]
      ─► CL_Matrix  (Matrix Mixer WITH DELAY: level + delay từng điểm giao, lobe × zone)
      ─► CL_ZonePEQ_<k> ─► CL_ZoneLimiter_<k> ─► CL_ZoneLevel_<k> ─┐
                                                                    ├─► CL_ZoneSum_<k> ─► CL_SpkPEQ_<j> ─► CL_SpkLevel_<j> ─► loa
DVS stimulus ─► CL_MeasMaster ─► CL_MeasRouter (chọn zone / loa / loa giả) ─► CL_MeasMute ─┘
CL_Master: mute + level của toàn bộ nhánh voice lift (đứng ngay sau CL_Matrix)
CL_ZoneSum_<k> ─► CL_GTestTap ─► Dante ─► DVS      (đường thử điện cho G — đề xuất, xem §1b)

M23 ─► analog in (48V) ─► CL_MeasIn ─► Dante ─► DVS      (thẳng, không xử lý)
Stimulus copy ─► CL_LoopbackRef ─► Dante ─► DVS          (kênh tham chiếu)
CL_MeasRouter ─► CL_MeasMute ─► CL_TalkerOut ─► analog out ─► loa giả người nói
```

Nguyên tắc: kích thích đo S và H đi qua **đúng chuỗi xử lý loa thật** (EQ loa, level, ampli),
nhưng **không** qua ma trận voice lift.

Ranh giới G / H (quyết định B17, ADR-0010):
- Lobe thu **trực tiếp từ Dante của MXA920 vào DVS**; M và H kết thúc tại output Dante của MXA920.
- Kích thích đưa vào tại `CL_ZoneSum`. Vậy **S và H gồm mọi thứ sau `CL_ZoneSum`**: SpkPEQ, SpkLevel, ampli, loa, phòng
  (và mic với H).
- **G gồm mọi thứ trong Tesira từ input lobe tới `CL_ZoneSum`**: InGain, InFilter, (Gate), Matrix (level + delay), Master,
  ZonePEQ, Limiter (= 1), ZoneLevel, cộng độ trễ nhận Dante và độ trễ xử lý của Tesira (hằng số, đo ở Phase 1).
- G không đo âm học; nó được **tính** từ thông số DSP đọc lại qua TTP. Phase 1 kiểm một lần rằng G tính khớp G đo bằng đường điện.
- Ngân sách kênh DVS mỗi lô: số lobe + loopback + M23 ≤ 64 → tối đa 62 lobe một lô.

Limiter (quyết định B16): mô hình coi limiter là gain 1. Ngưỡng đặt trên mức vận hành lớn nhất dự kiến. Khi kiểm chứng,
đọc meter giảm gain của `CL_ZoneLimiter_<k>`; nếu có tác động → cảnh báo "dự đoán tuyến tính không còn đúng".

## 1b. Đường thử điện cho G (đề xuất — xác minh ở Phase 1)

Mục đích: đo độ trễ nhận Dante + xử lý Tesira (hằng số trong G) và kiểm G tính khớp G đo (B17).
Đường đi: kích thích DVS → `CL_GTestIn` (thay một kênh lobe, trước `CL_InGain`) → nhánh voice lift → `CL_ZoneSum_<k>`
→ `CL_GTestTap` → Dante → DVS; so với `CL_LoopbackRef`.
Tên tag và kiểu block là **đề xuất**, anh Hiển chốt khi dựng file bàn thử ở Phase 1. Khi vận hành bình thường `CL_GTestIn` chọn lobe
và `CL_GTestTap` mute.

## 2. Bảng instance tag

| Tag | Block | Mục đích |
|---|---|---|
| `CL_InGain` | Level | Gain từng lobe |
| `CL_InFilter` | Filter (HPF + LPF) | Băng voice lift |
| `CL_Gate` | Gating AutoMixer (direct outputs) | Tuỳ chọn — quyết định sau Phase 1 |
| `CL_Matrix` | **Matrix Mixer with Delay** | Mix-minus: level và delay từng điểm giao |
| `CL_Master` | Level | Mute/level toàn nhánh voice lift |
| `CL_ZonePEQ_<k>` | Parametric EQ | EQ zone, notch chống hồi tiếp |
| `CL_ZoneLimiter_<k>` | Limiter | Bảo vệ |
| `CL_ZoneLevel_<k>` | Level | Mức zone |
| `CL_SpkPEQ_<j>`, `CL_SpkLevel_<j>` | PEQ, Level | EQ/mức từng kênh output loa; một kênh có thể nuôi một hoặc nhiều loa (§4, B18) |
| `CL_MeasRouter` | Router/Matrix | Đưa kích thích tới zone, loa hoặc loa giả |
| `CL_MeasMaster` | Level, 1 kênh | Mute chung mọi kích thích đo, đặt giữa nguồn kích thích DVS và `CL_MeasRouter` (bản sao cho `CL_LoopbackRef` lấy trước khối này); điểm mute E-STOP của đường đo, cùng với `CL_Master` (ADR-0019). Vận hành bình thường: mute |
| `CL_MeasMute` | Level, K + n + 1 kênh | Một kênh cho mỗi đầu ra của `CL_MeasRouter` (quyết định L12 của task 2.6), theo thứ tự: kênh 1..K là zone 1..K (vào `CL_ZoneSum_<k>`); kênh K+1..K+n là output loa 1..n (line check; n = số output loa lớn nhất); kênh cuối là `CL_TalkerOut`. Khi đo chỉ mở kênh đang được route, qua ramp, và đóng lại ngay sau sweep. Preset an toàn mute mọi kênh; E-STOP mute `CL_MeasMaster` (ADR-0019). Vận hành bình thường: mute hết |
| `CL_MeasIn` | Analog input | Gain, phantom, mute của M23 |
| `CL_LoopbackRef` | Level | Tham chiếu loopback |
| `CL_TalkerOut` | Level | Loa giả người nói |
| `CL_GTestIn` | Router/Source Selector (đề xuất) | Đưa kích thích DVS vào thay một kênh lobe, trước `CL_InGain` — đường thử điện cho G |
| `CL_GTestTap` | Router/Level (đề xuất) | Lấy output `CL_ZoneSum_<k>` về Dante → DVS — đường thử điện cho G |

## 3. Điểm cần xác minh trên thiết bị thật (Phase 1)

- Tên attribute TTP cho level/delay điểm giao của Matrix Mixer with Delay; độ phân giải và delay tối đa.
- Tài nguyên DSP của ma trận có delay cỡ 80 × 16 trên model Tesira dự kiến (SERVER / FORTÉ X).
- Độ trễ tổng MXA920 + Dante + Tesira (ảnh hưởng trực tiếp tới precedence).
- Có dùng `CL_Gate` hay không: gating cho thêm biên khi vận hành, nhưng thiết kế phải ổn định cả khi mọi lobe mở.
- Đường thử điện cho G (§1b): tag, kiểu block, độ trễ đo được; G tính khớp G đo.

## 4. Quy ước kênh

Ánh xạ lobe ↔ input và zone ↔ output lưu trong file dự án, không hard-code.

Loa và kênh output (quyết định B18): `ChannelMap` ánh xạ **kênh output → một hoặc nhiều loa**; một zone gồm một hoặc nhiều kênh output.
`CL_SpkPEQ_<j>` / `CL_SpkLevel_<j>` đánh số theo **kênh output**, không theo loa. Line check tự động làm theo kênh output.
Loa đấu chung kênh (vd line 70/100 V): bước kiểm thủ công có hướng dẫn (đặt M23 gần từng loa, phần mềm kiểm mức và phân cực
trường gần), có thể bỏ qua và ghi vào báo cáo.
