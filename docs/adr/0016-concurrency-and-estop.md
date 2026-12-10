# ADR-0016: Mô hình đồng thời và E-STOP

- Trạng thái: Đã chấp nhận; điểm mute E-STOP được bổ sung bởi ADR-0017; nơi gửi lệnh mute thay bằng ADR-0018
- Ngày: 2026-12-03
- Người quyết định: Hiển
- Nguồn: quyết định C23 trong `docs/decisions/2026-12-03-review-0.1.md`

## Bối cảnh
Rà soát 0.1 (mục C23) chỉ ra chưa có quyết định port và use case chạy đồng bộ hay bất đồng bộ. Điều này quyết định
cách E-STOP và bộ dò hồi tiếp ngắt một phép đo hoặc một lần ring-out đang chạy. `api/` cần asyncio cho WebSocket,
trong khi lõi thuần không được phụ thuộc asyncio (CLAUDE.md §2, contract import-linter "Pure core has no I/O libraries").

## Quyết định
- **domain, dsp, model**: thuần, đồng bộ.
- **ports và use case**: **đồng bộ, chặn, huỷ được**. Thao tác dài nhận `CancelToken` và callback tiến trình.
- **api/** dùng asyncio; mỗi use case chạy trong một worker thread; sự kiện tiến trình được đẩy về vòng lặp asyncio.
- **AudioIO** có hai thao tác:
  - `play_and_record(...)`: chặn, huỷ được;
  - `monitor(channels, on_block, cancel)`: cho ring-out và dò hồi tiếp.
- **E-STOP**:
  - `SafetyGuard.trip()` an toàn luồng, dùng `threading.Event` (được phép trong `application`).
  - Adapter âm thanh kiểm cờ ở **mỗi block** và phát im lặng.
  - Đồng thời, một **kết nối TTP riêng cho an toàn** (không qua hàng đợi lệnh thường) gửi mute `CL_Master` (ADR-0017 thêm đường đo; ADR-0019: `CL_MeasMaster`).
  - Ngân sách: kích thích im ≤ 50 ms; lệnh mute Tesira gửi đi ≤ 100 ms kể từ lúc bấm.
- **Bộ dò hồi tiếp** chạy trên các block thu được, gọi `trip()` khi phát hiện.
- Lõi thuần (domain, dsp, model, ports, application) không import `asyncio` hay `socketserver` (quyết định C22, ép bằng import-linter).

## Hệ quả
- Use case viết và kiểm thử như code tuần tự thông thường; huỷ và tiến trình đi qua `CancelToken` và callback.
- Độ trễ E-STOP phía âm thanh bị chặn trên bởi kích thước block của AudioIO: block phải đủ ngắn để đạt ≤ 50 ms.
- Adapter Tesira giữ hai kết nối: kết nối lệnh thường (có hàng đợi) và kết nối an toàn chỉ dùng cho mute khẩn.
- Phase 1 task 1.0 làm bản SafetyGuard tối thiểu (giới hạn mức, ramp, E-STOP); Phase 2.3 thêm dò hồi tiếp và tích hợp ports;
  Phase 3.2 nối E-STOP từ api/ (laptop và iPad) vào `trip()`.

## Rủi ro và việc cần xác minh
- Tesira có cho mở thêm một phiên TTP song song cho kết nối an toàn hay không, và lệnh mute trên phiên đó có bị trễ
  bởi phiên kia hay không — xác minh trên bàn thử ở Phase 1 (đã thêm vào cổng nghiệm thu phase-1).
- Ngân sách 50 ms / 100 ms cần test đo thời gian trên bộ giả lập (Phase 2.3) và đo trên bàn thử.

## Phương án đã cân nhắc
- Toàn bộ async (ports và use case dùng `async def`) — kéo asyncio vào lõi thuần, khó kiểm thử, trái với ranh giới của ADR-0001.
- E-STOP chỉ qua hàng đợi lệnh Tesira thường — có thể bị chặn sau lệnh đang chờ hoặc đang timeout; không đảm bảo ngân sách thời gian.
