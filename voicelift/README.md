# VoiceLift Tuner

Phần mềm đo, tính toán và nghiệm thu hệ thống **voice lift** dùng Shure MXA920 + Biamp Tesira,
với biên hồi tiếp được dự đoán bằng mô hình ma trận và kiểm chứng bằng đo thực tế.

## Bắt đầu
1. Đọc `docs/HUONG-DAN-GIT-GITHUB.md` — cài đặt, tạo repo, quy trình làm việc.
2. Đọc `docs/spec/00-overview.md` — đặc tả chức năng.
3. Làm lần lượt các giai đoạn trong `docs/phases/`.

## Cấu trúc
```
CLAUDE.md                 quy tắc cho Claude Code (đọc mỗi phiên)
docs/spec/                đặc tả chức năng, template Tesira, giao thức thiết bị
docs/adr/                 các quyết định kiến trúc đã chốt
docs/phases/              9 giai đoạn: prompt + cổng nghiệm thu
docs/gates/               báo cáo nghiệm thu từng giai đoạn (sinh bởi /gate)
engine/                   Python engine (domain, dsp, model, ports, application, adapters, api)
ui/                       React + TypeScript (từ Phase 6)
app/                      Tauri 2 shell (từ Phase 6)
.claude/                  cấu hình Claude Code: hook, subagent reviewer, lệnh /task và /gate
.github/                  CI, mẫu PR, mẫu issue
```

## Lệnh
```bash
make setup   # cài phụ thuộc engine
make check   # toàn bộ kiểm tra như CI
```

## Giai đoạn
| # | Giai đoạn | Tag |
|---|---|---|
| 0 | Nền móng | v0.0-foundation |
| 1 | Lõi DSP | v0.1-dsp |
| 2 | Ports và bộ giả lập | v0.2-sim |
| 3 | Mô hình hồi tiếp và solver | v0.3-model |
| 4 | Phần cứng thật — **cổng quyết định** | v0.4-bench |
| 5 | Dự án, dữ liệu, API | v0.5-project |
| 6 | Giao diện | v0.6-ui |
| 7 | Ồn khán giả và loa giả | v0.7-intelligibility |
| 8 | Báo cáo, đóng gói | v1.0.0 |
