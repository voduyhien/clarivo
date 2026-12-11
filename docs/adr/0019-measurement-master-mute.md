# ADR-0019: `CL_MeasMaster`: một điểm mute E-STOP cho đường đo, `CL_MeasMute` mỗi đầu ra router một kênh

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-10
- Người quyết định: Hiển
- Thay ADR-0017 ở hai điểm: khối mute nào nhận lệnh E-STOP cho đường đo, và số kênh của `CL_MeasMute`. Phần còn lại của ADR-0017 giữ nguyên (vì sao phải mute đường đo, ngân sách 100 ms, hai lệnh).
- Nguồn: câu hỏi L12 và L14 trong `docs/decisions/2026-12-10-task-2.6-open-questions.md` (PR #39)

## Bối cảnh
- ADR-0017 thêm khối `CL_MeasMute` (Level, "đủ số kênh") ngay sau `CL_MeasRouter`. Khi E-STOP, kết nối TTP an toàn gửi **hai** lệnh: mute `CL_Master` rồi mute `CL_MeasMute`, cả hai trong 100 ms.
- Ở L12 (task 2.6), anh chọn cho `CL_MeasMute` **mỗi đầu ra của router một kênh**. Khi đo, chỉ kênh của đích đang route được mở. Nếu router chọn nhầm đích, kênh của đích đó vẫn đang mute nên không có âm thanh lọt ra.
- Theo cách đó, `CL_MeasMute` có K + n + 1 kênh, nhiều nhất 16 + 40 + 1 = 57. Lệnh mute Level duy nhất trong `docs/spec/device-protocols.md` là mute theo từng kênh. Như vậy E-STOP sẽ phải gửi tới 57 lệnh, đúng điều ADR-0017 đã loại vì có thể vượt 100 ms.

## Quyết định
- Template thêm khối **`CL_MeasMaster`** (Level, **một kênh**), đặt **giữa nguồn kích thích DVS và `CL_MeasRouter`**. Router đã tách ra nhiều đầu ra, nên chỉ có chỗ trước router mới là điểm mà mọi kích thích đo cùng đi qua:

  `DVS stimulus ─► CL_MeasMaster ─► CL_MeasRouter ─► CL_MeasMute ─► (CL_ZoneSum_<k> | output loa | CL_TalkerOut)`

  Bản sao kích thích cho `CL_LoopbackRef` lấy ngay từ nguồn DVS, **trước** `CL_MeasMaster`, như sơ đồ hiện có. Vì vậy mute `CL_MeasMaster` không đổi kênh tham chiếu; khi đo, khối này ở 0 dB nên không ảnh hưởng tới phép chia cho loopback.
- `CL_MeasMute` có **K + n + 1 kênh**, theo thứ tự:
  - kênh 1..K: zone 1..K;
  - kênh K+1..K+n: output loa 1..n;
  - kênh cuối: `CL_TalkerOut`.

  Mỗi sweep chỉ mở kênh của đích đang route, qua ramp, và mute lại ngay sau khi phát.
- Khi E-STOP, kết nối TTP an toàn gửi **hai** lệnh, theo thứ tự:
  1. `CL_Master`;
  2. `CL_MeasMaster`.

  Ngân sách của ADR-0016 giữ nguyên.
- Preset an toàn (E1) và trạng thái vận hành bình thường: `CL_Master`, `CL_MeasMaster` và mọi kênh `CL_MeasMute` đều mute. Gọi preset chỉ cần một lệnh, nên số kênh không ảnh hưởng tới thời gian.
- Khi đo:
  - đầu buổi đo: mute mọi kênh `CL_MeasMute`, rồi mở `CL_MeasMaster` qua ramp;
  - mỗi sweep: mở kênh của mình qua ramp, phát, mute lại kênh đó;
  - cuối buổi: mute `CL_MeasMaster`.

## Hệ quả
- Thêm một khối Level vào template. Bước ② kiểm tag `CL_MeasMaster` (một kênh) và tag `CL_MeasMute` (K + n + 1 kênh).
  - Bước ② không phát hiện được thứ tự kênh `CL_MeasMute` sai. Nếu sai, kết quả là im lặng (an toàn), và line check báo "không có tín hiệu". TO VERIFY ở 2.5.
- Cả hai khối nằm trước `CL_ZoneSum`, nên ngoài đường G/H/S (ADR-0010).
- Port `EmergencyMute.mute_measurement()` giờ mute `CL_MeasMaster`; tên hàm giữ nguyên. Port `DspController` thêm vai trò `MEASUREMENT_MASTER`.
- Lệnh mute `CL_MeasMaster` cùng dạng với mute Level block trong `device-protocols.md`, vẫn TO VERIFY.
- Mỗi lần mở đường đo cần hai ramp: `CL_MeasMaster` một lần cho cả buổi đo, và kênh `CL_MeasMute` cho từng sweep.

## Phương án đã cân nhắc
- **E-STOP mute từng kênh `CL_MeasMute`.** Tới 57 lệnh, có thể vượt 100 ms (lý do ADR-0017 đã loại cách mute từng kênh loa).
- **Gang các kênh `CL_MeasMute`, hoặc dùng một lệnh mute mọi kênh.** Cần lệnh hoặc chức năng Tesira chưa có trong `device-protocols.md`; phải xác minh trên thiết bị.
- **E-STOP mute kênh đang route trước, các kênh khác sau.** Phức tạp, phải biết route hiện tại ngay trong đường E-STOP, và vẫn phải đo xem có kịp 100 ms không.
- **`CL_MeasMute` một kênh** (phương án (b) của L12). E-STOP gọn, nhưng mất lớp bảo vệ khi router chọn nhầm đích.
