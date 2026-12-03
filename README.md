# Clarivo

Phần mềm đo, thiết kế và nghiệm thu hệ thống **voice lift** dùng Shure MXA920 + Biamp Tesira:
dự đoán biên hồi tiếp, độ nhuộm màu, độ lift và độ rõ từ số đo, rồi kiểm chứng lại bằng đo thực tế.

## Bắt đầu
1. `docs/HUONG-DAN-GIT-GITHUB.md` — cài đặt, tạo repo, quy trình làm việc.
2. `docs/spec/00-overview.md` — đặc tả (bản 2): mô hình bốn ma trận, mục tiêu EAD, quy trình 9 bước.
3. Làm lần lượt các giai đoạn trong `docs/phases/`.

## Cấu trúc
```
CLAUDE.md        quy tắc cho Claude Code (đọc mỗi phiên)
docs/spec/       đặc tả, template Tesira, giao thức thiết bị
docs/adr/        các quyết định kiến trúc đã chốt (0001–0015)
docs/phases/     các giai đoạn: prompt + cổng nghiệm thu
docs/gates/      báo cáo nghiệm thu (sinh bởi /gate)
docs/bench/      số liệu và kết luận từ bàn thử
engine/          Python engine     spike/  script thử nghiệm Phase 1
ui/  app/        React + Tauri (từ Phase 3)
.claude/         hook, subagent reviewer, lệnh /task và /gate
```

## Giai đoạn
| # | Giai đoạn | Kết quả dùng được | Tag |
|---|---|---|---|
| 0 | Nền móng | Repo, CI, domain model | v0.0-foundation |
| 1 | **Chứng minh trên bàn thử** (đi / dừng) | Biết mô hình có đúng với thiết bị thật không | v0.1-bench-proof |
| 2 | Engine đo và bộ giả lập | Đo bốn ma trận trên phòng ảo và bàn thử | v0.2-engine |
| 3 | Thiết kế UI, khung app, dự án, mặt bằng | App: tạo dự án, vẽ phòng, line check | v0.3-app |
| 4 | Lõi thiết kế voice lift | Solver EAD, áp xuống Tesira, what-if | v0.4-design |
| 5 | Commissioning trọn vẹn | Một người làm xong một phòng thật | v0.5-commissioning |
| 6 | Ồn khán giả và báo cáo | Hồ sơ nghiệm thu cho khách | v0.6-report |
| 7 | Đóng gói, phát hành | Bộ cài macOS + Windows | v1.0.0 |

## Lệnh
```bash
make setup   # cài phụ thuộc engine
make check   # toàn bộ kiểm tra như CI
```
