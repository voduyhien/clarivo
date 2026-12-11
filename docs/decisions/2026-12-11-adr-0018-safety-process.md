# ADR-0018: tiến trình an toàn — câu hỏi và quyết định khi thực hiện

- Ngày: 2026-12-11
- Task: Phase 2 · phần E-STOP của task 2.5 (ADR-0016 đến ADR-0019)
- Trạng thái: anh Hiển duyệt plan ngày 2026-12-11, gồm cả đề xuất E1–E4. **E5 chờ anh chốt.**

## Vì sao làm bây giờ

- Test `test_both_mutes_are_sent_within_100_ms_of_a_trip` trượt trên máy macOS 3 nhân của CI. PR #40 phải merge khi CI macOS còn đỏ.
- Chẩn đoán trên CI ngày 2026-12-11, 200 lần nhấn với một luồng giữ GIL:

| Máy | Lớn nhất khi rảnh | P95 khi có luồng giữ GIL | Lớn nhất khi có luồng giữ GIL | Số lần > 100 ms |
|---|---|---|---|---|
| Mac của anh (16 nhân) | 5 ms | 24 ms | 30 ms | 0 |
| CI macOS (3 nhân) | 25–37 ms | 92–95 ms | 106–138 ms | 4–6 |
| CI Windows (4 nhân) | 16 ms | 63 ms | 79 ms | 0 |

- Trên máy CI, riêng `sleep(2 ms)` đã trễ thêm 7–8 ms (máy anh: 0,5 ms). Script chạy riêng, không có test nào khác, mà vẫn vượt. Vậy nguyên nhân là GIL và máy chậm, đúng như ADR-0018 đã dự báo.

## Quyết định

| Mã | Câu hỏi | Quyết định |
|---|---|---|
| E1 | Heartbeat | Mỗi 100 ms; mất 3 nhịp (300 ms) thì tiến trình an toàn gửi hai lệnh mute. Nếu mute nhầm thì là sai về phía an toàn |
| E2 | Sau khi mute vì mất tiến trình chính | Tiến trình an toàn gửi báo cáo (nếu còn pipe) rồi tự thoát. Engine phải khởi tiến trình an toàn mới |
| E3 | Tiến trình an toàn chết | Engine gọi `guard.trip("safety process lost")`: phía DVS im ngay |
| E4 | Ưu tiên hệ điều hành cho tiến trình an toàn | Chưa đặt. Kết quả đo (bên dưới) chưa cần |
| E5 ⏳ | Đóng Clarivo bình thường có mute không? ADR-0018 §3 ghi "tiến trình chính thoát" thì mute | **Đề xuất, code đang làm vậy:** đóng sạch (`Q`) thì không mute, để voice lift của phòng vẫn chạy sau khi kỹ sư tắt Clarivo. Crash, treo, hoặc pipe đóng mà không có `Q` thì vẫn mute. **Chờ anh chốt** |

## Đã làm

- **`EstopSignal`** (port mới): `SafetyGuard.trip()` báo tiến trình an toàn **trước** khi lấy lock của guard, ngay trong luồng gọi `trip()`. Lỗi pipe chỉ ghi log; trip vẫn xong.
- **`application/estop.py`**:
  - `send_mutes` là hàm thuần: gửi hai lệnh theo thứ tự ADR-0017, thử lại theo P2;
  - `EstopReport` có thêm thời điểm lệnh **rời** tiến trình (`*_sent_at_s`), ngoài thời điểm Tesira xác nhận;
  - `EstopReports` giữ báo cáo cho UI.

  Luồng `EmergencyStop` chạy trong tiến trình chính đã bị bỏ.
- **`adapters/safety_process/`**: tiến trình riêng, khởi bằng `spawn` trên macOS và Windows.
  - Có ba pipe một chiều: tín hiệu (`T`, còn `Q` là đóng sạch), heartbeat (`H`) và báo cáo.
  - Nhiều trip tới cùng lúc chỉ gửi một lượt mute.
  - Đóng Clarivo bình thường thì không mute gì (đề xuất E5, chờ anh chốt).
- **`adapters/tesira_ttp/`**:
  - bảng lệnh tập trung `commands.py`: mute `CL_Master` / `CL_MeasMaster`, vẫn **TO VERIFY**;
  - bộ lọc Telnet IAC `telnet.py`: từ chối mọi option (C22);
  - `TesiraSafetyConnection`: mỗi lệnh xong trong 40 ms, nếu không thì raise; mất kết nối thì mở lại ở lần gọi sau; bỏ qua lời chào, dòng echo và dòng publish trước `+OK` / `-ERR`.
- **Giả lập** `adapters/sim/fake_ttp_server.py`: server TCP ở `127.0.0.1`, chạy trên một luồng (mute vào `SimDsp`) hoặc trong một tiến trình riêng (như Tesira thật, dùng cho test thời gian).
- **Bootstrap** `start_safety_system`: chỉ trả về khi tiến trình an toàn đã mở xong phiên TTP. Chưa có Tesira thì không có engine, nên không thể phát âm thanh.
- **Import-linter**: lõi không được import `multiprocessing`.

## Kết quả

Test `test_both_mutes_leave_within_100_ms_while_the_engine_is_busy`: 200 lần trip, có luồng giữ GIL ở tiến trình chính. Thời gian tính từ `trip()` tới lúc lệnh thứ hai rời tiến trình an toàn.

| Máy | Trung vị | P95 | Lớn nhất |
|---|---|---|---|
| Mac của anh, máy rảnh | 0,08 ms | 0,11 ms | 0,20 ms |
| Mac của anh, có luồng giữ GIL | 0,12 ms | 0,16 ms | 0,24 ms |

Trước đây, với luồng trong tiến trình chính, trường hợp xấu nhất trên Mac của anh là 30 ms. Kết quả trên CI macOS và Windows: xem PR.

## Còn mở, cần kiểm trên bàn thử

- Tesira có cho mở phiên TTP thứ hai song song không (ADR-0016).
- Lệnh mute, ký tự kết thúc dòng, và Tesira có echo lệnh không: vẫn TO VERIFY.
- ⚠️ **Nagle và delayed ACK.** Trên server giả, khi chưa tắt Nagle, câu `+OK` thứ hai chờ ACK của câu thứ nhất khoảng 40 ms, và lệnh mute thứ hai bị quá 40 ms. Phía Clarivo đã bật `TCP_NODELAY`, nhưng phía Tesira mình không chỉnh được. Trên bàn thử cần đo thời gian hai lệnh mute liên tiếp. Nếu bị chậm thì có hai cách:
  - gửi liền hai lệnh rồi mới đọc hai câu trả lời; lệnh vẫn đi đúng thứ tự ADR-0017;
  - hoặc nới timeout 40 ms của port.

  Việc này anh quyết.
- Đoạn từ lúc bấm nút trên UI tới `trip()` vẫn đi qua tiến trình chính, nên vẫn tranh GIL (ADR-0018, "Rủi ro"). Đề xuất xử lý ở task 3.2.
- Khi đóng gói bằng PyInstaller (Phase 7), chương trình phải gọi `multiprocessing.freeze_support()` trước.
