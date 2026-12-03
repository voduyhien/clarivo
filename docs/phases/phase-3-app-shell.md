# Phase 3 — Thiết kế giao diện, khung ứng dụng, dự án và mặt bằng

**Mục tiêu:** ứng dụng thật đầu tiên: tạo dự án, vẽ phòng chính xác, kết nối, line check — trên phòng ảo và bàn thử.
Giao diện được **thiết kế và duyệt trước** khi viết code.
**Tag:** `v0.3-app` · **Phụ thuộc:** Phase 2 (3.1 làm song song được từ Phase 1).

## 3.1 — Hệ thiết kế và mockup (duyệt trước khi code UI)
```
/task 3.1
Viết docs/spec/ui-design.md: nguyên tắc (công cụ đo lường: mật độ thông tin cao, tối, ít trang trí, số liệu luôn có đơn vị),
design tokens (màu nền/chữ/nhấn, thang màu tuần tự cho dB và STI dùng chung mọi biểu đồ, màu trạng thái đạt/cảnh báo/không đạt
không chỉ dựa vào màu), kiểu chữ (số dùng tabular), lưới, thành phần (bảng, thanh công cụ, panel thuộc tính, wizard, E-STOP).
Trải nghiệm người mới: mẫu phòng, kéo–thả, mặc định thông minh, gợi ý theo ngữ cảnh, trạng thái "còn thiếu gì" ở mỗi bước, hoàn tác mọi thao tác.
Mô tả từng màn hình: Danh sách dự án · Vẽ · Kết nối · Đo · Thiết kế · Kiểm chứng · Báo cáo · chế độ iPad.
Dựng mockup HTML tĩnh trong ui/mockups/ cho 4 màn hình chính (Vẽ, Đo, Thiết kế, iPad) bằng đúng tokens đó.
Anh Hiển duyệt mockup trước khi sang 3.3.
```

## 3.2 — Dự án, lưu trữ, API
```
/task 3.2
adapters/sqlite_repo theo ADR-0008 (thư mục .clarivo: SQLite + ir/*.wav + snapshots), migration, ghi nguyên tử, xuất/nhập zip.
Session + StalenessTracker (dời loa/lobe/zone → số liệu liên quan cần đo lại). Workflow state machine 9 bước.
Undo/redo (command pattern) + tự động lưu. api/ theo ADR-0016: asyncio; mỗi use case chạy trong một worker thread, sự kiện tiến trình
đẩy về vòng lặp asyncio; WebSocket JSON-RPC + sự kiện tiến trình; E-STOP ưu tiên cao nhất, gọi thẳng `SafetyGuard.trip()` không xếp hàng
sau việc khác (kích thích im ≤ 50 ms, lệnh mute Tesira gửi đi ≤ 100 ms kể từ lúc bấm). Mặc định bind 127.0.0.1; chế độ LAN bật rõ ràng,
ghép nối bằng mã PIN, không log mã; client iPad chỉ được E-STOP, bấm Đo, xem kết quả — không đổi mức, áp thiết kế hay chạy ring-out.
Sinh JSON Schema cho UI.
```

## 3.3 — Khung UI
```
/task 3.3
ui/ (Vite + React + TS strict, Zustand, kiểu sinh từ JSON Schema) và app/ (Tauri 2, engine là sidecar). Cài đặt design tokens
và thư viện thành phần theo ui-design.md. Màn hình danh sách dự án, tạo/mở/nhân bản phòng/mẫu dự án, chọn m | ft-in.
`npm run check` (typecheck, ESLint, Vitest) vào CI. Thêm quy ước UI vào CLAUDE.md.
```

## 3.4 — Trình vẽ mặt bằng
```
/task 3.4
Bắt đầu bằng mẫu phòng (ADR-0015) hoặc phòng trống. Bảng công cụ kéo–thả: bàn (chữ nhật, vuông, tròn, oval, chữ U), bảng, bục, vật cản,
khu vực người nói (vẽ đa giác, tự hiện điểm đại diện và hướng mặt). Chọn bàn → "thêm ghế quanh bàn"; ghế hiện hướng mặt và vai trò
(biểu tượng khác nhau cho NGHE và NÓI VÀ NGHE, đổi hàng loạt). Tay nắm kéo để đổi kích thước/xoay, ô số để nhập chính xác.
Bảng "Kiểm tra bản vẽ" liệt kê thiếu sót và cảnh báo, bấm vào thì nhảy tới đối tượng.
Konva: phòng, lưới, snap, thước đo, nhập toạ độ số, căn hàng, DXF nền; dãy ghế thẳng/cung, sửa từng ghế; loa + gán zone (màu theo zone);
MXA920 + lobe (điểm ngắm, độ rộng); vị trí người nói (hướng); điểm đo; lớp bật/tắt; undo/redo qua API.
Chiều cao (ADR-0014): panel thuộc tính sửa cao độ từng đối tượng và hàng loạt; công cụ vẽ FloorRegion (bục, bậc, sàn dốc) và dãy ghế
có "mỗi hàng nâng"; mặt cắt đứng theo đường cắt bất kỳ, hiện góc phủ loa và búp lobe; khung nhìn 3D chỉ xem (three.js), xuất ảnh cho báo cáo.
Hiện vòng tròn EAD quanh vị trí người nói để kỹ sư thấy ghế nào cần trợ giúp. Playwright: vẽ phòng 60 chỗ.
```

## 3.5 — Kết nối và line check
```
/task 3.5
Bước ②: IP Tesira/MXA920, kiểm tra template (liệt kê tag thiếu), bảng ánh xạ lobe→input và zone→output có kiểm tra trùng, chọn DVS,
wizard hiệu chuẩn M23. Bước ③: line check có tiến trình, loa lỗi hiện trên mặt bằng, nền ồn phòng (NC) và từng lobe. E-STOP luôn hiện.
```

## Cổng nghiệm thu
- [ ] Mockup được anh Hiển duyệt; UI thật bám đúng tokens
- [ ] Tạo dự án 2 phòng, vẽ, đóng, mở lại làm tiếp; đánh dấu cần đo lại đúng
- [ ] Line check chạy từ UI trên phòng ảo (CI, Playwright) và trên bàn thử thật
- [ ] `/gate 3` kết luận ĐẠT
