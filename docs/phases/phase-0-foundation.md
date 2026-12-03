# Phase 0 — Nền móng

**Mục tiêu:** repo chạy được, CI xanh, kiến trúc được ép tự động, domain model và đơn vị đo chuẩn.
**Tag khi qua cổng:** `v0.0-foundation`

## Anh tự làm trước
- Tạo repo GitHub và đẩy bộ khung này lên (xem `docs/HUONG-DAN-GIT-GITHUB.md`).
- Cài `uv` (`brew install uv`), `gh` (`brew install gh`), Claude Code.
- Chạy `make setup` ở thư mục gốc (= `uv sync --all-extras` + bật git hook `.githooks`).

## 0.1 — Claude đọc và hiểu dự án
```
Đọc CLAUDE.md, toàn bộ docs/adr/, docs/spec/00-overview.md, docs/spec/tesira-template.md,
docs/spec/device-protocols.md và docs/phases/phase-0-foundation.md.
CHƯA viết code. Hãy:
1. Tóm tắt lại bằng tiếng Việt: sản phẩm, kiến trúc, quy tắc quan trọng nhất.
2. Liệt kê những điểm chưa rõ hoặc mâu thuẫn trong tài liệu.
3. Đề xuất bổ sung cho CLAUDE.md nếu thấy thiếu (chỉ đề xuất, không sửa).
```

## 0.2 — Khung engine
```
/task 0.2
Tạo khung package engine/src/clarivo theo CLAUDE.md §2: domain, dsp, model, ports,
application, adapters (với các package con audio_dvs, tesira_ttp, shure_mxa, sqlite_repo, sim),
api, cli, bootstrap.py. Mỗi package có __init__.py và docstring mô tả trách nhiệm; thêm py.typed.
Tạo tests/ với các thư mục unit, property, contract, integration, hardware và conftest.py.
Viết 1 smoke test. Đảm bảo `make check` xanh (ruff, mypy strict, lint-imports, pytest, cổng coverage từng package).
Viết thêm một test chứng minh import-linter bắt được vi phạm (vd chạy lint-imports trên một
module tạm vi phạm trong thư mục tmp, hoặc mô tả cách kiểm tay nếu không làm được tự động).
```

## 0.3 — Đơn vị đo và hình học
```
/task 0.3
Trong domain/, viết value object theo ADR-0004:
- Length (lưu mét; from_m, from_ft, from_ft_in; to_m, to_ft, to_ft_in; cộng/trừ/so sánh;
  format hiển thị theo UnitSystem METRIC | IMPERIAL với độ chính xác cấu hình được).
- Point3D (x, y, z là Length; distance_to), Angle (độ, chuẩn hoá), Vector hướng chiếu.
Test trước: unit test + property test (hypothesis) cho round-trip m ↔ ft ↔ ft-in không cộng dồn sai số,
khoảng cách đối xứng, bất đẳng thức tam giác. Không dùng numpy trong domain.
```

## 0.4 — Domain model phòng
```
/task 0.4
Trong domain/, viết entity theo docs/spec/00-overview.md §5: Project, Room, Seat, SpeakerZone,
Speaker, MicArray (MXA920, tối đa 8 Lobe), Lobe (điểm ngắm 3D + độ rộng, ADR-0009),
TalkerPosition (vị trí, cao độ miệng, hướng, `vocal_effort`: NHỎ | BÌNH THƯỜNG | TO | RẤT TO, mức dBA theo IEC 60268-16:2020,
mặc định BÌNH THƯỜNG; chỉ ảnh hưởng tính STI/EAD — quyết định B15), MeasurementPoint, ChannelMap
(lobe → Tesira input; **kênh output → một hoặc nhiều loa**; một zone gồm một hoặc nhiều kênh output; loa thuộc zone;
ghi được loa đấu chung kênh, vd line 70/100 V — quyết định B18).
FloorRegion theo ADR-0014 (PHẲNG | DỐC, không chồng nhau) và hàm floor_height_at(x, y); ghế, người nói, điểm đo lưu cao độ so với sàn,
có hàm trả Point3D tuyệt đối; loa có cao độ tuyệt đối + góc ngang + góc chúi; mặc định cao độ là hằng số có tên.
Nội thất và vai trò theo ADR-0015: Table (các hình), Board, Lectern, Obstacle; Seat có facing và SeatRole; TalkerArea sinh điểm đại diện;
factory thuần sinh ghế quanh bàn (theo số ghế mỗi cạnh hoặc khoảng cách), ghế quay mặt vào bàn và đi theo khi bàn dời/xoay;
gán nhóm người nói ↔ lobe; factory mẫu phòng (lớp học, bàn dài, chữ U, bàn tròn, hội trường, cụm bàn nhóm).
Quy tắc nghiệp vụ có test: N MXA920 trong 1..10, M loa trong 4..40, K zone trong 2..16 (cần ít nhất hai zone mới có mix-minus),
tổng lobe ≤ 80, TalkerPosition ≤ 32, điểm đo ≤ 60, ghế ≤ 500 (vượt thì cảnh báo, không lỗi) — mọi giới hạn là hằng số có tên
(quyết định B14); không trùng kênh input/output,
lobe phải thuộc một MicArray, mỗi loa thuộc đúng một zone, tên ghế duy nhất, ghế không chồng bàn/vật cản, ghế NÓI không thuộc lobe nào thì có cảnh báo, tạo dãy ghế theo hàng (thẳng và cung tròn)
bằng một factory thuần, có tham số mỗi hàng nâng bao nhiêu (giảng đường bậc). Test: khoảng cách 3D loa trần–tai trên sàn dốc đúng theo tay tính. Số loa/mic đếm từ layout; cảnh báo nếu lệch số theo thiết kế.
Dùng ID kiểu NewType/UUID; entity bất biến khi hợp lý, thay đổi bằng phương thức trả bản mới.
```

### Domain model — cách đọc

Ghi chú cho bước cổng "đọc domain model". Mọi file nằm trong `engine/src/clarivo/domain/`.
Đọc theo thứ tự dưới đây, mỗi file chỉ dựa vào các file đứng trước nó.

| File | Chứa gì | Ý chính |
|---|---|---|
| `units.py`, `geometry.py` | `Length`, `Angle`, `Direction3D`, `Point3D` | Lưu bằng mét. ft-in chỉ dùng để hiển thị. Góc tính từ +x, ngược chiều kim đồng hồ; góc chúi âm là chúi xuống |
| `plan.py` | `Point2D`, `Pose2D`, `Polygon2D` | Vẽ trên mặt bằng 2D. Tròn và oval xấp xỉ bằng đa giác 32 cạnh |
| `floor.py` | Vùng sàn PHẲNG \| DỐC, `floor_height_at` | Ngoài mọi vùng thì sàn = 0. Trên cạnh chung của hai vùng, lấy vùng cao hơn |
| `heights.py` | Cao độ mặc định | Tai ngồi 1,2 m · miệng ngồi 1,2 m / đứng 1,6 m · M23 1,2 m · mặt bàn 0,75 m |
| `devices.py` | `Speaker`, `MicArray` (≤ 8 `Lobe`) | Loa và MXA920 lưu cao độ **tuyệt đối**. Lobe là hình nón có góc mở `beam_width_deg` |
| `channels.py` | `OutputChannel`, `SpeakerZone`, `ChannelMap` | Kênh output → một hoặc nhiều loa; zone → một hoặc nhiều kênh output; lobe → input Tesira |
| `furniture.py` | `Table` (6 kiểu), `Board`, `Lectern`, `Obstacle` | Bàn lưu hình dạng cục bộ + `Pose2D`; dời bàn tức là đổi pose |
| `people.py` | `Seat`, `TalkerPosition`, `TalkerArea`, `MeasurementPoint`, `VocalEffort` | Lưu cao độ **so với sàn tại chỗ**; `…_point(floor)` trả toạ độ tuyệt đối |
| `seating.py` | Ghế quanh bàn, `move_table`, hàng thẳng, hàng cung | Hàm thuần. Hàng ghế nâng cao dần thì sinh thêm bậc sàn PHẲNG cho từng hàng |
| `room.py` | `Room`, `Project`, `DesignCounts` | Bất biến. Số loa và số MXA920 đếm từ bản vẽ |
| `talkers.py` | `talker_groups` | Ghế NÓI vào lobe có vòng phủ chứa miệng; nếu nhiều lobe phủ thì chọn lobe có điểm ngắm gần nhất |
| `limits.py`, `validation.py` | Giới hạn B14, `validate_room` | Trả báo cáo LỖI / CẢNH BÁO kèm id đối tượng. LỖI chặn bước đo, không chặn lưu |
| `templates.py` | 6 mẫu phòng | Chỉ có kiến trúc, nội thất, ghế và khu người nói. **Không** đặt loa hay MXA920 |

Ba điều nên kiểm khi đọc:
1. **Cao độ.**
   - Toạ độ z của tai = `floor_height_at(x, y)` + cao độ so với sàn.
   - Loa và MXA920 không phụ thuộc sàn.
2. **Vòng phủ lobe là hình học đơn giản hoá.**
   - Bán kính = (z MXA920 − z miệng) · tan(góc mở / 2).
   - Chỉ dùng để gán nhóm người nói và cảnh báo người nói không được lobe nào thu. Mức thu thật lấy từ phép đo **M**.
3. **Quy tắc nhiều đối tượng không ném exception.**
   - Ví dụ: số thiết bị, trùng kênh, loa thuộc zone, ghế chồng bàn.
   - Chúng nằm trong `ValidationReport`. Exception chỉ dùng cho trạng thái vô lý của một đối tượng, vd lobe thứ 9 hoặc độ dài NaN.

## 0.5 — Thuật ngữ và ADR trong đầu Claude
```
Đọc lại docs/spec/00-overview.md §3–4 và ADR-0009…0013. Viết docs/spec/glossary.md (Việt–Anh) cho các khái niệm:
D, M, S, H, G, L, T, EAD, NAG/PAG, regeneration, lobe, zone. Mỗi mục: định nghĩa, đơn vị, tên dùng trong code.
Chỉ tài liệu, không code. Hỏi anh Hiển chỗ nào chưa chắc.
```

## 0.6 — CI trên GitHub
```
/task 0.6
Kiểm tra .github/workflows/ci.yml chạy được trên ubuntu, macos, windows với khung hiện tại.
Sửa nếu cần (không giảm mức nghiêm ngặt). Theo quyết định C21:
- Giữ `uv sync --all-extras`. CI Ubuntu cài `libportaudio2` trước khi cài dependency.
- `sounddevice` chỉ import trong `adapters/audio_dvs` và `spike/`, import trễ (lazy), để máy không có PortAudio vẫn chạy được test còn lại.
- Nếu `pyroomacoustics` không có wheel cho một nền tảng: báo anh Hiển, KHÔNG tự bỏ nền tảng đó khỏi CI.
Tạo PR, đợi CI xanh, báo kết quả `gh pr checks`.
```

## Cổng nghiệm thu
- [ ] CI xanh trên cả 3 hệ điều hành
- [ ] `lint-imports` báo đủ 5 contract (gồm contract cho `cli`) và bắt được vi phạm có chủ ý
- [ ] Cổng coverage trong `make check` và CI chạy; domain ≥ 90 %
- [ ] Anh Hiển đọc domain model, thấy khớp với cách anh nghĩ về một phòng voice lift
- [ ] Chạy `/gate 0`, báo cáo `docs/gates/phase-0-gate.md` kết luận ĐẠT

## Kết thúc
```
git switch main && git pull
git tag -a v0.0-foundation -m "Phase 0 passed"
git push origin v0.0-foundation
```
