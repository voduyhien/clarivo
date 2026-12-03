# Phase 8 — Báo cáo, đóng gói, phát hành

**Mục tiêu:** sản phẩm cài được, báo cáo nghiệm thu chuyên nghiệp, sẵn sàng dùng ở công trình.
**Tag:** `v1.0.0`

## 8.1 — Ring-out kiểm chứng (bước ⑧) hoàn chỉnh
```
/task 8.1
Use case RingOutVerify trên thiết bị thật: tăng có bảo vệ, phát hiện đỉnh, tự lùi, ghi biên thực tế; UI tương ứng.
```

## 8.2 — Báo cáo PDF
```
/task 8.2
Sinh báo cáo nghiệm thu (HTML template → PDF): thông tin dự án/kỹ sư/logo, mặt bằng, thiết bị, cấu hình đã áp,
RT60, bản đồ lift & STI theo vị trí người nói và kịch bản khán giả, biên dự đoán vs thực tế, bảng đạt/chưa đạt theo
tiêu chí. Ngôn ngữ báo cáo: tiếng Việt và tiếng Anh. Test snapshot cho template.
```

## 8.3 — Đóng gói
```
/task 8.3
Đóng gói engine bằng PyInstaller làm sidecar Tauri; bundle macOS (.dmg, ký + notarize) và Windows (.msi/.exe, ký số);
kiểm tra quyền microphone/mạng trên macOS; GitHub Actions build bản phát hành khi đẩy tag v*.
Kiểm tra giấy phép các thư viện (PortAudio/ASIO, pyroomacoustics…) và ghi vào THIRD_PARTY_NOTICES.
```

## 8.4 — Tài liệu người dùng
```
/task 8.4
Hướng dẫn sử dụng (tiếng Việt): chuẩn bị file Tesira theo template, routing Dante, quy trình 9 bước, xử lý sự cố.
```

## Cổng nghiệm thu
- [ ] Cài trên máy macOS và Windows sạch, chạy trọn một công trình thật
- [ ] Báo cáo được anh Hiển duyệt để đưa khách hàng
- [ ] `/gate 8` kết luận ĐẠT → tag `v1.0.0`
