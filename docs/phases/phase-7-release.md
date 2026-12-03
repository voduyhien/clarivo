# Phase 7 — Đóng gói và phát hành

**Mục tiêu:** cài được trên máy sạch, dùng được bởi kỹ sư khác ngoài anh Hiển.
**Tag:** `v1.0.0`

## 7.1 — Đóng gói
```
/task 7.1
Engine → PyInstaller sidecar; Tauri bundle macOS (.dmg, ký + notarize) và Windows (.msi, ký số); quyền microphone/mạng nội bộ trên macOS;
GitHub Actions build khi đẩy tag v*. Rà giấy phép thư viện (PortAudio/ASIO SDK, pyroomacoustics…) → THIRD_PARTY_NOTICES.
```

## 7.2 — Độ bền
```
/task 7.2
Kiểm thử lỗi: rút mạng giữa lúc đo, Tesira khởi động lại, DVS mất kênh, file dự án hỏng một phần, hết đĩa. Mọi trường hợp: dừng an toàn,
thông báo rõ việc cần làm, không mất dữ liệu đã đo. Nhật ký chẩn đoán xuất được một file để gửi hỗ trợ.
```

## 7.3 — Tài liệu người dùng
```
/task 7.3
Hướng dẫn (tiếng Việt, tiếng Anh): dựng file Tesira theo template (kèm file mẫu), cấu hình MXA920 Steerable Coverage, routing Dante,
quy trình 9 bước, xử lý sự cố, giải thích các chỉ số (EAD, biên, regeneration, STI) cho người không chuyên.
```

## Cổng nghiệm thu
- [ ] Cài trên macOS và Windows sạch, một kỹ sư khác tự làm được một phòng theo tài liệu
- [ ] Đã tra nhãn hiệu "Clarivo" và có ý kiến luật sư về bằng sáng chế liên quan trước khi bán
- [ ] `/gate 7` kết luận ĐẠT → tag `v1.0.0`
