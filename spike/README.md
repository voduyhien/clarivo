# spike/

Script thử nghiệm Phase 1 (bàn thử). Xem ADR-0013 và quyết định A1 trong `docs/decisions/2026-12-03-review-0.1.md`.

## Quy tắc

- Chiều import: `spike/` **được** import `clarivo.*` (vd `clarivo.dsp`, `clarivo.application.SafetyGuard`).
  `engine/src` **không bao giờ** import `spike`.
- **Không có ngoại lệ cho CLAUDE.md §6**: mọi script phát âm đi qua `SafetyGuard` tối thiểu của Phase 1 (task 1.0):
  giới hạn mức, ramp, E-STOP. Script hỏi trước khi phát, kiểm cờ E-STOP ở mỗi block và phát im lặng khi đã trip (ADR-0016).
- `sounddevice` chỉ được import trễ (bên trong hàm cần dùng).
- Số liệu và báo cáo bàn thử ghi vào `docs/bench/`; không commit dữ liệu đo của khách hàng.
- Phần toán đúng sẽ được viết lại trong `dsp/`/`model/` có test; spike là code bỏ đi.
