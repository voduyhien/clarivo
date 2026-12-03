# Giao thức thiết bị

> QUY TẮC: Claude Code chỉ dùng lệnh có trong file này. Lệnh có cột **Trạng thái = TO VERIFY**
> phải được kiểm chứng trên thiết bị thật hoặc tài liệu chính thức (Biamp TTP, Shure Command Strings
> cho MXA920) trước khi đánh dấu **VERIFIED**. Anh Hiển là người cập nhật cột trạng thái.

## 1. Biamp Tesira — Tesira Text Protocol (TTP)

- Kết nối: Telnet TCP **23** (cần xử lý đàm phán Telnet IAC khi mở phiên) hoặc SSH TCP **22**.
- Dạng lệnh: `<InstanceTag> <command> <attribute> [index...] [value]` + `\n`
- Phản hồi: `+OK` (có thể kèm `"value":...`), lỗi bắt đầu bằng `-ERR`.
- Lệnh: `get`, `set`, `increment`, `decrement`, `toggle`, `subscribe`, `unsubscribe`.

| Mục đích | Ví dụ lệnh | Trạng thái |
|---|---|---|
| Đặt mức Level | `VL_SpkLevel_3 set level 1 -6.0` | TO VERIFY |
| Mute | `VL_SpkLevel_3 set mute 1 true` | TO VERIFY |
| Đọc mức | `VL_SpkLevel_3 get level 1` | TO VERIFY |
| Gain điểm giao matrix | `VL_Matrix set crosspointLevel <in> <out> -12.0` | TO VERIFY |
| Bật/tắt điểm giao | `VL_Matrix set crosspointLevelState <in> <out> true` | TO VERIFY |
| Delay | `VL_ZoneDelay_1 set delay 1 <ms>` (tên attribute cần kiểm) | TO VERIFY |
| PEQ: tần số/gain/Q/bypass band | `VL_SpkPEQ_1 set frequency <ch> <band> <hz>` … | TO VERIFY |
| Gain/phantom input analog | thuộc tính của input block | TO VERIFY |
| Recall preset | `DEVICE recallPreset <id>` | TO VERIFY |
| Subscribe mức meter | `<tag> subscribe level <ch> <label> <rate_ms>` | TO VERIFY |

## 2. Shure MXA920 — Command Strings

- Kết nối: TCP **2202**.
- Dạng: `< GET <ch> <PARAM> >`, `< SET <ch> <PARAM> <value> >`; phản hồi `< REP ... >`.

| Mục đích | Ví dụ | Trạng thái |
|---|---|---|
| Đọc tên thiết bị | `< GET DEVICE_ID >` | TO VERIFY |
| Mute thiết bị | `< SET DEVICE_AUDIO_MUTE ON >` | TO VERIFY |
| Gain kênh | `< SET <ch> AUDIO_GAIN_HI_RES <value> >` | TO VERIFY |
| Bypass automix / AEC / NR / AGC khi đo | (tên tham số cần tra tài liệu) | TO VERIFY |
| Khoá vị trí coverage / lobe | (tên tham số cần tra tài liệu) | TO VERIFY |

## 3. Dante Virtual Soundcard

- Truy cập qua PortAudio (`sounddevice`): Core Audio trên macOS, ASIO trên Windows.
- Phần mềm không cấu hình routing Dante; kỹ sư route bằng Dante Controller theo hướng dẫn trong app.
- Lưu ý giấy phép: build PortAudio với ASIO SDK (Steinberg) có điều khoản riêng — kiểm tra trước khi phát hành thương mại.
