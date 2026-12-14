# Đặc tả giao diện — Clarivo (task 3.1)

> Hệ thiết kế và mô tả màn hình. Viết trước khi code UI. Mockup tĩnh nằm ở `ui/mockups/` (mở `index.html`).
> Anh Hiển đã duyệt 4 mockup (Vẽ, Đo, Thiết kế, iPad) ngày 2026-12-14. Mọi số liệu trong mockup là **dữ liệu minh hoạ**.
> Nguồn: `00-overview.md` §6 và §9, ADR-0003, ADR-0012, ADR-0014, ADR-0015, ADR-0016, glossary.

## 1. Nguyên tắc

1. **Đây là công cụ đo lường, không phải trang trình diễn.**
   - Mật độ thông tin cao, nền tối, ít trang trí.
   - Không gradient, không ảnh nền. Bóng đổ chỉ dùng cho menu, hộp thoại và toast.
2. **Số liệu luôn có đơn vị.**
   - Đơn vị đặt cạnh số, hoặc ở tiêu đề cột trong bảng.
   - Số luôn dùng chữ số đều cột (`tabular-nums`) và căn phải trong bảng.
   - Số âm dùng dấu trừ "−" (U+2212), không dùng gạch nối.
3. **Mọi kết quả cho biết nó đến từ đâu:**
   - *dự đoán*: tính từ mô hình; nhãn viền đứt, đường đứt trên biểu đồ;
   - *đo*: số đo thật; nhãn viền liền, đường liền.

   Báo cáo cũng giữ quy ước này (00-overview §1).
4. **Trạng thái không bao giờ chỉ dựa vào màu.** Đạt, cảnh báo, không đạt luôn có **biểu tượng + chữ + màu**.
5. **An toàn luôn hiện:**
   - E-STOP ở góc trên phải mọi màn hình;
   - trạng thái âm thanh ("Im lặng" hoặc "Đang phát · đường ra · mức") nằm ngay cạnh E-STOP;
   - không thao tác nào phát âm mà không qua hộp thoại "Sắp phát âm thanh" (§7).
6. **Người mới không bị bỏ rơi:**
   - mỗi bước có hướng dẫn ngắn và dòng "Còn thiếu" ở thanh trạng thái;
   - bước chưa đủ điều kiện thì nút đi tiếp bị khoá, và tooltip nói lý do.
7. **Hoàn tác được mọi thao tác chỉnh sửa** (Ctrl+Z / Ctrl+Shift+Z, undo/redo qua API ở 3.2). Phép đo không hoàn tác được, nhưng xoá kết quả đo thì hoàn tác được.
8. **Chạy offline.** Font và biểu tượng đóng gói kèm ứng dụng; không tải gì từ mạng (ứng dụng dùng ở công trình).

## 2. Design tokens

Nguồn duy nhất: `ui/mockups/tokens.css`. Ở 3.3 file này được chép sang `ui/src`.
- Token đặt tên theo **vai trò** (nền, chữ, nhấn), không theo màu. Muốn thêm giao diện sáng thì thêm một khối `:root` thứ hai, không phải sửa thành phần.
- Báo cáo PDF luôn nền trắng và dùng bộ token riêng (Phase 6).

### 2.1 Nền, chữ, nhấn

| Token | Giá trị | Dùng cho | Tương phản tối thiểu |
|---|---|---|---|
| `--bg-0` | `#0e1116` | nền ứng dụng, canvas | — |
| `--bg-1` | `#161b22` | panel, thanh trên và dưới | — |
| `--bg-2` | `#1f2630` | ô nhập, tiêu đề bảng, hàng đang trỏ | — |
| `--bg-select` | `#22344d` | đối tượng hoặc hàng đang chọn | — |
| `--text-1` | `#e6e9ee` | số liệu, tiêu đề | 4,5 : 1 trên mọi nền, kể cả `--plan-floor` (thực tế ≥ 10,3) |
| `--text-2` | `#a9b2bf` | nhãn, đơn vị | 4,5 : 1 (thực tế ≥ 5,8) |
| `--text-3` | `#949eac` | gợi ý, mục bị khoá; vẫn là chữ nên cũng phải đạt | 4,5 : 1 (thực tế ≥ 4,6) |
| `--border-strong` | `#8590a2` | viền ô nhập, nút | 3 : 1 (WCAG 1.4.11; thực tế ≥ 3,9) |
| `--accent` / `--accent-text` | `#5b9bff` / `#7fb0ff` | bước hiện tại, hành động chính, liên kết | 4,5 : 1 |

**Một** màu nhấn duy nhất (xanh lam). **Đỏ đặc** chỉ dành cho E-STOP; đỏ dạng chữ chỉ dành cho "không đạt" và "lỗi". Nhờ vậy E-STOP luôn là thứ nổi nhất trên màn hình.

### 2.2 Trạng thái

| Trạng thái | Chữ / nền | Biểu tượng | Ví dụ |
|---|---|---|---|
| Đạt | `--ok` trên `--ok-bg` | ✓ | "✓ ≥ 6 dB" |
| Cảnh báo | `--warn` trên `--warn-bg` | ! | "! Lặp lại > 0,5 dB" |
| Không đạt hoặc lỗi | `--fail` trên `--fail-bg` | ✕ | "✕ Không đạt" |

Markup bắt buộc là `<span class="status status--pass"><span class="status__icon">✓</span>Đạt</span>`. Script kiểm (quy tắc 5) bắt mọi trạng thái thiếu biểu tượng hoặc thiếu chữ.

### 2.3 Zone và đối tượng trên mặt bằng

- **16 màu zone** (`--zone-1` … `--zone-16`, K ≤ 16):
  - màu phân loại, mỗi màu ≥ 3 : 1 trên mọi nền;
  - luôn đi cùng số zone (nhãn "Zone 2"), không chỉ màu;
  - loa tô màu theo zone của nó.
- **Vai trò ghế** khác nhau bằng **hình dạng**: vòng tròn rỗng là NGHE, vòng tròn có chấm là NÓI VÀ NGHE. Màu chỉ là phụ (ADR-0015).
- **Lobe:** vòng phủ màu nhấn, trong suốt, có nhãn L1…; đường nối từ MXA920 tới điểm ngắm.
- **Khu vực người nói:** viền đứt, màu cam nhạt (`--plan-talker-area`, khác màu vàng cảnh báo). **Vòng EAD:** viền đứt, màu xanh lá.
- **Điểm đo:** vòng trắng có tâm chữ thập (`--plan-measure-point`), không dùng đỏ để khỏi lẫn với "không đạt"; đo xong thì tô đặc; điểm tiếp theo có thêm vòng ngoài.
- **Thứ tự màu zone:** xanh ngọc, cam, tím, vàng… Xanh lam nhấn (`--zone-15`) và đỏ (`--zone-16`) để cuối, nên hệ nhỏ không bao giờ dùng tới.

### 2.4 Thang màu (dùng chung cho mọi biểu đồ)

- **Thang tuần tự** `--seq-0` … `--seq-8`, theo viridis (van der Walt & Smith 2015). Dùng cho mọi heatmap và tô màu theo giá trị dB hoặc STI: ghép âm |H|, lift, EAD, STI, mức tại ghế.
  - Đều về cảm nhận; độ sáng L\* tăng đơn điệu từ 15 lên 91.
  - `--seq-3` tối hơn viridis gốc một chút (L\* 42,4) để chữ sáng trên ô đạt 4,5 : 1.
  - Ô ghế trên mặt bằng có viền `--border`, để đầu tối của thang vẫn thấy được trên nền sàn.
  - An toàn cho người mù màu; in đen trắng vẫn đọc được.
  - Mỗi biểu đồ có legend ghi rõ dải giá trị và đơn vị.
- **Thang phân kỳ** `--div-0` … `--div-6` (xanh – tối – cam). Dùng **chỉ** cho chênh lệch *dự đoán − đo* ở bước ⑧.
  - Giữa tối, để "không lệch" lùi về nền.
  - Hai nhánh cân bằng độ sáng: lệch L\* < 0,3.
- **Biểu đồ đường:**
  - lưới `--chart-grid`, trục `--chart-axis`;
  - đường mục tiêu `--chart-target`, nét đứt, có nhãn (ví dụ "mục tiêu ≥ 6 dB");
  - điểm xấu nhất là chấm đỏ kèm nhãn "7,2 dB @ 2,4 kHz";
  - trục tần số log, 125 Hz – 8 kHz cho băng voice lift, và tới 16 kHz khi đo.
- **Làm mượt:** chỉ để hiển thị, và phải ghi trên biểu đồ ("làm mượt 1/6 octave chỉ để hiển thị"). Biên ổn định và regeneration luôn tính và vẽ từ dữ liệu **không làm mượt** (CLAUDE.md §4).

### 2.5 Khoảng cách, bo góc, đường

- Lưới 4 px: `--space-1` (4) … `--space-8` (32).
- Bo góc 2, 4, 8 px.
- Viền 1 px; 2 px cho vòng focus.
- Chiều cao hàng bảng 28 px.

## 3. Kiểu chữ

- **Chữ:** Inter. Đủ dấu tiếng Việt, giấy phép OFL; đóng gói kèm ứng dụng. Mockup dùng font hệ thống làm dự phòng.
- **Mã và tên tag Tesira:** JetBrains Mono (OFL).
- **Số:** luôn `font-variant-numeric: tabular-nums`.
- **Thang cỡ chữ:**

  | Token | Cỡ | Dùng cho |
  |---|---|---|
  | `--font-xs` | 11 | trục, chú thích |
  | `--font-sm` | 12 | nhãn, đơn vị |
  | `--font-md` | 13 | chữ thường, bảng |
  | `--font-lg` | 15 | tiêu đề panel |
  | `--font-xl` | 20 | số chính trên thẻ |

- Tiêu đề **không** viết hoa toàn bộ, vì "dB" sẽ thành "DB".

## 4. Bố cục

- **Desktop:** thiết kế cho 1440 × 900, tối thiểu 1280 × 800.
  - Dưới 1440 px, bước wizard chưa mở chỉ hiện số; tên bước nằm trong tooltip.
- **Khung chung:**

  ```
  ┌─────────────────────────────────────────────────────────────────────────┐
  │ Clarivo  Dự án · Phòng    ① ② ③ ④ ⑤ ⑥ ⑦ ⑧ ⑨        ● Im lặng  [E-STOP]│  thanh trên 48 px
  ├────┬──────────────────────────────────────────────────┬─────────────────┤
  │công│ thanh công cụ của màn hình                        │ panel thuộc tính│
  │ cụ │ vùng làm việc: canvas mặt bằng, biểu đồ, bảng     │ 296 px          │
  │52px│                                                    │                 │
  ├────┴──────────────────────────────────────────────────┴─────────────────┤
  │ Còn thiếu: ● … ○ …                                   [Sang bước … →]    │  thanh trạng thái 28 px
  └─────────────────────────────────────────────────────────────────────────┘
  ```

- **Thanh công cụ trái** chỉ có ở màn hình Vẽ. Các màn hình khác dùng toàn bộ chiều rộng cho nội dung.
- **Chuỗi bước ①–⑨** luôn hiện (00-overview §6). Mỗi bước có một trạng thái:
  - xong: số viền xanh lá;
  - đang làm: nền chọn;
  - cần đo lại: số viền vàng, khi bản vẽ đổi sau lần đo (StalenessTracker, 3.2);
  - bị khoá: chữ mờ, tooltip nói lý do.
- **iPad:** 1024 × 768, cả ngang lẫn dọc. Vùng chạm nhỏ nhất 44 px (Apple HIG).

## 5. Thành phần

| Thành phần | Mô tả | Lớp CSS |
|---|---|---|
| E-STOP | Nút đỏ đặc 132 × 36 px ở góc trên phải; trên iPad là nút 72 px cao nhất màn hình. Phím **Esc** ở mọi nơi. Bấm: tắt kích thích ≤ 50 ms và gửi lệnh mute `CL_Master` **và** `CL_MeasMaster` ≤ 100 ms qua kết nối TTP an toàn riêng (ADR-0016, ADR-0017, ADR-0019). Toast chỉ báo điều đã xảy ra: "Kích thích đã tắt lúc …; Tesira xác nhận mute `CL_Master` và `CL_MeasMaster`", hoặc "chưa xác nhận" nếu Tesira chưa trả lời. Có nút "Mở lại…" (reset rõ ràng, SafetyGuard 1.0) | `.estop`, `.estop--large` |
| Trạng thái âm thanh | Chấm + chữ cạnh E-STOP: "Im lặng" (chấm xanh lá) hoặc "Đang phát · Zone 2 · −18 dBFS" (**chấm đỏ, chữ thường**, để chữ đỏ vẫn chỉ có nghĩa "không đạt") | `.audio-state` |
| Hộp thoại "Sắp phát âm thanh" | Tín hiệu, đường ra, mức đỉnh (kèm trần SafetyGuard), thời gian; nút "Phát" có biểu tượng loa | `.dialog` |
| Nút | Chính (nhấn), thường, nhẹ; nút phát âm có biểu tượng 🔊; nút bị khoá mờ đi và tooltip nói lý do | `.btn`, `--primary`, `--ghost`, `--sound` |
| Ô nhập số | Căn phải, đơn vị trong ô; chọn nhiều đối tượng có giá trị khác nhau thì ô để trống, gõ vào là áp cho cả nhóm | `.input` |
| Chọn một trong vài | m \| ft-in, Hiện \| Ẩn, vai trò ghế | `.segmented` |
| Bảng số | Tiêu đề cột ghi đơn vị, số căn phải, hàng chọn tô nền | `.table` |
| Thẻ số chính | Nhãn, số lớn, nguồn gốc (dự đoán/đo), trạng thái | `.card` |
| Nhãn nguồn gốc | "dự đoán" (viền đứt) / "đo" (viền liền) | `.origin`, `.origin--predicted` |
| Danh sách kiểm tra | "Kiểm tra bản vẽ", "Kiểm tra template": trạng thái + mô tả; bấm là nhảy tới đối tượng | `.checks` |
| Còn thiếu | Mục đã xong (●) và chưa xong (○) của bước hiện tại | `.missing` |
| Thuật ngữ | Chữ gạch chân chấm, tooltip giải nghĩa. **NAG/PAG chỉ xuất hiện trong tooltip** (glossary, quyết định Q2) | `.term` |
| Legend | Thang màu kèm dải giá trị và đơn vị | `.legend` |
| Heatmap | Ô có số; nửa sáng của thang dùng chữ tối | `.heatmap`, `.h0`…`.h8` |
| Đồng hồ mức | Thanh mức dBFS cho mỗi kênh; vàng khi gần trần | `.meter` |
| Toast | Thông báo ngắn, có hành động | `.toast` |

## 6. Trải nghiệm người mới

- **Bắt đầu từ mẫu phòng** (ADR-0015): Lớp học, Phòng họp bàn dài, Bàn chữ U, Bàn tròn, Hội trường, Phòng đào tạo; hoặc phòng trống.
- **Kéo–thả** từ thanh công cụ.
  - Chọn bàn → "Thêm ghế quanh bàn".
  - Dãy ghế thẳng hoặc cung có tham số "mỗi hàng nâng" (ADR-0014).
- **Mặc định thông minh:**
  - tai 1,20 m; miệng 1,20 m (ngồi) hoặc 1,60 m (đứng);
  - loa và MXA920 ở cao độ trần;
  - EAD 2,5 m; biên ≥ 6 dB; regeneration ≤ 3 dB; băng 125 Hz – 8 kHz.
- **Gợi ý theo ngữ cảnh:** dòng gợi ý ngắn trong panel ("Shift + bấm để chọn nhiều…"), không dùng hộp thoại hướng dẫn chặn màn hình.
- **"Còn thiếu"** ở thanh trạng thái của mọi bước. Nút "Sang bước …" chỉ mở khi danh sách trống.
- **Hoàn tác mọi thao tác chỉnh sửa;** tự động lưu (dòng "Đã lưu 14:32" dưới tên dự án).

## 7. An toàn trong giao diện

- Mọi nút phát âm có biểu tượng loa và luôn mở hộp thoại "Sắp phát âm thanh" trước khi phát.
  - Hộp thoại ghi mức đỉnh và trần của SafetyGuard.
  - Vượt trần thì **từ chối**, không tự hạ mức (task 1.0).
- Trong lúc phát:
  - chấm trạng thái âm thanh chuyển đỏ;
  - zone đang phát được tô đậm trên mặt bằng;
  - các thao tác đổi mức bị khoá.
- Áp thiết kế xuống DSP (bước ⑧) luôn có ramp. Giao diện hiện tiến trình ramp, không nhảy mức.
- Mất kết nối Tesira hoặc DVS trong lúc đo: kích thích tắt ngay ở phía PC, mọi nút phát âm bị khoá, thanh trên hiện lỗi. Giao diện **chỉ báo điều đã được xác nhận**, theo ba trạng thái:
  1. "Đang khôi phục snapshot an toàn…" khi lệnh đã gửi nhưng Tesira chưa trả lời;
  2. "Đã khôi phục snapshot an toàn lúc …" khi Tesira xác nhận;
  3. "Không liên lạc được Tesira: chưa khôi phục được. Kiểm tra mute trên Tesira bằng tay." khi hết thời gian chờ hoặc mất mạng.

  Không bao giờ hiện "đã khôi phục" khi chưa có xác nhận.
- **iPad** (CLAUDE.md §6):
  - chỉ có E-STOP, Đo và xem kết quả;
  - không có ô nào đổi mức, áp thiết kế hay chạy ring-out;
  - mức phát do laptop đặt.

## 8. Màn hình

Mỗi màn hình mô tả: mục đích · bố cục · dữ liệu · hành động · trạng thái rỗng, đang chạy, lỗi. Mockup có 4 màn hình chính, đánh dấu ★.

### 8.1 Danh sách dự án
- **Mục đích:** mở dự án hoặc tạo dự án mới từ mẫu.
- **Bố cục:** lưới thẻ dự án (tên, khách hàng, địa điểm, số phòng, bước đang dở, ngày sửa), ô tìm kiếm; nút "Dự án mới", "Nhập .zip".
- **Rỗng:** ba nút lớn: "Bắt đầu từ mẫu phòng", "Phòng trống", "Mở dự án mẫu".
- **Lỗi:** file dự án hỏng thì báo đúng file nào và đề nghị mở bản sao lưu.

### 8.2 ★ Vẽ (bước ①), `ui/mockups/draw.html`
- **Mục đích:** mặt bằng chính xác với cao độ từng đối tượng.
- **Bố cục:**
  - thanh công cụ trái: chọn, kéo khung nhìn, bàn, dãy ghế, khu vực người nói, bảng, vật cản, vùng sàn, loa, MXA920, điểm đo, thước đo; mỗi công cụ có phím tắt;
  - thanh trên canvas: hoàn tác, lưới và hút lưới, m \| ft-in, mặt cắt đứng, xem 3D, thu phóng;
  - canvas: kích thước tường, vòng EAD;
  - panel phải: thuộc tính (sửa hàng loạt), Kiểm tra bản vẽ, lớp hiển thị, bảng zone.
- **Dữ liệu:** phòng, nội thất, ghế (vai trò, hướng), khu vực người nói, loa theo zone, MXA920 và lobe, điểm đo.
- **Hành động:**
  - kéo–thả; tay nắm đổi kích thước và xoay; ô số nhập chính xác; căn hàng; nền DXF;
  - mặt cắt đứng theo đường cắt bất kỳ; xem 3D (chỉ xem).
- **"Còn thiếu":** phòng, ghế, khu vực người nói, loa và zone, lobe phủ mọi khu vực người nói, điểm đo đủ cho mỗi zone.
- **Rỗng:** canvas trống có ba lựa chọn lớn: "Chọn mẫu phòng", "Vẽ tường", "Nhập DXF"; panel chỉ có kích thước phòng.
- **Đang chạy:** nhập DXF lớn hiện tiến trình; canvas vẫn dùng được.
- **Lỗi:** đối tượng chồng nhau, ghế ngoài phòng, lobe không phủ khu vực người nói: mục "Kiểm tra bản vẽ" chuyển "!" hoặc "✕", bấm là nhảy tới đối tượng. DXF hỏng thì báo lớp và dòng lỗi; bản vẽ hiện tại không bị đổi.

### 8.3 Kết nối (bước ②)
- **Mục đích:** nối Tesira, MXA920, DVS và hiệu chuẩn M23.
- **Bố cục:**
  - cột trái: IP Tesira, IP MXA920 (nút "Thử kết nối", trạng thái), thiết bị DVS;
  - giữa: Kiểm tra template (tag thiếu, attribute TO VERIFY); bảng ánh xạ lobe → input và zone → output, có kiểm tra trùng;
  - phải: wizard hiệu chuẩn M23 (ảnh máy hiệu chuẩn, mức đọc được).
- **Đang chạy:** từng tag được kiểm lần lượt.
- **Lỗi:** tag thiếu thì nói cách sửa trong file Tesira; không cho đi tiếp.

### 8.4 ★ Đo (bước ③–⑥), `ui/mockups/measure.html` (đang ở bước ④ H)
- **Mục đích:** chạy và theo dõi các phép đo; thấy ngay phép nào cần đo lại.
- **Bố cục:**
  - tab theo loại đo (H, nền ồn, line check);
  - mặt bằng nhỏ có zone đang phát tô đậm;
  - thẻ số chính: zone xong, trễ hệ thống, SNR thấp nhất, lặp lại xấu nhất;
  - heatmap ghép âm |H| zone × lobe; đồ thị |H(f)|; bảng kết quả từng zone;
  - panel: tiến trình, đồng hồ mức từng kênh (loopback, M23, lobe), thiết lập (sweep, số lần, mức, trần SafetyGuard), nền ồn.
- **Hành động:** tạm dừng; bỏ qua một zone; đo lại một zone; E-STOP.
- **Ngưỡng hiển thị:** độ lặp lại ≤ 0,5 dB (task 1.4); SNR theo ngân sách bất định.
- **Bước ⑤ và ⑥:** giống trên, kèm danh sách điểm đo và chỉ dẫn đặt M23 hoặc loa giả, đồng bộ với iPad.

### 8.5 ★ Thiết kế (bước ⑦), `ui/mockups/design.html`
- **Mục đích:** từ bốn ma trận ra ma trận G, kèm giải thích (00-overview §4).
- **Bố cục:**
  - tab phương án (A, B, so sánh);
  - 5 thẻ chỉ tiêu, nhãn **dự đoán**: biên nhỏ nhất, regeneration lớn nhất, số ghế đạt EAD, STI nhỏ nhất, precedence;
  - ma trận G (gain và delay từng điểm giao; điểm giao tắt ghi "tắt" và tooltip lý do);
  - đồ thị biên `−20·log10 ρ(L_z)` và regeneration theo tần số, có đường mục tiêu;
  - mặt bằng tô màu theo Lift, EAD, STI hoặc Haas;
  - panel: mục tiêu, "Vì sao biên dừng ở X dB" (cặp zone–lobe giới hạn), gợi ý vật lý, what-if.
- **What-if:** tính lại ngay khi gõ, so cạnh phương án hiện tại; **không** áp xuống DSP.
- **Thuật ngữ:** giao diện dùng 4 tên lift (Lift cần, Lift tối đa, Lift thiết kế, Lift đo được); NAG/PAG chỉ nằm trong tooltip.
- **Đi tiếp:** "Áp và kiểm chứng →" có biểu tượng loa, vì bước ⑧ áp có ramp rồi đo lại.
- **Rỗng:** chưa đủ bốn ma trận thì không có phương án; màn hình liệt kê ma trận còn thiếu (D, M, S, H) và nút về bước đo tương ứng.
- **Đang chạy:** solver hiện tiến trình và giá trị tốt nhất đến lúc đó; có nút "Dừng". Thẻ chỉ tiêu ghi "đang tính", không hiện số cũ như số mới.
- **Lỗi, solver không tìm được nghiệm** (không có G nào vừa đạt biên ≥ 6 dB vừa đạt EAD ở mọi ghế): nói thẳng "Không đạt được EAD 2,5 m với biên 6 dB"; liệt kê ghế không đạt và cặp zone–lobe giới hạn; gợi ý nới mục tiêu (EAD, biên) hoặc đổi vật lý (thêm zone, dời loa, thu hẹp lobe). Vẫn hiện phương án tốt nhất, ghi rõ "không đạt mục tiêu". Nút "Áp" bị khoá.
- **Lỗi, dữ liệu đo nghi ngờ** (độ lặp lại hoặc SNR không đạt): phương án vẫn tính, nhưng mỗi thẻ có "!" kèm lý do.

### 8.6 Kiểm chứng (bước ⑧)
- **Mục đích:** áp G có ramp, đo lại T tại ghế, chạy STIPA và ring-out có bảo vệ; so dự đoán với đo.
- **Bố cục:**
  - tiến trình ramp;
  - bảng mỗi ghế: lift dự đoán / đo / lệch; STI dự đoán / đo;
  - mặt bằng tô thang **phân kỳ** cho phần lệch;
  - ring-out: Master hiện tại, bước, ngưỡng dự đoán, trần.
- **Tiêu chí** (00-overview §7): lệch biên ≤ 2 dB, lift ≤ 2 dB, STI ≤ 0,05; mỗi chỉ tiêu có trạng thái.
- **Rỗng:** chưa áp phương án nào: nút "Áp phương án A" (có biểu tượng loa) và tóm tắt phương án.
- **Đang chạy:** tiến trình ramp rồi tiến trình đo; trạng thái âm thanh chấm đỏ; E-STOP luôn sẵn.
- **Lỗi:** lệch vượt tiêu chí thì chỉ tiêu đó "✕" kèm ghế lệch nhiều nhất; **không** tự chỉnh lại G cho khớp (CLAUDE.md §8.7). Ring-out chạm trần thì dừng và giữ mức an toàn cuối. Mất kết nối theo §7.

### 8.7 Báo cáo (bước ⑨)
- **Mục đích:** xem trước PDF, ký nghiệm thu, xuất preset, lưu dự án.
- **Bố cục:** xem trước trang (nền trắng) và danh sách mục bật/tắt; thông tin người ký.
- **Rỗng:** chưa kiểm chứng thì báo cáo vẫn xuất được, nhưng mọi số ghi "dự đoán" và trang đầu có dòng "chưa kiểm chứng bằng đo".
- **Đang chạy:** tạo PDF có tiến trình.
- **Lỗi:** không ghi được file thì báo đường dẫn và lý do; dự án không bị đổi.

### 8.8 ★ iPad, `ui/mockups/ipad.html`
- **Mục đích:** người cầm M23 hoặc loa giả làm việc trong phòng, laptop để xa.
- **Bố cục:**
  - trái: điểm tiếp theo (tên ghế, chỉ dẫn đặt mic), mặt bằng nhỏ;
  - phải: E-STOP 72 px, nút "Đo tại P3" 72 px, kết quả điểm vừa đo, danh sách điểm đo.
- **Ghép nối:** mã PIN; không bao giờ hiện hay ghi lại mã (CLAUDE.md §6).
- **Lỗi:** mất kết nối thì hiện rõ ở thanh trên. Lúc đó E-STOP trên iPad không gửi được, nên phải nói thẳng: "Dùng E-STOP trên laptop".

## 9. Ngôn ngữ và đơn vị

- Giao diện có **tiếng Việt và tiếng Anh** (anh chốt ngày 2026-12-08).
  - Mọi chuỗi đi qua khoá i18n (3.3).
  - Bố cục chừa thêm 30 % độ dài cho nhãn tiếng Anh.
  - Thuật ngữ EAD, STI, lobe, zone, MXA920, Tesira giữ nguyên ở cả hai ngôn ngữ (glossary).
- **Số theo ngôn ngữ:** tiếng Việt dùng dấu phẩy thập phân (7,2 dB) và khoảng trắng nhóm nghìn (8 000 Hz); tiếng Anh dùng dấu chấm.
- **Độ dài:** chọn m hoặc ft-in theo dự án; lưu nội bộ bằng mét (ADR-0004). Các đơn vị khác (dB, ms, Hz, dBFS, dBA) không đổi.

## 10. Khả năng tiếp cận

- Tương phản theo WCAG 2.1: chữ ≥ 4,5 : 1 (§1.4.3); viền điều khiển và màu zone ≥ 3 : 1 (§1.4.11).
- Mọi thao tác dùng được bằng bàn phím; vòng focus 2 px màu nhấn trên mọi nút, tab, công cụ và ô nhập (`:focus-visible`, WCAG 2.4.7).
- Phím tắt có trong tooltip.
- Trạng thái luôn có chữ (§2.2); mặt bằng và heatmap luôn có legend.

## 11. Kiểm tra tự động

`make mockups` chạy `ui/mockups/check_mockups.py`, kèm test của nó. Script kiểm:

1. Mã màu chỉ nằm trong `tokens.css`. SVG tô màu bằng class hoặc `style`, vì thuộc tính `fill="…"` không nhận `var()`.
2. Mọi `var(--x)` đều đã được khai báo.
3. Tương phản của chữ, viền và màu zone trên mọi nền; chữ trên nút đặc (E-STOP, nút chính, chip trạng thái); và mọi khối CSS đặt cả `background` lẫn `color` bằng token.
4. Thang tuần tự có L\* tăng đơn điệu. Thang phân kỳ có cực trị ở giữa; script cho phép hai nhánh lệch L\* ≤ 3, bảng màu hiện tại lệch < 0,3 (§2.4). Chỉ số thang liền nhau từ 0; token trong suốt bị từ chối.
5. Mọi trạng thái có biểu tượng và chữ.
6. Không tải gì từ mạng (kể cả URL `//…`, `xlink:href`, `srcset`).

Ở 3.3, các quy tắc này chuyển sang lint của `ui/` (stylelint và test).

## 12. Câu hỏi mở (đề xuất trong ngoặc)

| Mã | Câu hỏi | Đề xuất | Quyết định |
|---|---|---|---|
| U1 | Font | Inter cho chữ, JetBrains Mono cho mã và tag; đóng gói kèm ứng dụng | Theo đề xuất (anh chốt 2026-12-14) |
| U2 | Thang màu tuần tự | Viridis cho mọi heatmap dB và STI | Theo đề xuất (anh chốt 2026-12-14) |
| U3 | Màu nhấn | Xanh lam; đỏ đặc chỉ cho E-STOP | Theo đề xuất (anh chốt 2026-12-14) |
| U4 | Màn hình tối thiểu | 1280 × 800; iPad 1024 × 768 cả ngang lẫn dọc | Theo đề xuất (anh chốt 2026-12-14) |
| U5 | Chuỗi bước ①–⑨ | Luôn hiện; bước bị khoá mờ đi, tooltip nói lý do; dưới 1440 px chỉ hiện số | Theo đề xuất (anh chốt 2026-12-14) |
| U6 | Phím E-STOP | Esc ở mọi nơi. Esc cũng đóng hộp thoại, nhưng việc đó an toàn vì dừng âm thanh không bao giờ gây hại | Theo đề xuất (anh chốt 2026-12-14) |
| U7 | Hướng M23 khi đo tại ghế | Mockup chưa ghi hướng mic. Anh chốt: hướng lên trần, hướng về người nói, hay hướng theo zone đang đo | Anh chốt 2026-12-14: hướng lên trần, cố định cho mọi lần đo tại ghế (cả D và S) |
| U8 | Ngưỡng lặp lại cho S và D | Mockup dùng 0,5 dB như H (task 1.4). Cần chốt độ phân giải hiển thị (0,1 dB?) và ngưỡng riêng cho đo tại ghế | Theo đề xuất (anh chốt 2026-12-14): 0,5 dB như H, cả khi đo tại ghế; hiển thị 0,1 dB |
| U9 | Hộp thoại "Sắp phát âm thanh" khi đo từ iPad | Hiện trên laptop và iPad chờ xác nhận, vì iPad không được đổi mức (CLAUDE.md §6) | Theo đề xuất (anh chốt 2026-12-14) |
| U10 | Báo trạng thái "Đang phát" | Chấm đỏ, chữ thường; chữ đỏ chỉ dành cho "không đạt" | Theo đề xuất (anh chốt 2026-12-14) |
| U11 | Chiều thang phân kỳ | Xanh = đo cao hơn dự đoán, cam = đo thấp hơn | Theo đề xuất (anh chốt 2026-12-14) |
| U12 | Cách quy biên ổn định về từng điểm giao ("nhạy nhất") | Đạo hàm của biên theo gain điểm giao, tính từ véc-tơ riêng của L_z; chốt ở Phase 4 | Theo đề xuất (anh chốt 2026-12-14); chi tiết tính toán chốt ở Phase 4 |
