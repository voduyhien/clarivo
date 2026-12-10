# Tạm dừng Phase 1 ở phần cần phần cứng; làm trước task 3.1

- Ngày: 2026-12-08
- Người quyết định: anh Hiển
- Trạng thái: đã chốt

## Bối cảnh

Phase 1 là cổng đi/dừng (CLAUDE.md §8.7). Phần code có thể làm trên máy gần như đã xong và đã merge (PR #16–#26):
SafetyGuard, DSP, toán vòng hở, script đo, khảo sát MXA920, dự đoán ngưỡng hú, bộ dò hú, ring-out giả lập và ring-out trên Scarlett.

Phần còn lại cần MXA920 và Tesira thật. Anh đang làm ở nhà, chưa có các thiết bị này:

- VERIFIED các lệnh TTP: nhóm A (mute an toàn), G1–G2 (điểm giao, `CL_Master`), C1–C3, và kết nối TTP an toàn
  thứ hai (ADR-0016, quyết định 1.3-Q6). Sau đó Claude Code viết bản TTP thật của `LoopGainController`.
- Đo trên bàn thử thật: 1.4 (H lặp lại ≤ 0,5 dB, chốt cấu hình MXA920 vào ADR-0009), B17 (độ trễ nền và G đo bằng đường thử điện),
  1.5 (ring-out ở 3 cấu hình G), rồi 1.6 nếu 1.5 đạt.
- Chốt Q1–Q9 trong `2026-12-07-task-1.5-open-questions.md`.
- Chốt tên attribute delay điểm giao, tài nguyên DSP, có dùng `CL_Gate` hay không, và độ trễ tổng.

## Quyết định

1. Phase 1 **tạm dừng**, không bỏ. Cổng Phase 1 vẫn phải đạt trước khi làm phần nào dựa vào mô hình `L_z = G·H`.
2. Trong lúc chờ, được làm trước những phần dùng được dù cổng đạt hay trượt, theo thứ tự:
   - **3.1**: hệ thiết kế giao diện và mockup. Phase file đã cho phép làm song song từ Phase 1.
   - **2.1**: phân tích IR theo ISO 3382; **2.2**: STI theo IEC 60268-16; **2.4**: phòng ảo và thiết bị giả.
3. **Chưa làm** trước khi qua cổng: 2.5 (adapter thật), 2.6 (use case đo), toàn bộ Phase 4 (mô hình vòng kín, solver).
   *Mục này đã được thay bằng `2026-12-10-phase2-before-gate.md`: được làm 2.6 trên giả lập và khung 2.5; Phase 4 vẫn chờ cổng.*
4. Nếu cổng Phase 1 trượt: viết ADR phân tích nguyên nhân như phase file yêu cầu, rồi **xem lại** mọi phần đã làm trước theo mục 2
   trước khi đi tiếp.

5. Task 3.1 (anh chốt cùng ngày):
   - Giao diện **tiếng Việt và tiếng Anh**: mọi chuỗi qua khoá i18n; mockup viết tiếng Việt, tiếng Anh thêm ở 3.3.
   - **Chỉ làm giao diện tối.** Token đặt tên theo vai trò, nên thêm giao diện sáng sau này không phải sửa thành phần. Báo cáo PDF luôn nền trắng.
   - Mockup xem bằng file local, kèm một trang artifact riêng tư để anh xem và comment trên iPad.

## Hệ quả

- Màn hình Thiết kế trong mockup 3.1 dựa trên mô hình bốn ma trận (ADR-0010). Nếu cổng trượt, màn hình này phải làm lại.
  Mockup chỉ là HTML tĩnh, nên chi phí làm lại thấp.
- Khi có thiết bị, quay lại Phase 1 theo thứ tự trên trước khi làm thêm việc mới.
