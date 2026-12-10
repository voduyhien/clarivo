# Giao thức thiết bị

> QUY TẮC: Claude Code chỉ dùng lệnh có trong file này. Lệnh có cột **Trạng thái = TO VERIFY**
> phải được kiểm chứng trên thiết bị thật hoặc tài liệu chính thức (Biamp TTP, Shure Command Strings
> cho MXA920) trước khi đánh dấu **VERIFIED**. Anh Hiển là người cập nhật cột trạng thái.

## 1. Biamp Tesira — Tesira Text Protocol (TTP)

- Kết nối: Telnet TCP **23** (cần xử lý đàm phán Telnet IAC khi mở phiên) hoặc SSH TCP **22**.
- **Không dùng `telnetlib`** (đã bị gỡ khỏi Python từ 3.13). Adapter `tesira_ttp` tự xử lý đàm phán Telnet IAC tối thiểu (quyết định C22).
- Adapter giữ thêm một **kết nối riêng cho an toàn** chỉ để mute `CL_Master` và `CL_MeasMaster` khi E-STOP (ADR-0016, ADR-0017, ADR-0019). Tesira có cho phiên song song
  hay không: TO VERIFY ở Phase 1.
- Dạng lệnh: `<InstanceTag> <command> <attribute> [index...] [value]` + `\n`
- Phản hồi: `+OK` (có thể kèm `"value":...`), lỗi bắt đầu bằng `-ERR`.
- Lệnh: `get`, `set`, `increment`, `decrement`, `toggle`, `subscribe`, `unsubscribe`.

| Mục đích | Ví dụ lệnh | Trạng thái |
|---|---|---|
| Đặt mức Level | `CL_SpkLevel_3 set level 1 -6.0` | TO VERIFY |
| Mute | `CL_SpkLevel_3 set mute 1 true` | TO VERIFY |
| Đọc mức | `CL_SpkLevel_3 get level 1` | TO VERIFY |
| Gain điểm giao matrix | `CL_Matrix set crosspointLevel <in> <out> -12.0` | TO VERIFY |
| Delay điểm giao (Matrix Mixer with Delay) | tên attribute cần tra trong bảng TTP của Matrix Mixer | TO VERIFY |
| Bật/tắt điểm giao | `CL_Matrix set crosspointLevelState <in> <out> true` | TO VERIFY |
| PEQ: tần số/gain/Q/bypass band | `CL_SpkPEQ_1 set frequency <ch> <band> <hz>` … | TO VERIFY |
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
| Chuyển Steerable Coverage, đọc/đặt vị trí lobe | (tên tham số cần tra tài liệu) | TO VERIFY |

## 3. Dante Virtual Soundcard

- Truy cập qua PortAudio (`sounddevice`): Core Audio trên macOS, ASIO trên Windows.
- Phần mềm không cấu hình routing Dante; kỹ sư route bằng Dante Controller theo hướng dẫn trong app.
- Lưu ý giấy phép: build PortAudio với ASIO SDK (Steinberg) có điều khoản riêng — kiểm tra trước khi phát hành thương mại.

## 4. Nguồn tra cứu chính thức
- Tesira TTP attribute tables: https://tesira-help.biamp.com/ (System Control → Tesira Text Protocol)
- Shure MXA920 Command Strings: trang tài liệu sản phẩm MXA920 trên shure.com
