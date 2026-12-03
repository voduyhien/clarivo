# ADR-0013: Diệt rủi ro trước, phát triển theo lát cắt dọc, thiết kế giao diện trước khi code giao diện

- Trạng thái: Đã chấp nhận (thay thứ tự giai đoạn bản 1)
- Ngày: 2026-12-03

## Bối cảnh
Bản 1 để phép thử "mô hình có khớp thực tế không" ở Phase 4, sau ba giai đoạn đầu tư; giao diện tới Phase 6
mới có. Hai rủi ro lớn nhất (âm học và trải nghiệm) bị phát hiện muộn.

## Quyết định
- **Phase 1 là thử nghiệm trên bàn** bằng script tối thiểu: đo H thật, dự đoán, ring-out thật. Cổng đi/dừng.
- Sau đó mỗi giai đoạn là một **lát cắt dọc** chạy được từ UI tới thiết bị (thật hoặc giả lập).
- **Thiết kế giao diện trước**: hệ thiết kế + mockup các màn hình chính được duyệt trước khi viết UI.
- Bộ giả lập vẫn là xương sống kiểm thử (ADR-0007).

## Hệ quả
Anh Hiển cần bàn thử sớm (1 Tesira, 1 MXA920, 4–8 loa chia ≥ 2 zone, M23, DVS).
Code spike nằm ở `spike/`, không import vào `src/`; phần toán đúng sẽ viết lại có test.
