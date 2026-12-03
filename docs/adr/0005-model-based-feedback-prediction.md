# ADR-0005: Dự đoán biên hồi tiếp bằng mô hình ma trận; ring-out chỉ để kiểm chứng

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Quyết định
- Đo H(f): ma trận hàm truyền loa → coverage area (với xử lý MXA920 bị cố định khi đo).
- L(f) = G(f)·H(f), G gồm gain matrix, delay, PEQ, level.
- Biên hồi tiếp(f) = −20·log10(max|λ_i(L(f))|); biên hệ thống = giá trị nhỏ nhất trên dải.
- Solver tìm G thoả mục tiêu lift/STI với ràng buộc biên ≥ mục tiêu (mặc định 6 dB).
- Ring-out có bảo vệ ở bước ⑧ chỉ để kiểm chứng; ghi sai lệch dự đoán – thực tế vào báo cáo.

## Rủi ro
- Xử lý phi tuyến/thay đổi theo thời gian của MXA920 (automix, NLP, AGC, lobe tự động).
  → Phải cố định khi đo và mô hình hoá trường hợp xấu nhất.
- Cổng nghiệm thu giai đoạn 4: sai lệch dự đoán so với ring-out thật ≤ 2 dB trên bàn thử.
