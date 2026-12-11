# ADR-0017: Điểm mute của E-STOP phía Tesira

- Trạng thái: Đã chấp nhận; một phần được thay bởi ADR-0019 (lệnh E-STOP cho đường đo gửi tới `CL_MeasMaster`; `CL_MeasMute` mỗi đầu ra router một kênh)
- Ngày: 2026-12-04
- Người quyết định: Hiển
- Bổ sung cho ADR-0016 (chỉ phần "kết nối TTP an toàn gửi mute `CL_Master`"); phần còn lại của ADR-0016 giữ nguyên.
- Nguồn: mục E1 trong `docs/decisions/2026-12-04-task-1.3-open-questions.md` (PR #20)

## Bối cảnh
ADR-0016 quy định: khi E-STOP, kết nối TTP an toàn gửi mute `CL_Master`. Khi làm task 1.3, em thấy lệnh đó không làm im
đường đo:
- Kích thích đo S và H đi `CL_MeasRouter` → `CL_ZoneSum_<k>`, tức là vào **sau** `CL_Master` (`docs/spec/tesira-template.md` §1).
- Kích thích tới loa giả người nói đi `CL_MeasRouter` → `CL_TalkerOut`, không qua `CL_Master`.

Vậy nếu bấm E-STOP lúc đang đo mà chỉ mute `CL_Master`, Tesira vẫn đưa kích thích ra loa. Lúc đó chỉ còn phía DVS (im ở block
kế tiếp) bảo vệ. Nếu DVS hoặc PC treo, không còn lớp bảo vệ nào.

## Quyết định
- Template thêm khối **`CL_MeasMute`** (Level, đủ số kênh) **ngay sau `CL_MeasRouter`**. Khối này nằm trên mọi đầu ra của router:
  tới từng `CL_ZoneSum_<k>`, tới từng kênh loa nếu router đưa thẳng tới loa, và tới `CL_TalkerOut`.
- Khi E-STOP, kết nối TTP an toàn gửi **hai** lệnh mute, theo thứ tự:
  1. `CL_Master`: nhánh voice lift, bao gồm đường thử G (`CL_GTestIn` nằm trước `CL_InGain`);
  2. `CL_MeasMute`: mọi đường kích thích đo.
- Ngân sách của ADR-0016 giữ nguyên: lệnh mute đầu tiên gửi đi ≤ 100 ms kể từ lúc bấm, và cả hai lệnh phải xong trong ngân sách đó.
- Khi vận hành bình thường, `CL_MeasMute` mute; chỉ bỏ mute trong lúc đo.
- Snapshot an toàn (`docs/bench/device-commands-1.3.md` E1) gồm `CL_Master` mute và `CL_MeasMute` mute.

## Hệ quả
- Một khối Level thêm vào template; bước ② (kiểm tag) phải kiểm `CL_MeasMute` và số kênh của nó.
- `CL_MeasMute` nằm trước `CL_ZoneSum`, nên ngoài đường G/H/S: nó không làm đổi S, H hay G (ADR-0010).
- Hai lệnh thay vì một: thời gian gửi tăng thêm một lượt trên phiên TTP an toàn. Cần đo trên bàn thử cùng mục A2.
- Lệnh mute `CL_MeasMute` cùng dạng với mute Level block trong `docs/spec/device-protocols.md`, vẫn TO VERIFY.
- Trong task 1.3 (chưa có kết nối TTP an toàn, quyết định 1.3-Q6), script in hướng dẫn mute `CL_MeasMute` và `CL_Master` bằng tay.
  File bàn thử chưa có khối này thì bỏ chọn mọi đầu ra của `CL_MeasRouter`.

## Phương án đã cân nhắc
- **Mute `CL_Master` và mọi `CL_SpkLevel_<j>` cùng `CL_TalkerOut`.** Không đổi template, nhưng với tối đa 40 kênh loa thì phải gửi
  tới khoảng 42 lệnh, dễ vượt ngân sách 100 ms.
- **Đưa điểm vào kích thích lên trước `CL_Master`.** Mute `CL_Master` khi đó đủ cho đường zone. Nhưng S và H sẽ chứa cả Master, làm
  đổi định nghĩa ma trận (ADR-0010), và vẫn sót đường `CL_TalkerOut`.
- **Chỉ dựa vào phía DVS** (im ở block kế tiếp). Không bảo vệ được khi PC hoặc DVS treo, trái với CLAUDE.md §6.
