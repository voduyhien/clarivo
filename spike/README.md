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
- **E-STOP:** trong lúc phát, nhấn Enter (macOS), phím bất kỳ (Windows), hoặc Ctrl+C.
  - Kích thích từ DVS im ngay ở block âm thanh kế tiếp.
  - Ngân sách tính từ lúc bấm phím tới lúc loa im (ADR-0016): chu kỳ đọc phím 10 ms + trễ Dante DVS -> Tesira (`dante_latency_ms`)
    + một block (21,3 ms với 1024 @ 48 kHz) + độ trễ ra của thiết bị. Tổng > 50 ms thì script từ chối mở stream.
  - Chưa có kết nối TTP an toàn (làm ở PR riêng sau khi nhóm A được VERIFIED, quyết định 1.3-Q6), nên script in hướng dẫn
    làm bằng tay trên Tesira. Với `measure-h`: mute `CL_MeasMaster` và `CL_Master` (ADR-0019); file bàn thử chưa có
    `CL_MeasMaster` thì bỏ chọn `CL_MeasRouter` (mute `CL_Master` **không** làm im đường đo này, vì kích thích vào sau
    `CL_Master`). Với `measure-g`: mute `CL_Master`.
  - Gặp lỗi bất kỳ (mất DVS, thiết bị báo mất mẫu, stream treo quá thời lượng + 5 s…), script cũng in hướng dẫn đó rồi báo lỗi.
- **Đường thử G** (`measure-g`): tổng gain nhánh (InGain + điểm giao + Master + ZoneLevel) phải ≤ 0 dB, vì tín hiệu thử vẫn ra loa.
  `common_latency_ms` = trễ nhánh đo được + `mxa_dante_latency_ms` (latency của luồng MXA920 -> Tesira cài trong Dante Controller,
  quyết định 1.3-Q7).
- **Kết quả** nằm trong `output_dir/<ngày-giờ>-<lệnh>/`:
  - `<zone>_run<k>.wav`: IR tuyến tính, float32, mỗi kênh một cột (M23 rồi tới các lobe). File bắt đầu bằng đoạn "pre-ringing"
    trước thời điểm 0; thời điểm 0 (= loopback) nằm ở mẫu `time_zero_sample` ghi trong npz;
  - `<zone>_run<k>.npz`: `freqs_hz`, `values` (H phức so với loopback), `channel_names`, `delay_s`, `time_zero_sample`,
    `metadata`;
  - `report.md`: trễ hệ thống, PNR, mức đỉnh bản ghi, độ lặp giữa các lần đo (1/3 octave và băng hẹp, lớn nhất / P95).
  - Trễ có dấu: kênh tới trước loopback (đỉnh IR nằm trong đoạn pre-ringing) có trễ âm. File npz đo trước 2026-12-07
    lưu trễ không dấu: kênh tới trước loopback ở đó có trễ gần bằng độ dài IR (vài giây).
  - Kênh có PNR < 20 dB ở mọi lần đo được báo "không có tín hiệu"; báo cáo không in trễ và độ lặp của kênh đó (chỉ là nhiễu).
  - PNR < 60 dB được cảnh báo nền ồn cao: độ lặp kém lúc đó thường do ồn, không phải do hệ thống. Ngưỡng 60 dB do anh Hiển
    chốt ngày 2026-12-07 (Q9 trong `docs/decisions/2026-12-04-task-1.3-open-questions.md`).
  Dữ liệu nằm ngoài repo. Anh chọn báo cáo nào đưa vào `docs/bench/`.

Giới hạn đã biết của phân tích:
- Hài tới bậc 20 được cắt khỏi H và khỏi cửa sổ nhiễu dùng cho PNR. Hài bậc cao hơn được giả định nằm dưới nền nhiễu.
- Phòng vang (RT60 ≥ 1 s) nên dùng sweep dài: đuôi vang của hài bậc 2 có thể lấn vào đoạn pre-ringing.

## Khảo sát MXA920 (task 1.4): `survey`

```bash
uv run --project ../engine python -m bench survey --config bench.local.toml
uv run --project ../engine python -m bench survey-report --dir ~/ClarivoBench/<ngày-giờ>-survey   # dựng lại báo cáo, không phát
```

- Chạy lần lượt các kịch bản `[[survey.scenario]]` trong file cấu hình: in hướng dẫn, chờ Enter, rồi đo H mọi zone như
  `measure-h` (vẫn hỏi `[y/N]` trước mỗi zone). Kịch bản đầu tiên là tham chiếu.
- `level_offset_db` chỉ được ≤ 0. Mức sau khi cộng offset vẫn được SafetyGuard kiểm khi đọc file.
- Kết quả: `survey.json`, một thư mục con cho mỗi kịch bản (WAV và npz như `measure-h`, npz có thêm `pnr_db`, `peak_dbfs`), và
  `report.md`.
- Báo cáo gồm độ lặp, |ΔH| so với tham chiếu, Δ biên với G đều và ngân sách bất định đề xuất, cùng các lần đo nghi có
  tiếng động (đỉnh bản ghi cao hơn trung vị các lần khác > 3 dB dù mức phát như nhau; `measure-h` cũng cảnh báo như vậy).
  Đây chỉ là cảnh báo: số liệu không bị loại. Cách đọc báo cáo:
  `docs/bench/mxa920-findings.md`.
- Với `--simulate`, phòng giả lập có sẵn thay đổi minh hoạ cho `intellimix_on`, `people_walking` và `door_open`
  (`DEMO_SURVEY_CONDITIONS`). Các thay đổi này là bịa để minh hoạ, **không phải** số đo.
- Trả lời bằng pipe (`yes y | …`) sẽ kích E-STOP: mọi dòng có trên stdin trong lúc phát đều được coi là phím E-STOP.

## Ring-out (task 1.5): `ringout`

```bash
uv run --project ../engine python -m bench ringout --config bench.example.toml --simulate
```

- **Hiện chỉ chạy trên vòng giả lập** (`--simulate`). Tiếng hú trên Tesira đi MXA920 → Tesira → loa, không qua PC, nên chỉ mute `CL_Master` mới dừng được nó. Bản Tesira thật chờ các lệnh TTP nhóm A và G VERIFIED và kết nối TTP an toàn.
- **Vòng giả lập:**
  - dùng chính đường zone → lobe của bàn thử giả lập, lọc thông dải 100 Hz – 8 kHz, thêm trễ chung;
  - đóng vòng qua G và `CL_Master`;
  - H và G của vòng giả lập trùng với H và G dùng để dự đoán. Vì vậy đây là phép **tự kiểm** của toàn chuỗi, không phải bằng chứng cho cổng.
- **Mỗi cấu hình G, mỗi tập con lobe** (mọi lobe, từng lobe, và `n_worst_subsets` tập con xấu nhất):
  1. In dự đoán ρ và Nyquist, rồi hỏi `[y/N]`.
  2. Chờ phòng tắt 1 s khi `CL_Master` đang mute.
  3. Mở `CL_Master` ở `master* − start_offset_db`; bộ dò lấy nền ở mức này.
  4. Tăng `step_db` mỗi `dwell_s`.
  5. Khi trip: mute ngay, rồi hỏi trước khi reset guard.
  - Không bao giờ vượt `master* + max_overshoot_db`, và không bao giờ vượt trần tuyệt đối `max_master_db` (≤ +12 dB).
  - E-STOP: nhấn Enter. Vì vậy không chạy lệnh qua đường ống (`yes y | ...`): dòng được đưa vào sẽ bị coi là E-STOP.
- **Kết quả:** `validation-<ngày>.md` (bảng dự đoán so với đo, kết luận cổng theo cả ρ và Nyquist) và `ringout.json`, trong `output_dir`.
- **Thời gian:** cấu hình mẫu (3 cấu hình G, 21 lần ring-out) chạy khoảng 2 phút.

## Chạy thử với Scarlett 18i20 (trước khi có bàn thử Tesira)

Dùng Scarlett 18i20, M23 và một loa active để chạy thử thật toàn bộ chuỗi đo: thu phát âm thanh, E-STOP, deconvolution,
trễ, độ lặp và các kịch bản khảo sát 1.4 (trừ IntelliMix). Kết quả này **không** dùng làm bằng chứng cho cổng Phase 1:
theo ADR-0002, M23 phải đi vào Tesira.

**Cách nối** (`bench.scarlett.example.toml`):
- **Focusrite Control:** route Playback 1 ra **cả** Output 1 và Output 2.
- **Loa:** Output 1 → loa active (một zone).
- **Loopback:** dây vật lý Output 2 → Line In 3. Không dùng loopback ảo, vì dây vật lý đi qua cả DA lẫn AD như kích thích thật.
- **M23:** vào Input 1, bật 48 V.
- **Mic thứ hai:** mic bất kỳ vào Input 2, đóng vai một lobe (`L1`).
  - Phần phân tích khảo sát chỉ tính các lobe, không tính M23, nên cần mic này.
  - Nếu không có mic thứ hai: đặt `L1 = 1` (M23) và cho `m23_input` trỏ vào một input bỏ trống.
- Chỉ dùng một thiết bị. Không dùng aggregate device của macOS, vì đầu ra và đầu vào phải cùng một clock.

**Chạy:**
```bash
cp bench.scarlett.example.toml bench.local.toml
uv run --project ../engine python -m bench measure-h --config bench.local.toml
uv run --project ../engine python -m bench survey --config bench.local.toml
```

**Lưu ý:**
- **An toàn:** trần dBFS chỉ giới hạn tín hiệu số. Mức âm ra loa do núm Monitor và volume loa quyết định. **Bắt đầu với núm
  nhỏ** rồi tăng dần, sao cho mức đỉnh bản ghi trong báo cáo dưới −6 dBFS và PNR trên 60 dB.
- **Hướng dẫn Tesira:** script vẫn in các bước cho Tesira (`CL_MeasRouter`, `CL_Master`…). Với Scarlett, anh chỉ cần nhấn Enter.
- **Trễ Dante:** `dante_latency_ms = 0`, vì không có Dante. Block 512 mẫu (10,7 ms) giữ ngân sách E-STOP thoải mái.
- **Kiểm trễ:** đo một lần, rồi lùi M23 ra xa loa thêm đúng 1,00 m và đo lại. Trễ của M23 phải tăng khoảng 2,92 ms
  (343 m/s ở 20 °C).
- **Lệnh `measure-g`** không dùng được, vì không có đường thử G qua Tesira.

### Ring-out trên Scarlett (task 1.5): `ringout --scarlett`

```bash
uv run --project ../engine python -m bench ringout --config bench.local.toml --scarlett
```

- **Vòng hồi tiếp chạy trong phần mềm:** mic L1 → G → CL_Master → Output 1 → loa → phòng → L1. PC tự tính từng block, nên trip hoặc E-STOP làm loa im ở block kế tiếp (10,7 ms), không cần Tesira.
- Đây là âm thanh thật, nhưng **không** phải bằng chứng cho cổng Phase 1 (ADR-0002: không có MXA920 và Tesira).
- **Cách nối:** giống `measure-h` ở trên, bắt buộc có loopback (Output 2 → Line In 3). Cấu hình phải có đúng một zone. Mục `[ringout]` có sẵn trong `bench.scarlett.example.toml`: ba cấu hình G, delay điểm giao 0, 5 và 12 ms, để kiểm cả tần số hú lẫn mức.
- **Trình tự:**
  1. Mở stream một lần cho cả buổi.
  2. Hỏi `[y/N]`, rồi phát sweep `n_repeats` lần với CL_Master mute, trong cùng stream.
     - H của vòng được tính **so với sweep phát ra**, không so với loopback. Nhờ vậy H chứa đủ mọi thứ nằm trong vòng: trễ khứ hồi, núm Monitor, loa, mic, gain preamp.
     - Đường loopback (mức Output 2, gain Line In 3) không nằm trong vòng, nên không được chia ra.
     - Loopback chỉ dùng để báo trễ khứ hồi và kiểm rằng trễ này không đổi giữa các lần đo.
     - Các lần đo vẫn được lưu như `measure-h` (so với loopback), để so với các file đo khác.
  3. Dự đoán ρ và Nyquist với `common_latency_ms = 0`, vì trễ đã nằm trong H. Giá trị trong file cấu hình bị bỏ qua.
  4. Ring-out từng cấu hình, giống `--simulate`.
- **An toàn:**
  - Trong callback:
    - mức ra vượt trần zone (−12 dBFS) thì trip, không cắt ngọn;
    - thiết bị báo lỗi (overflow, underflow) khi vòng đang mở thì trip;
    - bộ dò chậm hơn 0,25 s so với âm thanh thì trip;
    - stream không trả block trong 1 s thì trip.
  - Sau khi đo xong H, thiết bị báo lỗi bất kỳ lúc nào cũng làm trip, kể cả khi vòng đang mute, vì lỗi đó có thể làm lệch trễ khứ hồi.
  - Sau khi trip, vòng chỉ mở lại khi ring-out đặt CL_Master lần mới.
  - CL_Master không vượt **+7 dB** với một lobe (trần đầu ra −12 dBFS, trừ trần mic −20 dBFS của bộ dò, trừ 1 dB; mỗi lần gấp đôi số lobe trừ thêm 6 dB), và điểm giao không vượt 0 dB. Nhờ vậy tiếng hú làm bộ dò trip (ghi được ngưỡng) trước khi trần đầu ra dừng cả buổi.
  - **Mức âm ra loa do núm Monitor và volume loa quyết định:** giữ nguyên như lúc chỉnh `measure-h`, đủ nhỏ để tiếng hú ở −20 dBFS tại mic (trần của bộ dò) vẫn chịu được.
  - Ngồi cạnh, tay sẵn ở núm Monitor. E-STOP: nhấn Enter.
- **Kết quả:** `validation-<ngày>.md` (ghi trễ khứ hồi), `ringout.json` và các file `Z1_run<k>` trong `output_dir/<ngày-giờ>-ringout-scarlett/`. Nếu buổi đo dừng giữa chừng (E-STOP, lỗi), các lần ring-out đã xong vẫn được lưu, kèm lý do dừng.
- **Băng dò:** `band_hz = [100, 12000]`, tránh ù điện 50 Hz (Q3 chờ anh chốt). Nếu tiếng ù 100/150 Hz làm bộ dò từ chối nền ("đỉnh có sẵn trong nền"), tắt nguồn gây ù hoặc nâng mép dưới.

Phần toán dùng lại nằm trong `engine/src/clarivo/dsp/` (`bands`, `quality`, `sweep`, `transfer`, `delay`) và `model/` (`dsp_matrix`, `open_loop`), có test. `spike/bench`
chỉ điều phối và có test riêng: `make spike`, nằm trong `make check`.
