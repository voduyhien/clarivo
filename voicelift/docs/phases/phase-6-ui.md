# Phase 6 — Giao diện

**Mục tiêu:** ứng dụng desktop chuyên nghiệp: quản lý dự án, vẽ mặt bằng chính xác, wizard đo, biểu đồ, chế độ iPad.
**Tag:** `v0.6-ui`
**Phụ thuộc:** Phase 5.5 (API).

## Quy ước UI (thêm vào CLAUDE.md khi bắt đầu phase này)
React 18 + TypeScript strict + Vite; Tauri 2; state: Zustand; mặt bằng: Konva; biểu đồ: uPlot;
kiểm thử: Vitest + Testing Library + Playwright; ESLint + Prettier; `npm run check` = typecheck + lint + test.
Kiểu dữ liệu sinh từ JSON Schema của API — không gõ tay. Giao diện tối mặc định, design tokens tập trung.

## 6.1 — Khung ứng dụng
```
/task 6.1
Tạo ui/ (Vite + React + TS strict) và app/ (Tauri 2) chạy engine Python như sidecar ở chế độ dev.
Design tokens (màu, chữ, khoảng cách, thang màu dB và STI dùng chung), layout chính theo docs/spec/00-overview.md §8:
cây dự án | mặt bằng | thuộc tính, cửa sổ đo phía dưới, thanh quy trình 9 bước. `npm run check` chạy trong CI.
```

## 6.2 — Dự án và phòng
```
/task 6.2
Màn hình danh sách dự án (tạo, mở, nhân bản phòng, mẫu dự án), thông tin dự án, chọn hệ đơn vị m | ft-in.
```

## 6.3 — Trình vẽ mặt bằng
```
/task 6.3
Konva: vẽ phòng, lưới, snap, thước đo, nhập toạ độ số, căn hàng; DXF làm lớp nền (dxf-parser);
công cụ dãy ghế thẳng/cung; đặt loa (hướng chiếu), MXA920 + vẽ đa giác coverage, vị trí người nói (hướng),
điểm đo; lớp bật/tắt; mặt cắt đứng; undo/redo qua API. Test Playwright: vẽ phòng 60 chỗ trong một kịch bản.
```

## 6.4 — Kết nối và ánh xạ kênh
```
/task 6.4
Màn hình bước ②: nhập IP Tesira/MXA920, kiểm tra template (hiện tag thiếu), ánh xạ coverage→input, loa→output
bằng bảng có kiểm tra trùng; chọn DVS; wizard hiệu chuẩn M23.
```

## 6.5 — Wizard đo và biểu đồ
```
/task 6.5
Các màn hình bước ③–⑧: hướng dẫn từng điểm đo, nút Đo, tiến trình, kết quả đạt/chưa đạt trên mặt bằng;
biểu đồ IR, biên độ/pha, RTA, RT60, biên hồi tiếp theo tần số (uPlot); nút E-STOP luôn hiện.
```

## 6.6 — Heatmap và so sánh phương án
```
/task 6.6
Heatmap mức, lift, STI trên mặt bằng; so sánh 2 phương án cạnh nhau; chỉnh tay gain điểm giao và xem biên cập nhật.
```

## 6.7 — Chế độ iPad
```
/task 6.7
Giao diện rút gọn cho tablet qua LAN: ghép nối bằng mã PIN/QR, hiện điểm đo kế tiếp, nút Đo, kết quả, E-STOP.
```

## Cổng nghiệm thu
- [ ] Playwright: tạo dự án → vẽ → đo trên phòng ảo → xem heatmap, chạy xanh trong CI
- [ ] Anh Hiển dùng thử trọn quy trình trên bàn thử và chấm điểm "chuyên nghiệp"
- [ ] `/gate 6` kết luận ĐẠT
