# Làm Phase 3 trước cổng Phase 1 và cổng Phase 2

- Ngày: 2026-12-13
- Người quyết định: anh Hiển
- Trạng thái: đã chốt (mục 1–3, P2–P5); P1 đang chờ anh chốt
- Bổ sung cho: `2026-12-08-phase1-pause-ui-first.md` và `2026-12-10-phase2-before-gate.md`

## Bối cảnh

Hiện chưa có hệ thống thật (MXA920, Tesira, card Dante), nên các phần sau phải chờ:
- phần còn lại của Phase 1;
- cổng Phase 2 ("chạy 2.6 trên bàn thử thật");
- phần kiểm trên bàn thử của task 2.5 (phiên TTP thứ hai, các lệnh TO VERIFY).

Task 2.6 và đường E-STOP của task 2.5 đã chạy được trên bàn thử giả lập (PR #36–#42). Task 3.1 (mockup) đã merge ở PR #28 nhưng anh chưa duyệt.

## Quyết định

1. **Được làm task 3.2–3.5 trên bàn thử giả lập**, trước cổng Phase 1 và cổng Phase 2. Thứ tự: 3.2 trước, vì giao diện cần API.
2. **Màn hình Thiết kế và toàn bộ Phase 4 vẫn chờ cổng Phase 1** (quyết định 2026-12-08). Trong máy trạng thái quy trình, bước ⑦ bị khoá với lý do ghi rõ.
3. **Task 3.3 chờ anh duyệt mockup** và chốt U1–U12 trong `docs/spec/ui-design.md`, như phase file yêu cầu.
4. Nếu cổng Phase 1 trượt, xem lại phần này cùng các phần khác, theo mục 4 của quyết định 2026-12-08.

## Câu hỏi của task 3.2

Anh chốt P2–P5 ngày 2026-12-13. P1 chưa chốt: code làm theo đề xuất, anh chốt khác thì sửa.

| Mã | Câu hỏi | Quyết định |
|---|---|---|
| P1 | Thay đổi nào làm số đo nào cần đo lại | **Chờ anh chốt.** Đề xuất ở bảng P1 bên dưới |
| P2 | Dự án lưu ở đâu | **Đã chốt:** mỗi dự án là một thư mục `.clarivo`. Thư mục gốc mặc định là `Documents/Clarivo/`. Danh sách dự án gồm các thư mục `.clarivo` trong đó, cộng danh sách "mở gần đây". Mở được dự án ở bất kỳ thư mục nào |
| P3 | Undo có giữ qua lần đóng dự án không | **Đã chốt:** không. Chỉ trong phiên làm việc, tối đa 200 bước. Số đo không undo được; xoá số đo phải hỏi lại |
| P4 | Điều kiện phòng của một phiên đo | **Đã chốt:** cửa mở/đóng, điều hoà bật/tắt, số người trong phòng, ghi chú tự do. Ngày giờ và kỹ sư ghi tự động |
| P5 | PIN chế độ LAN | **Đã chốt:** 6 số, đổi mỗi lần bật LAN, hết hạn khi tắt LAN; tối đa 2 iPad; nhập sai 5 lần thì khoá 1 phút. Làm ở PR 4 |

**Còn mở (P2):** `Documents` thường nằm trong OneDrive (Windows) hoặc iCloud Drive (macOS). Đồng bộ một file SQLite đang mở có thể làm hỏng file. Chờ anh chọn có cảnh báo khi thư mục gốc nằm trong thư mục đồng bộ hay không.

**Bảng P1, thay đổi nào làm số đo nào cần đo lại:**

| Thay đổi | Số đo cần đo lại |
|---|---|
| Dời hoặc đổi loa, hoặc đổi zone z | S và H của zone z |
| Dời MXA920, hoặc đổi lobe l | H và M của lobe l |
| Dời người nói t | D, M và R của t |
| Dời ghế hoặc điểm đo p | D và S tại p |
| Đổi tường, trần, sàn, bàn, bảng, vật cản | Mọi số đo âm học của phòng (chỉ cảnh báo, không xoá) |
| Đổi cấu hình Tesira (ánh xạ kênh) | Line check, và mọi số đo đi qua kênh đó |
| Đổi tên hoặc ghi chú | Không số đo nào |
