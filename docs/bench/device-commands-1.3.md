# Lệnh thiết bị cần xác minh cho task 1.3 (và 1.4, 1.5)

Danh sách này dùng để anh Hiển xác minh lệnh trước khi chạy bàn thử. Nó đối chiếu từng bước đo của Phase 1 với bảng lệnh trong
`docs/spec/device-protocols.md`.
- File này **không thêm lệnh mới** (CLAUDE.md §7). Mỗi dòng chỉ ghi lệnh nào đã có trong bảng, lệnh nào còn thiếu.
- Lệnh và tên attribute đúng là do anh tra trong tài liệu Biamp TTP và Shure Command Strings, rồi điền vào `device-protocols.md` và đổi
  sang VERIFIED.
- Phase file cho phép 1.3 **điều khiển Tesira và MXA920 bằng tay**. Vì vậy chỉ nhóm A là bắt buộc trước lần phát âm đầu tiên.
  Các nhóm khác giúp tự động hoá và ghi đúng thông số vào kết quả đo.

Cột **Trong bảng** có ba giá trị:
- ✅ có dòng lệnh mẫu (vẫn TO VERIFY);
- ⚠️ có dòng nhưng chưa có tên attribute;
- ❌ chưa có dòng nào.

## A. Bắt buộc trước lần phát âm đầu tiên (an toàn, ADR-0016)

| # | Mục đích | Block / tag | Trong bảng | Cần anh xác minh |
|---|---|---|---|---|
| A1 | E-STOP: mute toàn nhánh voice lift | `CL_Master` (Level) | ✅ `set mute` | Cú pháp và index kênh của Level block |
| A2 | E-STOP: mở **phiên TTP thứ hai** song song chỉ để mute | Thiết bị | ❌ | Tesira có cho mở phiên song song không? Lệnh mute trên phiên đó có bị trễ bởi phiên lệnh thường không? (mục trong cổng Phase 1) |
| A3 | E-STOP: mute đường kích thích tới loa | `CL_MeasMaster` (Level, 1 kênh, ADR-0019; trước đây `CL_MeasMute`, ADR-0017) | ✅ `set mute` | Cú pháp và index kênh |
| A4 | Đọc lại để kiểm mute đã có tác dụng | `CL_Master` | ✅ `get` (đọc mức) | Có `get mute` không, và phản hồi `+OK "value":true` có đúng dạng không |

Nếu A2 không được: E-STOP phía Tesira phải đi chung kết nối lệnh thường. Khi đó phải viết lại ADR-0016 cho Phase 1. Riêng phía
âm thanh không phụ thuộc Tesira: guard cho kích thích im lặng ngay ở block kế tiếp.

## B. Đo H và S qua router đo (task 1.3)

| # | Mục đích | Block / tag | Trong bảng | Cần anh xác minh |
|---|---|---|---|---|
| B1 | Chọn zone nhận kích thích | `CL_MeasRouter` (Router/Matrix) | ❌ | Attribute chọn đầu vào/đầu ra của Router, hoặc crosspoint nếu dùng Matrix |
| B2 | Mute nhánh voice lift trong lúc đo H, S | `CL_Master` | ✅ `set mute` | Như A1 |
| B3 | Mức loopback tham chiếu | `CL_LoopbackRef` (Level) | ✅ `set/get level` | Như A1 |
| B4 | Gain preamp M23 (ghi vào mỗi phép đo, quyết định Q1 ngày 2026-12-03) | `CL_MeasIn` (analog input) | ⚠️ "thuộc tính của input block" | Tên attribute gain và phantom; độ phân giải bước gain |
| B5 | Phantom 48 V cho M23 | `CL_MeasIn` | ⚠️ | Như B4 |
| B6 | Loa giả người nói (cho 1.6, có thể dời) | `CL_TalkerOut` (Level) | ✅ | Như A1 |

## C. Đọc thông số để tính G (task 1.3 bước B17, task 1.5)

Task 1.2 đã có code tính G từ các thông số dưới đây (`model/dsp_matrix.py`). Cần **đọc** (get) được từng thông số.

| # | Thông số trong G | Block / tag | Trong bảng | Cần anh xác minh |
|---|---|---|---|---|
| C1 | Level điểm giao | `CL_Matrix` | ✅ `crosspointLevel` | Thứ tự index `<in> <out>`; đếm từ 1 hay 0 |
| C2 | **Delay điểm giao** | `CL_Matrix` (Matrix Mixer **with Delay**) | ⚠️ "tên attribute cần tra" | Tên attribute, đơn vị (ms hay mẫu), độ phân giải, delay tối đa (đã có trong cổng Phase 1) |
| C3 | Điểm giao bật/tắt | `CL_Matrix` | ✅ `crosspointLevelState` | Ý nghĩa true/false (bật hay mute) |
| C4 | Gain từng lobe | `CL_InGain` (Level) | ✅ `get level` | Như A1 |
| C5 | Mức và mute toàn nhánh | `CL_Master` | ✅ | Như A1 |
| C6 | Mức từng zone | `CL_ZoneLevel_<k>` (Level) | ✅ | Như A1 |
| C7 | Mute của InGain, ZoneLevel | Level | ✅ `get mute`? | Như A4. Hiện G chưa mô hình hoá mute (câu hỏi 1.2-Q1) |
| C8 | HPF/LPF băng voice lift | `CL_InFilter` | ❌ | Attribute tần số cắt, kiểu, bậc. Cần nếu anh chọn đưa bộ lọc vào G (1.2-Q1) |
| C9 | EQ zone | `CL_ZonePEQ_<k>` | ⚠️ ví dụ PEQ có `frequency` | Attribute gain, Q, bypass, kiểu band; **công thức biquad** Tesira dùng (để G tính khớp G đo) |
| C10 | Limiter có đang tác động không (B16) | `CL_ZoneLimiter_<k>` | ❌ | Attribute đọc meter giảm gain |

## D. Đường thử điện cho G (task 1.3, B17)

| # | Mục đích | Block / tag | Trong bảng | Cần anh xác minh |
|---|---|---|---|---|
| D1 | Đưa kích thích DVS vào thay một kênh lobe | `CL_GTestIn` (Source Selector, đề xuất) | ❌ | Kiểu block, attribute chọn nguồn |
| D2 | Lấy tín hiệu `CL_ZoneSum_<k>` về DVS | `CL_GTestTap` (Router/Level, đề xuất) | ❌ | Kiểu block, attribute chọn zone, mute |
| D3 | Trả về trạng thái vận hành sau khi thử | Cả hai | ❌ | Khi vận hành bình thường: `CL_GTestIn` chọn lobe, `CL_GTestTap` mute (`tesira-template.md` §1b) |

## E. Khôi phục trạng thái an toàn (CLAUDE.md §6)

| # | Mục đích | Trong bảng | Cần anh xác minh |
|---|---|---|---|
| E1 | Khôi phục snapshot an toàn cuối khi mất kết nối hoặc gặp lỗi | ✅ `DEVICE recallPreset <id>` | Cú pháp; preset nào là "an toàn" (mọi zone mute, `CL_Master` mute, `CL_MeasMaster` và mọi kênh `CL_MeasMute` mute — ADR-0017, ADR-0019) |
| E2 | Phương án không dùng preset: đọc rồi ghi lại từng thông số | ✅ get/set | Như nhóm C |

## F. MXA920 (task 1.3 thu lobe; task 1.4 khảo sát)

| # | Mục đích | Trong bảng | Cần anh xác minh |
|---|---|---|---|
| F1 | Đọc tên thiết bị, kiểm kết nối | ✅ `GET DEVICE_ID` | Cú pháp |
| F2 | Bypass IntelliMix: automix, AEC, NR, AGC trên kênh lobe (ADR-0009, B19) | ⚠️ "tên tham số cần tra" | Tên tham số; có bypass được **từng kênh lobe** không. Task 1.4 cần cả bật lẫn tắt (hiện làm bằng tay, `docs/bench/mxa920-findings.md`) |
| F3 | Chế độ Steerable Coverage; đọc vị trí và độ rộng lobe | ⚠️ | Tên tham số; ghi vào kết quả đo để biết H ứng với cấu hình lobe nào |
| F4 | Gain kênh lobe | ✅ `AUDIO_GAIN_HI_RES` | Đơn vị (bước 0,1 dB?); ghi vào kết quả đo |
| F5 | Mute thiết bị khi E-STOP (tuỳ chọn, ngoài `CL_Master`) | ✅ `DEVICE_AUDIO_MUTE` | Cú pháp |

## G. Cần thêm cho task 1.5 (ring-out)

| # | Mục đích | Trong bảng | Cần anh xác minh |
|---|---|---|---|
| G1 | Đặt level và delay điểm giao cho ba cấu hình G | ✅ / ⚠️ như C1–C3 | `set` thay vì `get` |
| G2 | Tăng `CL_Master` 0,5 dB mỗi bước có ramp | ✅ `set level`; bảng còn có `increment` | Dùng `increment` hay `set`; Tesira có tự ramp không (để không chồng với ramp của SafetyGuard) |
| G3 | Đọc meter M23 và lobe khi ring-out | ✅ `subscribe level` | Tốc độ cập nhật nhỏ nhất. Hay đọc qua DVS là đủ (đề xuất: qua DVS, bộ dò hồi tiếp chạy trên block âm thanh, ADR-0016) |

## Thứ tự đề xuất
1. **Nhóm A** trước lần phát âm đầu tiên.
2. **B1–B4 và C1–C6** để tự động đo H và tính G.
3. **C2** (delay điểm giao) và **D** cho kiểm G tính so với G đo. Cả hai là mục trong cổng Phase 1.
4. **F2–F3** cho task 1.4.
5. **C8–C10 và G** trước task 1.5.
