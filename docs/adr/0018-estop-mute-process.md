# ADR-0018: Gửi lệnh mute E-STOP từ một tiến trình riêng

- Trạng thái: Đã chấp nhận (anh Hiển, 2026-12-10)
- Ngày: 2026-12-10
- Người quyết định: Hiển
- Thay thế: phần "E-STOP" của ADR-0016, chỉ ở chỗ lệnh mute Tesira được gửi từ đâu. Thứ tự, điểm mute (ADR-0017) và ngân sách thời gian giữ nguyên.
- Nguồn: câu E1 ngày 2026-12-10; anh chọn phương án (a)

## Bối cảnh

ADR-0016 đặt hai ngân sách: kích thích im ≤ 50 ms, và hai lệnh mute Tesira gửi đi ≤ 100 ms kể từ lúc bấm E-STOP.
Hiện nay luồng `EmergencyStop` chạy **trong cùng tiến trình Python** với phần đo, phân tích và API.
Khi `SafetyGuard.trip()` được gọi, luồng này thức dậy và gửi `mute_voice_lift()` rồi `mute_measurement()` qua kết nối an toàn.

Python chỉ cho một luồng chạy tại một thời điểm (GIL). Nếu một luồng khác đang tính toán, ví dụ deconvolution hay phân tích IR, thì
luồng E-STOP phải chờ tới lượt mỗi khi cần chạy: lúc thức dậy, và trước, giữa, sau mỗi lệnh gửi qua mạng.
Test `test_both_mutes_are_sent_within_100_ms_of_a_trip` mô phỏng đúng tình huống đó:

| Máy | Lần chậm nhất |
|---|---|
| Máy của anh Hiển | khoảng 30 ms |
| Máy ảo macOS của GitHub, 5 lần chạy | 3 lần vượt (106,6; 108,9; 118,4 ms), 2 lần đạt |

Như vậy ngân sách an toàn phụ thuộc vào việc máy rảnh hay bận. CLAUDE.md §6 không chấp nhận điều đó cho đường E-STOP.

## Quyết định

1. **Tiến trình an toàn riêng.** Một tiến trình hệ điều hành riêng (gọi là *safety process*) giữ kết nối TTP an toàn (ADR-0016)
   và là nơi **duy nhất** gửi hai lệnh mute E-STOP, theo thứ tự của ADR-0017: `CL_Master` rồi `CL_MeasMaster` (ADR-0019 thay `CL_MeasMute` bằng `CL_MeasMaster`).
   Tiến trình này không làm gì khác, nên không phải tranh GIL với phần đo, phân tích hay API.
2. **Báo E-STOP sang tiến trình an toàn ngay trong `trip()`.** `SafetyGuard.trip()` ghi một byte vào một đường ống (pipe)
   tới tiến trình an toàn, ngay trong luồng đang gọi `trip()`. Không cần đánh thức luồng nào khác.
   Ghi một byte vào pipe chỉ là một lời gọi hệ thống ngắn, nên đây là đoạn duy nhất của đường E-STOP còn chạy trong tiến trình chính.
3. **Tiến trình chính chết hoặc treo thì mute.**
   - Pipe bị đóng (tiến trình chính thoát hoặc crash): tiến trình an toàn gửi hai lệnh mute ngay.
   - Tiến trình chính ngừng gửi nhịp sống (heartbeat), với chu kỳ đề xuất 100 ms và mất 3 nhịp liên tiếp: cũng gửi hai lệnh mute.
   Như vậy đường E-STOP có thêm lớp bảo vệ mà CLAUDE.md §6 yêu cầu: mất kết nối hoặc lỗi không xử lý được thì mute.
4. **Báo kết quả về tiến trình chính.** Tiến trình an toàn gửi lại một `EstopReport` cho mỗi lần E-STOP, theo đúng ngữ nghĩa
   hiện nay (DSP đã xác nhận hai lệnh mute chưa; thử lại theo quyết định P2 của task 2.3).
   Giao diện vẫn nhận báo cáo này qua `EmergencyStop` như cũ.
5. **Kiến trúc.**
   - Port `EmergencyMute` giữ nguyên.
   - Tiến trình an toàn là một adapter: `adapters/tesira_ttp/` cho thiết bị thật, `adapters/sim/` cho bộ giả lập.
     Lõi thuần không import `multiprocessing` hay `subprocess` (CLAUDE.md §2).
   - `application` chỉ thấy một port nhỏ, kiểu `EstopSignal.signal(reason)`, không chặn. Bootstrap nối port này vào `SafetyGuard`.
6. **Ngân sách và test.**
   - Ngân sách 100 ms tính từ `trip()` tới lúc lệnh thứ hai rời tiến trình an toàn. Không nới.
   - Test thời gian chạy trong lúc tiến trình chính có luồng giữ GIL. Test này phải đạt ổn định trên cả ba hệ điều hành của CI.

## Hệ quả

- Thực hiện cùng phần khung của task 2.5, vì kết nối TTP an toàn nằm ở đó.
  Trước khi làm có plan riêng; đổi `EmergencyStop` và `SimEmergencyMute` cho khớp.
- Bộ giả lập: `SimEmergencyMute` hiện dùng chung khoá với `SimDsp` trong bộ nhớ. Bản chạy trong tiến trình riêng sẽ nói chuyện với `SimDsp`
  qua một kênh kiểu TTP giả, giống hệt thiết bị thật. Cách này cũng kiểm được phần truyền dẫn.
- Thêm một tiến trình phải khởi động, giám sát và dừng cùng engine (sidecar của Tauri, ADR-0003).
- Nếu tiến trình an toàn chết thì E-STOP phía Tesira không còn, nên engine phải:
  - không cho phát âm thanh khi tiến trình an toàn chưa sẵn sàng hoặc đã mất;
  - ngay lập tức trip phía âm thanh (DVS im ở block kế tiếp).

## Rủi ro và việc cần xác minh

- **Từ lúc bấm tới `trip()`.** Lệnh E-STOP từ giao diện vẫn phải qua tiến trình chính (WebSocket, asyncio) trước khi tới `trip()`.
  Đoạn này vẫn tranh GIL. Hướng xử lý về sau: Tauri (Rust) gửi thẳng tín hiệu E-STOP tới tiến trình an toàn, không qua Python.
  Việc này đề xuất trong task 3.2.
- **Tesira có cho mở phiên TTP thứ hai không** (đã có trong ADR-0016): vẫn phải xác minh trên bàn thử.
- **Ưu tiên của tiến trình an toàn.** Có thể đặt độ ưu tiên cao hơn cho tiến trình này (nice trên macOS và Linux, priority class trên Windows).
  Đo trước rồi mới quyết.

## Phương án đã cân nhắc

- **Giữ thiết kế hiện tại; đặt yêu cầu tối thiểu cho máy chạy Clarivo** (phương án b).
  - Đơn giản.
  - Nhưng ngân sách an toàn vẫn phụ thuộc tải của máy, và không kiểm được trong CI.
- **Viết phần gửi mute bằng Rust ngay trong Tauri.**
  - Không có GIL.
  - Nhưng phải viết lại phần TTP và logic thử lại bằng ngôn ngữ thứ hai, nên khó kiểm thử chung với contract test Python.
  - Có thể làm sau, cho riêng đoạn "bấm → báo E-STOP".
- **Giảm `sys.setswitchinterval`** để luồng E-STOP được chạy sớm hơn. Chỉ giảm được độ trễ chứ không bảo đảm được, và làm chậm cả chương trình.

## Đã thực hiện (2026-12-11)

- Theo đúng quyết định trên; chi tiết, kết quả đo và các câu E1–E4 ở `docs/decisions/2026-12-11-adr-0018-safety-process.md`.
- **Sửa đổi §3 (E5, anh đồng ý 2026-12-11):** đóng Clarivo **bình thường** không mute gì, để voice lift của phòng vẫn chạy sau khi kỹ sư tắt Clarivo. Chỉ khi engine mất (pipe đóng mà không có lệnh đóng sạch, hoặc mất heartbeat) thì mới mute.
- **Sửa đổi §6 (2026-12-11):** CI chỉ còn chạy trên macOS và Windows (anh Hiển quyết, PR #41), nên "ba hệ điều hành" đổi thành hai.
- Sau review (2026-12-12): `reset()` bị từ chối khi tiến trình an toàn không sẵn sàng; tiến trình an toàn theo dõi cả phiên TTP (mất phiên thì trip và mở lại phiên). Chi tiết ở file quyết định.
- **Sửa đổi §3 (E1, anh đồng ý 2026-12-12):** mất heartbeat **1 s** (10 nhịp × 100 ms) mới mute, thay vì 3 nhịp (300 ms). Lý do: một lệnh C giữ GIL 240 ms đã đủ làm mute nhầm (review B4).
- **Bổ sung đường bấm thẳng (anh Hiển chọn 2026-12-13, task 3.2):** xử lý rủi ro "từ lúc bấm tới `trip()`" ở trên.
  - Số đo: đi qua API thì E-STOP tới `trip()` mất 14–96 ms khi engine có 3 luồng Python bận, vượt ngân sách 50 ms; máy rảnh thì dưới 1 ms.
  - Tiến trình an toàn mở thêm một cổng WebSocket chỉ trên `127.0.0.1`.
    - Đăng nhập bằng token của laptop; chỉ nhận `estop.trip`.
    - Nhận lệnh bấm thì báo engine trước (guard trip, âm thanh im), rồi gửi hai lệnh mute.
  - Giao diện trên laptop gửi mỗi lần bấm tới **cả** cổng này **và** API; cổng lấy từ `server.info`.
  - iPad vẫn bấm qua API: Wi-Fi vốn không bảo đảm được thời gian.
  - Test: 50 lần bấm từ một tiến trình riêng trong khi engine có 3 luồng giữ GIL; lần nào hai lệnh mute cũng gửi đi trong 100 ms kể từ lúc bấm.
  - Phương án "Tauri (Rust) gửi" không cần nữa cho đoạn này.
  - **Phần được bảo đảm và phần còn mở (review PR 4, S3):**
    - Bảo đảm: hai lệnh mute Tesira gửi đi ≤ 100 ms kể từ lúc bấm, kể cả khi engine bận. Mute `CL_MeasMaster` chặn mọi kích thích đo ngay trong Tesira (ADR-0019).
    - Chưa bảo đảm khi engine bận: card DVS im trong 50 ms. Guard của engine vẫn trip trong một luồng của engine, nên vẫn tranh GIL. **Câu hỏi cho anh Hiển:** coi mute `CL_MeasMaster` ≤ 100 ms là đủ cho yêu cầu "kích thích im", hay phải tìm cách bảo đảm 50 ms phía DVS?
  - Một lần bấm có thể cho hai lượt mute và hai báo cáo, khi lệnh qua API tới guard trước. Lệnh mute lặp lại không gây hại; giao diện phải chấp nhận hai báo cáo.
