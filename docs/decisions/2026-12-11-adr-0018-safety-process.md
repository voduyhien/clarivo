# ADR-0018: tiến trình an toàn — câu hỏi và quyết định khi thực hiện

- Ngày: 2026-12-11
- Task: Phase 2 · phần E-STOP của task 2.5 (ADR-0016 đến ADR-0019)
- Trạng thái: anh Hiển duyệt plan ngày 2026-12-11, gồm cả đề xuất E1–E4. E5 anh đồng ý ngày 2026-12-11.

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
| E1 | Heartbeat | Mỗi 100 ms; mất 10 nhịp (**1 s**) thì tiến trình an toàn gửi hai lệnh mute. Ban đầu là 3 nhịp (300 ms); anh đổi thành 1 s ngày 2026-12-12, sau review B4 (xem dưới) |
| E2 | Sau khi mute vì mất tiến trình chính | Tiến trình an toàn gửi báo cáo (nếu còn pipe) rồi tự thoát. Engine phải khởi tiến trình an toàn mới |
| E3 | Tiến trình an toàn chết | Engine gọi `guard.trip("safety process lost")`: phía DVS im ngay |
| E4 | Ưu tiên hệ điều hành cho tiến trình an toàn | Chưa đặt. Kết quả đo (bên dưới) chưa cần |
| E5 | Đóng Clarivo bình thường có mute không? ADR-0018 §3 ghi "tiến trình chính thoát" thì mute | Đóng sạch (`Q`) thì không mute, để voice lift của phòng vẫn chạy sau khi kỹ sư tắt Clarivo. Crash, treo, hoặc pipe đóng mà không có `Q` thì vẫn mute (anh đồng ý 2026-12-11) |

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
  - Đóng Clarivo bình thường thì không mute gì (E5).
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

## Sửa sau review (2026-12-12)

Reviewer kết luận "cần sửa": 3 lỗi chặn, 6 lỗi nên sửa, 20 đột biến (3 sống sót). Đã sửa:

- **B1, mất tiến trình an toàn nhưng vẫn reset được.** Trước đây, tiến trình an toàn chết thì guard trip, nhưng `reset()` vẫn mở lại guard; E-STOP sau đó không mute được Tesira. Bây giờ `SafetyGuard.reset()` từ chối (`SafetyProcessNotReadyError`) khi tiến trình an toàn không chạy, không trả lời, hoặc không có phiên tới Tesira. Engine còn gửi một báo cáo "chưa xác nhận" để UI báo tắt ampli.
- **B2, engine thoát mà không gọi `close()` thì không mute.** Khi một lỗi không bắt hoặc `sys.exit()` làm engine thoát, `multiprocessing` kết thúc tiến trình con (daemon) trước khi nó kịp thấy pipe đóng. Bây giờ engine có một hook `atexit` chạy trước hook của `multiprocessing`: nó đóng pipe mà không gửi `Q`, rồi chờ tiến trình an toàn mute xong. Tiến trình an toàn bỏ qua Ctrl+C. Test chạy một engine trong tiến trình con và cho nó thoát vì lỗi, rồi vì `sys.exit`: cả hai trường hợp đều mute đúng thứ tự.
- **B3, phiên TTP bị đóng lúc đang rảnh chỉ bị phát hiện khi có E-STOP.** Reviewer đo được: Tesira đóng phiên, sau đó bấm E-STOP thì `CL_Master` đi ra ở +101 ms, **sau** `CL_MeasMaster`, tức là vượt ngân sách và sai thứ tự. Bây giờ tiến trình an toàn chờ cả trên socket TTP:
  - Tesira đóng phiên thì biết ngay, báo engine (guard trip), và mở lại phiên ngay, rồi cứ 0,5 s thử lại;
  - có phiên lại thì engine cho reset.
  - TCP keepalive (1 s, 1 s, 3 lần) phát hiện phiên chết im lặng (rút cáp) trong khoảng 4 s. Muốn nhanh hơn thì cần một lệnh TTP để thăm dò, mà lệnh đó chưa có trong `device-protocols.md`.
- **B5, `trip()` có thể bị kẹt.** Với tiến trình an toàn bị treo, sau 13 107 lần trip thì pipe đầy và `trip()` bị chặn. Bây giờ chỉ gửi `T` khi chưa có `T` nào đang chờ báo cáo, nên pipe không thể đầy. Ngoài ra, tiến trình an toàn trả lời mỗi heartbeat; im lặng 1 s thì engine coi nó là treo (trip, không cho reset).
- **B6:** một trip chen vào lúc đang `close()` vẫn được mute. Sau `Q`, tiến trình an toàn còn đọc tiếp tới khi pipe đóng (tối đa 1 s).
- **B7:** tiến trình an toàn gặp lỗi bất ngờ thì mute trước, rồi mới thoát.
- **B8, đồng hồ.** Trên Windows, Python 3.12 đọc `time.monotonic` theo nhịp 15,6 ms; số đo CI Windows hôm 2026-12-11 đúng là bị làm tròn 0/16/31 ms. Mọi mốc thời gian E-STOP chuyển sang `time.perf_counter`. Trên Windows đó là QueryPerformanceCounter, dùng chung cho mọi tiến trình.
- **B9:** phần đàm phán Telnet và lời chào được xử lý ngay khi mở phiên, không để rơi vào 40 ms của E-STOP đầu tiên.
- **Gửi heartbeat đầu tiên ngay** khi tiến trình an toàn sẵn sàng.
- **Test mới:**
  - B1, B2, B3, B5 (chỉ trên macOS/POSIX), B6;
  - rút hết tin nhắn đang chờ trong pipe (đột biến M8);
  - trả lời từ chối Telnet (đột biến M11);
  - engine sống mà rảnh 0,9 s thì không bị mute (đột biến M10).
- Vị trí code: tiến trình an toàn nằm ở `adapters/safety_process/`, không chia vào `tesira_ttp/` và `sim/` như ADR-0018 §5 viết. Kết nối TTP và server giả vẫn nằm ở hai thư mục đó.

**E1, đổi thành 1 s (anh đồng ý 2026-12-12).** Reviewer đo được: một lệnh C giữ GIL khoảng 240 ms là đủ làm hết 300 ms heartbeat. Ví dụ `pow(3, 3_000_000)` mất 237 ms; `sorted` 5 triệu số mất 860 ms. Tiến trình an toàn khi đó mute Tesira và thoát (E2), engine phải khởi lại. Trong engine thật, `json.dumps` các ma trận lớn ở `api/` có thể gây ra đúng chuyện này.
- Engine bị treo thì cũng không phát được sweep: PortAudio hết dữ liệu sẽ phát im lặng. Vì vậy nới timeout lên khoảng 1–2 s ít ảnh hưởng tới an toàn.
- Anh quyết: **1 s** (10 nhịp × 100 ms). Nhịp gửi vẫn 100 ms.

## Còn mở, cần kiểm trên bàn thử

- Tesira có cho mở phiên TTP thứ hai song song không (ADR-0016).
- Lệnh mute, ký tự kết thúc dòng, và Tesira có echo lệnh không: vẫn TO VERIFY.
- ⚠️ **Nagle và delayed ACK.** Trên server giả, khi chưa tắt Nagle, câu `+OK` thứ hai chờ ACK của câu thứ nhất khoảng 40 ms, và lệnh mute thứ hai bị quá 40 ms. Phía Clarivo đã bật `TCP_NODELAY`, nhưng phía Tesira mình không chỉnh được. Trên bàn thử cần đo thời gian hai lệnh mute liên tiếp. Nếu bị chậm thì có hai cách:
  - gửi liền hai lệnh rồi mới đọc hai câu trả lời; lệnh vẫn đi đúng thứ tự ADR-0017;
  - hoặc nới timeout 40 ms của port.

  Việc này anh quyết.
- Đoạn từ lúc bấm nút trên UI tới `trip()` vẫn đi qua tiến trình chính, nên vẫn tranh GIL (ADR-0018, "Rủi ro"). Đề xuất xử lý ở task 3.2.
- Khi đóng gói bằng PyInstaller (Phase 7), chương trình phải gọi `multiprocessing.freeze_support()` trước.
