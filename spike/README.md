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

## Đo trên bàn thử (task 1.3): `spike/bench`

Hai lệnh, chạy từ thư mục `spike/`:

```bash
cd spike
uv run --project ../engine python -m bench measure-h --config bench.local.toml   # H và S tại M23, mọi zone
uv run --project ../engine python -m bench measure-g --config bench.local.toml   # đường thử điện của G (B17)
```

- **Cấu hình:** chép `bench.example.toml` thành `bench.local.toml`, sửa số kênh DVS cho khớp định tuyến Dante. Số kênh đếm từ 1, như
  Dante Controller hiển thị. Mức phát được SafetyGuard kiểm ngay khi đọc file; vượt trần thì script từ chối và không phát gì.
- **Thử không cần phần cứng:** thêm `--simulate`. DVS, Tesira và phòng được thay bằng bộ giả lập có trễ, IR và nhiễu biết trước.
- **Điều khiển thiết bị bằng tay:** lệnh TTP chưa VERIFIED, nên script không gửi lệnh nào tới Tesira hay MXA920. Script in hướng dẫn
  (chọn zone trên `CL_MeasRouter`, mute `CL_Master`…) rồi chờ Enter.
- **Hỏi trước khi phát:** mỗi zone (hoặc mỗi giá trị delay ở `measure-g`) đều hỏi `[y/N]`. Chỉ `y` mới phát.
- **E-STOP:** trong lúc phát, nhấn Enter (macOS) hoặc phím bất kỳ (Windows), hoặc Ctrl+C.
  - Kích thích im ngay ở block âm thanh kế tiếp: ≤ 21 ms với block 1024 @ 48 kHz.
  - Script từ chối mở stream nếu block + độ trễ ra của thiết bị > 50 ms (ADR-0016).
  - Chưa có kết nối TTP an toàn, nên script in **"MUTE CL_Master BẰNG TAY"**: anh phải mute trên Tesira.
- **Kết quả** nằm trong `output_dir/<ngày-giờ>-<lệnh>/`:
  - `<zone>_run<k>.wav`: IR tuyến tính, float32, mỗi kênh một cột (M23 rồi tới các lobe), thời điểm 0 = loopback;
  - `<zone>_run<k>.npz`: `freqs_hz`, `values` (H phức so với loopback), `channel_names`, `delay_s`, `metadata`;
  - `report.md`: trễ hệ thống, PNR, mức đỉnh bản ghi, độ lặp giữa các lần đo (1/3 octave và băng hẹp, lớn nhất / P95).
  Dữ liệu nằm ngoài repo. Anh chọn báo cáo nào đưa vào `docs/bench/`.

Phần toán dùng lại nằm trong `engine/src/clarivo/dsp/` (`bands`, `quality`, `sweep`, `transfer`, `delay`), có test. `spike/bench`
chỉ điều phối và có test riêng: `make spike`, nằm trong `make check`.
