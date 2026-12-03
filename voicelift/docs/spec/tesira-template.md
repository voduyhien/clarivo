# Đặc tả file thiết kế Tesira mẫu (template)

Phần mềm **không tạo block** trong Tesira (TTP không cho phép). Kỹ sư dựng file thiết kế theo
template này trong Tesira Software; phần mềm chỉ điều khiển các block qua **instance tag cố định**.

Template có phiên bản: block `VL_TemplateInfo` (hoặc tên dự án trong preset) ghi `VL_TEMPLATE_V1`.
Ở bước ② phần mềm kiểm tra đủ instance tag và đủ số kênh.

## 1. Sơ đồ tín hiệu

```
MXA920 coverage outputs (Dante) ─► VL_InGain ─► VL_Matrix (mix-minus, N_in × K_zone)
                                                    │
                                                    ▼
                                   VL_ZoneDelay_<k> ─► VL_ZonePEQ_<k> ─► VL_ZoneLevel_<k>
                                                                              │
DVS stimulus (Dante) ─► VL_MeasRouter (chèn kích thích vào từng zone/loa) ◄────┘
                                                    │
                                                    ▼
                              VL_SpkPEQ_<j> ─► VL_SpkLevel_<j> ─► Speaker outputs
                                                    │
                       VL_FBDetect (giám sát)  ◄────┘

M23 ─► analog input (phantom 48V) ─► VL_MeasIn (gain/phantom/mute) ─► Dante ─► DVS (thẳng, không xử lý)
Stimulus copy ─► VL_LoopbackRef ─► Dante ─► DVS (kênh tham chiếu)
Talker simulator output ─► VL_TalkerOut (level/mute) ─► analog output
VL_Master (master voice lift, mute)
```

Ghi chú: thứ tự chính xác của `VL_MeasRouter` so với EQ/level loa sẽ chốt trong giai đoạn 4
với thiết bị thật. Nguyên tắc: kích thích đo ở bước ④ phải đi qua chuỗi xử lý thật của loa.

## 2. Bảng instance tag

| Instance tag | Loại block | Mục đích |
|---|---|---|
| `VL_InGain` | Level (N_in kênh) | Gain từng coverage area |
| `VL_Matrix` | Matrix Mixer | Ma trận mix-minus coverage → zone |
| `VL_ZoneDelay_<k>` | Delay | Delay theo zone (k = 1..K) |
| `VL_ZonePEQ_<k>` | Parametric EQ | EQ zone / notch chống hồi tiếp |
| `VL_ZoneLevel_<k>` | Level | Mức zone |
| `VL_SpkPEQ_<j>` | Parametric EQ | EQ từng loa (j = 1..M) |
| `VL_SpkLevel_<j>` | Level | Mức / mute từng loa |
| `VL_MeasRouter` | Router hoặc Matrix | Đưa kích thích tới loa/zone được chọn |
| `VL_MeasIn` | Input block (analog) | Gain, phantom, mute của M23 |
| `VL_LoopbackRef` | Level | Kênh tham chiếu loopback |
| `VL_TalkerOut` | Level | Loa giả người nói |
| `VL_Master` | Level | Master voice lift |
| `VL_FBDetect` | (tuỳ chọn) | Giám sát hồi tiếp phía DSP |

> Lưu ý thiết kế (cần anh Hiển chốt ở giai đoạn 4): delay theo **từng cặp coverage → zone**
> có thể cần cấu trúc khác (nhiều matrix theo nhóm delay). V1 dùng delay theo zone,
> tham chiếu vị trí người nói chính.

## 3. Quy ước kênh

- Kênh của `VL_Matrix` đánh số theo bảng ánh xạ trong dự án (input i ↔ coverage area, output k ↔ zone).
- Bảng ánh xạ lưu trong file dự án, không hard-code.
