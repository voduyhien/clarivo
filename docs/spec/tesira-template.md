# Đặc tả file thiết kế Tesira mẫu (template) — bản 2

Phần mềm không tạo block trong Tesira (TTP chỉ get/set). Kỹ sư dựng file theo template này;
Clarivo điều khiển qua **instance tag cố định**. Phiên bản template: `CL_TEMPLATE_V1`.
Bước ② kiểm tra đủ tag và đủ số kênh.

## 1. Sơ đồ tín hiệu

```
Lobe MXA920 (Dante, tách TRƯỚC AEC) ─► CL_InGain ─► CL_InFilter (HPF/LPF băng voice lift)
      ─► [CL_Gate: gating automixer, direct out — tuỳ chọn, chốt ở Phase 1]
      ─► CL_Matrix  (Matrix Mixer WITH DELAY: level + delay từng điểm giao, lobe × zone)
      ─► CL_ZonePEQ_<k> ─► CL_ZoneLimiter_<k> ─► CL_ZoneLevel_<k> ─┐
                                                                    ├─► CL_ZoneSum_<k> ─► CL_SpkPEQ_<j> ─► CL_SpkLevel_<j> ─► loa
DVS stimulus ─► CL_MeasRouter (chọn zone / loa / loa giả) ───────────┘
CL_Master: mute + level của toàn bộ nhánh voice lift (đứng ngay sau CL_Matrix)

M23 ─► analog in (48V) ─► CL_MeasIn ─► Dante ─► DVS      (thẳng, không xử lý)
Stimulus copy ─► CL_LoopbackRef ─► Dante ─► DVS          (kênh tham chiếu)
CL_MeasRouter ─► CL_TalkerOut ─► analog out ─► loa giả người nói
```

Nguyên tắc: kích thích đo S và H đi qua **đúng chuỗi xử lý loa thật** (EQ loa, level, ampli),
nhưng **không** qua ma trận voice lift. Nhờ vậy H đo được đã gồm mọi thứ sau ma trận.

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
| `CL_SpkPEQ_<j>`, `CL_SpkLevel_<j>` | PEQ, Level | EQ/mức từng loa (nếu loa có output riêng) |
| `CL_MeasRouter` | Router/Matrix | Đưa kích thích tới zone, loa hoặc loa giả |
| `CL_MeasIn` | Analog input | Gain, phantom, mute của M23 |
| `CL_LoopbackRef` | Level | Tham chiếu loopback |
| `CL_TalkerOut` | Level | Loa giả người nói |

## 3. Điểm cần xác minh trên thiết bị thật (Phase 1)

- Tên attribute TTP cho level/delay điểm giao của Matrix Mixer with Delay; độ phân giải và delay tối đa.
- Tài nguyên DSP của ma trận có delay cỡ 80 × 16 trên model Tesira dự kiến (SERVER / FORTÉ X).
- Độ trễ tổng MXA920 + Dante + Tesira (ảnh hưởng trực tiếp tới precedence).
- Có dùng `CL_Gate` hay không: gating cho thêm biên khi vận hành, nhưng thiết kế phải ổn định cả khi mọi lobe mở.

## 4. Quy ước kênh

Ánh xạ lobe ↔ input và zone ↔ output lưu trong file dự án, không hard-code.
