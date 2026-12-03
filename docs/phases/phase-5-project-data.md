# Phase 5 — Dự án, dữ liệu và API

**Mục tiêu:** quản lý dự án nhiều phòng, nhiều ngày; lưu/mở lại; phát hiện số liệu cần đo lại; API cho UI.
**Tag:** `v0.5-project`
**Phụ thuộc:** Phase 2 (có thể làm song song Phase 3–4).

## 5.1 — File dự án
```
/task 5.1
adapters/sqlite_repo/: cài ProjectRepository theo ADR-0008 (thư mục .clarivo: SQLite + ir/*.wav float32 +
snapshots/*.json). Schema có version và migration; xuất/nhập .clarivo.zip. Ghi nguyên tử (không hỏng file khi mất điện giữa chừng).
Contract test với một InMemoryRepository giả. Test migration từ schema v1.
```

## 5.2 — Phiên đo và số liệu cần đo lại
```
/task 5.2
Session (ngày, kỹ sư, điều kiện phòng). Measurement lưu hash hình học các đối tượng liên quan + hash cấu hình Tesira.
Dịch vụ StalenessTracker: khi dời/sửa loa, mic, ghế, coverage → đánh dấu measurement liên quan cần đo lại.
Test: dời 1 loa → chỉ các measurement có loa đó bị đánh dấu.
```

## 5.3 — Wizard state machine
```
/task 5.3
application/workflow.py: máy trạng thái 9 bước (docs/spec/00-overview.md §4), điều kiện vào/ra từng bước,
lưu và khôi phục. Test: không vào bước ⑥ khi ⑤ chưa xong; mở lại dự án quay về đúng bước.
```

## 5.4 — Undo/redo và tự động lưu
```
/task 5.4
Command pattern cho mọi thao tác chỉnh layout; undo/redo; tự động lưu có debounce. Test property: undo sau mọi chuỗi lệnh trả về trạng thái ban đầu.
```

## 5.5 — API WebSocket JSON-RPC
```
/task 5.5
api/: server WebSocket JSON-RPC (websockets + pydantic) mở các use case; luồng sự kiện tiến trình đo; e-stop
ưu tiên cao nhất. Xác thực bằng mã ghép nối cho client LAN (iPad). Sinh JSON Schema để UI sinh kiểu TypeScript.
Test: client giả gọi trọn quy trình trên cấu hình simulation; e-stop dừng phát trong < 100 ms.
```

## Cổng nghiệm thu
- [ ] Tạo dự án 2 phòng, đo ở "ngày 1", đóng, mở lại "ngày 2" làm tiếp đúng bước
- [ ] Đánh dấu cần đo lại hoạt động đúng
- [ ] API e-stop < 100 ms trong test
- [ ] `/gate 5` kết luận ĐẠT
