# Báo cáo cổng nghiệm thu — Phase 0 (Foundation)

- **Ngày:** 2026-12-03
- **Phạm vi:** toàn bộ lịch sử tới `main` @ `a4ff6b9`, gồm 39 commit, PR #1–#12. Đây là phase đầu nên không có tag phase trước để làm mốc.
- **PR #13** (`clarivo-plan`, xuất SVG mặt bằng) còn mở, không thuộc phạm vi này. Có nhận xét riêng ở mục 4.
- **Lưu ý quy trình:** tag `v0.0-foundation` đã được tạo trên `a4ff6b9` **trước khi** chạy `/gate 0`. Theo `docs/phases/phase-0-foundation.md`, tag chỉ tạo sau khi cổng kết luận ĐẠT. Em không động vào tag; giữ hay xoá là việc anh quyết định.

## 1. `make check`

Chạy trên nhánh `docs/phase-0-gate`, tách từ `origin/main` @ `a4ff6b9`. Kết quả: **ĐẠT** (exit 0, 5,7 giây).

| Bước | Kết quả |
|---|---|
| ruff format / ruff check | sạch |
| mypy --strict | `Success: no issues found in 53 source files` |
| lint-imports | `Contracts: 5 kept, 0 broken` |
| pytest (`not hardware`) | **339 passed**, 0 skipped, 0 failed |
| Cổng coverage theo package | domain **100 %** (1476/1476 dòng); dsp, model, application 100 % (chưa có code) |
| ui-check | `ui/` chưa tạo (Phase 3) |

## 2. Từng mục cổng

| # | Mục cổng | Kết quả | Bằng chứng |
|---|---|---|---|
| 1 | CI xanh trên cả 3 hệ điều hành | **PASS** | Lần chạy CI trên `main` @ `a4ff6b9`: ubuntu, macOS, windows đều success. |
| 2 | `lint-imports` báo đủ 5 contract (gồm `cli`) và bắt được vi phạm có chủ ý | **PASS** | 5 contract đều KEPT. `engine/tests/integration/test_import_contracts.py` cố ý phá từng contract trong một bản sao tạm. Test khẳng định contract đó báo BROKEN và mỗi contract trong `pyproject.toml` đều có một ca vi phạm. |
| 3 | Cổng coverage chạy trong `make check` và CI; domain ≥ 90 % | **PASS** | `Makefile` (target `coverage`) và `.github/workflows/ci.yml` (bước "Coverage gate") cùng kiểm từng package ở mức 90 %. Domain đạt 100 %. |
| 4 | Anh Hiển đọc domain model, thấy khớp với cách anh nghĩ về một phòng voice lift | **PASS** | Anh Hiển xác nhận ngày 2026-12-03: đã xem và đồng ý. |
| 5 | Chạy `/gate 0`, báo cáo kết luận ĐẠT | **PASS** | Báo cáo này, sau khi mục 4 được xác nhận. |

### Hướng dẫn đã dùng cho mục 4 (đã hoàn tất)

1. Đọc mục **"Domain model — cách đọc"** trong `docs/phases/phase-0-foundation.md`.
2. Mở các file theo thứ tự và đối chiếu với cách anh hình dung một phòng voice lift:
   1. `engine/src/clarivo/domain/plan.py` và `floor.py`: mặt bằng; vùng sàn PHẲNG và DỐC; quy ước cao độ so với sàn tại chỗ (ADR-0014).
   2. `devices.py` và `channels.py`: loa, kênh output (có thể đấu chung), zone, MXA920 (≤ 8 lobe), lobe với `beam_width_deg`, ChannelMap.
   3. `people.py`, `furniture.py` và `seating.py`: ghế và vai trò, người nói, khu vực người nói, điểm đo, bàn và các factory xếp ghế.
   4. `room.py`, `validation.py`, `talkers.py` và `templates.py`: Room/Project, bảng quy tắc kiểm tra, gán nhóm người nói theo lobe, 6 mẫu phòng.
3. Xem bằng mắt 6 mẫu phòng. Lệnh xuất SVG mặt bằng nằm trong PR #13; chạy trên nhánh `feat/p0-plan-svg-cli` từ thư mục `engine/`:
   `uv run clarivo-plan --all --out-dir <thư mục>`.
   Bản đã xuất sẵn:
   `/private/tmp/claude-501/-Users-voduyhien-Downloads-Clarivo/a6ccc023-76ff-4b70-a214-3c021e2b65ba/scratchpad/plans/`.
4. Nếu thấy khớp: tick mục 4 trong `docs/phases/phase-0-foundation.md` và đổi dòng kết luận của báo cáo này thành `KẾT LUẬN: ĐẠT`. Nếu không khớp: ghi lại chỗ lệch để em sửa trước khi chạy lại cổng.

## 3. Review độc lập (agent `reviewer`)

**Phán quyết: PASS WITH MINOR ISSUES.** Không có lỗi chặn. Kiến trúc, độ thuần của domain, value object bất biến có kiểm tra, đơn vị rõ ràng và giới hạn B14 thành hằng số đều đạt. Các task 0.2–0.6 đã giao đủ.

Các vấn đề nêu trong review (em đã kiểm lại mục 2 và mục 9, đúng như review nói):

**Quan trọng**

1. Tag `v0.0-foundation` có trước báo cáo cổng; các checkbox cổng trong phase file chưa tick. Xem lưu ý ở đầu báo cáo.
2. **Script hỏng:** `engine/pyproject.toml` khai báo `clarivo-analyze = "clarivo.cli.analyze:main"` nhưng module chưa tồn tại. Chạy `uv run clarivo-analyze` báo `ModuleNotFoundError`. Đề xuất bỏ dòng này cho tới khi có công cụ phân tích (Phase 1).

**Nhỏ**

3. Nhiều `pytest.approx(...)` dùng dung sai mặc định 1e-6 mà không có chú thích lý do (CLAUDE.md §5), vd `test_templates.py`, `test_people_furniture.py`, `test_devices.py`, `test_geometry.py`. Nên dùng hằng số dung sai có tên như các file khác.
4. `Seat`, `TalkerPosition`, `MeasurementPoint` và `Lobe` nhận cao độ so với sàn ≤ 0 mà không báo lỗi. Nên chặn trong `__post_init__`.
5. Hằng số mẫu phòng trong `templates.py` là float có hậu tố `_M`, chưa dùng `Length`; không đồng nhất với `CLASSROOM_ROW_SPACING`.
6. `_RowOptions` trong `seating.py` kiểm tra trong `check()` thay vì `__post_init__`.
7. `ValidationReport.codes` trả `set` (thay đổi được); nên trả `frozenset`.
8. Chưa có contract cấm `domain` import `cli`. Rủi ro thấp; thêm một contract forbidden một dòng là đủ.
9. Cổng coverage chỉ tính dòng (chưa bật `branch = true`); dsp, model và application đang rỗng nên đạt mặc nhiên. Nên bật nhánh trước Phase 1.
10. Tên vùng sàn bậc giảng đường là `"Row A"` (tiếng Anh) trong khi thông báo kiểm tra là tiếng Việt.

## 4. PR #13 (ngoài phạm vi tag)

- CI xanh trên 3 hệ điều hành; kiến trúc đúng: `cli` chỉ import domain, ghi file nằm trong `cli`.
- Base của PR là nhánh `feat/p0-classroom-template`, mà #11 đã được squash-merge. Trước khi merge cần đổi base sang `main` và rebase lên `main`.
- Nhỏ: `plan_svg.py` tự định nghĩa lại `HALF_TURN_DEG`; hằng số này đã có trong `domain/geometry.py`, nên import thay vì định nghĩa lại.

## 5. Việc anh cần quyết định

1. ~~Đọc domain model (mục 4) và xác nhận.~~ Đã xong ngày 2026-12-03.
2. Giữ tag `v0.0-foundation` hiện tại, hay xoá rồi tag lại sau khi cổng ĐẠT. Nếu trong lúc đó có commit sửa mục 3.2, tag lại sẽ trỏ vào commit mới.
3. Có sửa các mục 3.2–3.10 trước Phase 1 không. Em đề xuất sửa 3.2, 3.3, 3.4, 3.8 và 3.9 trong một PR `chore/p0-gate-followups`.

KẾT LUẬN: ĐẠT
