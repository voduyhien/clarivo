# Làm task 2.6 và khung 2.5 trước cổng Phase 1

- Ngày: 2026-12-10
- Người quyết định: anh Hiển
- Trạng thái: đã chốt
- Thay thế: mục 3 của `2026-12-08-phase1-pause-ui-first.md` (các mục khác giữ nguyên)

## Bối cảnh

Quyết định 2026-12-08 cho làm trước cổng Phase 1 các task 3.1, 2.1, 2.2 và 2.4. Quyết định đó chưa cho làm 2.5 (adapter thật) và 2.6 (use case đo).
Task 2.4 đã xong: phòng ảo (#34) và bàn thử giả lập trong bộ nhớ (#35). Có bàn thử giả lập này thì chạy được toàn bộ use case đo trong CI, không cần Tesira, MXA920 hay card Dante.

Anh vẫn chưa có thiết bị. Các phần dưới đây dùng được dù cổng đạt hay trượt:
- line check;
- hiệu chuẩn loa giả;
- đo D, M, S và H;
- chọn điểm đo và vị trí người nói;
- phần truyền dẫn TCP/Telnet tới Tesira.

## Quyết định

1. **Được làm task 2.6 trên bàn thử giả lập:**
   - mọi use case đo và test tích hợp trên phòng ảo;
   - cổng Phase 2 ("chạy 2.6 trên bàn thử thật") vẫn phải chờ thiết bị.
2. **Được làm phần khung của task 2.5:**
   - kết nối TCP, Telnet IAC, hàng đợi lệnh, timeout, kết nối lại, kết nối an toàn riêng;
   - test với server giả chạy local;
   - mọi lệnh thiết bị vẫn TO VERIFY hoặc báo `NotVerified` cho tới khi kiểm trên thiết bị thật (CLAUDE.md §7).
3. **Phase 4** (mô hình vòng kín, solver) vẫn chờ cổng Phase 1.
4. **Nếu cổng Phase 1 trượt:** xem lại 2.5 và 2.6 cùng các phần khác, theo mục 4 của quyết định 2026-12-08.

## Hệ quả

- Kế hoạch task 2.6 gồm 4 PR:
  1. nền tảng;
  2. line check và nền ồn;
  3. đo bốn ma trận và hiệu chuẩn loa giả;
  4. chọn điểm đo và vị trí người nói, kèm test tích hợp.
- Các câu hỏi mở L1–L11 ghi trong `2026-12-10-task-2.6-open-questions.md` khi bắt đầu làm.
- Khi có thiết bị, vẫn quay lại Phase 1 trước, theo thứ tự trong quyết định 2026-12-08.
