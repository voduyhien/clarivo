# Câu hỏi mở của Phase 1, task 1.0–1.2 (2026-12-03)

Các câu hỏi này đã nêu trong plan của từng task và trong PR #16, #17, #18. Anh Hiển đã trả lời ngày 2026-12-03.
- Trong code, mỗi chỗ đang dùng giá trị đề xuất đều đánh dấu `PENDING-DECISION(task-1.x, Qn)`.
- Trạng thái: **đã quyết định** (2026-12-03). Mọi câu đều chọn đề xuất; các tag `PENDING-DECISION` trong code được gỡ ở PR tương ứng.
- Anh ghi quyết định vào dòng **Quyết định** của từng câu. Nếu chọn giá trị khác đề xuất, Claude Code sửa hằng số, test, và PR tương ứng.
- Mục có dấu 🎧 là quyết định âm học. Mục có dấu ⚠️ ảnh hưởng an toàn loa và tai.
- **Cần chốt trước task 1.3** (trước lần phát âm thật đầu tiên): 1.0-Q1, 1.0-Q2, 1.0-Q4, 1.0-B1, 1.1-Q1.

## Tóm tắt

| Mã | Câu hỏi | Đề xuất trong code (đã chốt) | Chặn |
|---|---|---|---|
| 1.0-Q1 ⚠️ | Trần mức đỉnh từng đường ra | zone −12, G test −20, loa giả −20 dBFS | 1.3 |
| 1.0-Q2 ⚠️🎧 | Trần âm học loa giả, đơn vị độ nhạy | 85 dBA @ 1 m; độ nhạy dBA Leq | 1.3 |
| 1.0-Q3 ⚠️ | Bắt đầu phát có phải ramp không | Không; fade-in của sweep lo | — |
| 1.0-Q4 ⚠️ | Sàn im lặng, nhịp ramp | −100 dB; 50 ms/bước | 1.3 |
| 1.0-B1 ⚠️ | Mức hiện tại đang trên trần | Từ chối | 1.3 |
| 1.1-Q1 🎧 | Fade của sweep | 50 ms / 10 ms nửa Hann | 1.3 |
| 1.1-Q2 🎧 | Farina 2000 hay Novák 2015 | Farina 2000 | — |
| 1.1-Q3 🎧 | Mức điều chuẩn | −60 dB trong băng, 0 dB ngoài, chuyển tiếp 1/3 oct | 1.3 |
| 1.1-Q4 🎧 | Định nghĩa trễ hệ thống | Đỉnh IR | 1.3 |
| 1.2-Q1 🎧 | Phạm vi G | Điểm giao, InGain, Master, ZoneLevel, trễ chung | 1.5 |
| 1.2-Q2 | Băng tìm tần số nguy hiểm | Toàn trục; 1.5 truyền 125 Hz – 8 kHz | 1.5 |
| 1.2-Q3 | Điểm giao tắt | Không có Crosspoint = gain 0; −100 dB giữ là −100 dB | — |
| 1.2-N1 🎧 | Sửa overview §4 và ghi phát hiện "tắt lobe có thể làm biên xấu đi" vào ADR-0010 | Có | 1.5 |

---

## Task 1.0: SafetyGuard (PR #16)

### 1.0-Q1 ⚠️ Trần mức đỉnh từng đường ra
- **Bối cảnh:** dBFS ở đây là mức **đỉnh** của tín hiệu số PC phát ra DVS. Guard không thấy gain phía sau trong Tesira (`CL_MeasRouter`, `CL_SpkLevel`, ampli). Vì vậy trần là lớp bảo vệ thứ nhất, không bảo đảm mức âm thực tế.
- **Đề xuất:**
  - `ZONE_STIMULUS` (qua `CL_MeasRouter` tới zone/loa): −12 dBFS;
  - `G_TEST` (`CL_GTestIn`; vẫn ra loa qua `CL_ZoneSum`): −20 dBFS;
  - `TALKER_SIMULATOR` (`CL_TalkerOut`, loa một driver nhỏ): −20 dBFS.
- **Hệ quả:** sweep sin có crest factor 3 dB, nên ở −12 dBFS đỉnh thì RMS là −15 dBFS. Mức âm thực tế do gain staging trong file Tesira quyết định.
- **Quyết định:** Đồng ý đề xuất: zone −12 dBFS, đường thử G −20 dBFS, loa giả −20 dBFS (đỉnh). (Anh Hiển, 2026-12-03)

### 1.0-Q2 ⚠️🎧 Trần âm học của loa giả và đơn vị độ nhạy
- **Đề xuất:** `MAX_TALKER_LEVEL_DBA_AT_1M = 85` dBA @ 1 m, cao hơn mức sweep mặc định 75 dBA 10 dB (B15). Trần này chỉ áp khi đã có hiệu chuẩn; nó chỉ siết trần dBFS, không bao giờ nới.
- **Định nghĩa độ nhạy đang dùng:** dBA Leq @ 1 m trên trục, đo với **tín hiệu hiệu chuẩn phát ở 0 dBFS đỉnh**. Khi đó `mức_dBA = độ_nhạy + mức_dBFS` đúng cho chính tín hiệu đó.
- **Chỗ chưa khớp:** B15 ghi độ nhạy là "dB SPL @ 1 m trên mỗi dBFS", tức không trọng số.
- **Anh chọn:** dBA hay dB SPL? Tín hiệu tham chiếu là gì (sweep của Clarivo, hay nhiễu hồng giới hạn băng)?
- **Quyết định:** Đồng ý đề xuất: trần 85 dBA @ 1 m. Độ nhạy tính bằng dBA Leq @ 1 m trên trục, tín hiệu tham chiếu là **sweep của Clarivo phát ở 0 dBFS đỉnh**. Sửa B15 cho khớp. (Anh Hiển, 2026-12-03)

### 1.0-Q3 ⚠️ Bắt đầu phát từ im lặng
- **Đề xuất:** guard chỉ kiểm mức đỉnh khi bắt đầu phát. Sweep tự có fade-in (1.1-Q1) nên vào êm. Ramp 3 dB/bước chỉ áp cho **thay đổi** mức hoặc gain đang đặt.
- **Phương án khác:** bắt buộc ramp từ sàn im lặng. Từ −100 lên −20 dBFS mất 27 bước, khoảng 1,35 s ở nhịp 50 ms.
- **Quyết định:** Đồng ý đề xuất: không ramp khi bắt đầu phát; fade-in của sweep đóng vai trò ramp. Mức sweep vẫn phải ≤ trần. (Anh Hiển, 2026-12-03)

### 1.0-Q4 ⚠️ Sàn im lặng và nhịp ramp
- **Đề xuất:** `SILENCE_FLOOR_DBFS = −100` dB, coi là mức thấp nhất của block Level Tesira. Em **chưa xác minh** con số này với tài liệu Biamp.
- **Đề xuất:** `RAMP_STEP_INTERVAL_MS = 50`, tức 3 dB mỗi 50 ms. Hiện chưa có code nào thực thi nhịp này; bộ thực thi ramp đến ở Phase 2.3.
- **Quyết định:** Đồng ý đề xuất: sàn −100 dB, 50 ms mỗi bước 3 dB. Anh xác minh con số −100 dB với tài liệu Biamp khi tra lệnh TTP. (Anh Hiển, 2026-12-03)

### 1.0-B1 ⚠️ Mức hiện tại đang nằm trên trần
- **Bối cảnh:** hai quy tắc xung đột nhau:
  - tiêu chí nghiệm thu 1.0 ghi "mọi mức trả ra ≤ trần";
  - quy tắc 3 dB yêu cầu hạ mức thì cũng phải ramp.
  
  Tình huống này xảy ra khi trần bị siết sau khi đã đặt mức (ví dụ sau hiệu chuẩn loa giả), hoặc khi caller đưa vào mức hiện tại sai.
- **Đề xuất trong code:** (c) **từ chối**, đúng theo chữ của tiêu chí nghiệm thu.
- **Phương án khác:**
  - (a) cho ramp xuống từ trên trần, giữ quy tắc 3 dB;
  - (b) nhảy thẳng về trần rồi mới ramp; bước nhảy có thể > 3 dB, nhưng là bước **xuống**.
- **Quyết định:** Đồng ý đề xuất: từ chối. Caller phải mute hoặc xử lý riêng. (Anh Hiển, 2026-12-03)

## Task 1.1: DSP tối thiểu (PR #17)

### 1.1-Q1 🎧 Fade của sweep
- **Đề xuất:** fade nửa Hann, fade-in 50 ms và fade-out 10 ms. Băng sweep do task 1.3 chọn; gợi ý 20 Hz – 20 kHz, rộng hơn băng voice lift 125 Hz – 8 kHz để còn dư ở mép.
- **Fade phủ dải tần nào:** fade áp lên sweep, nên nó phủ một **dải tần**, không phải một số chu kỳ.
  - Với sweep 1 s, 20 Hz – 20 kHz, fade-in 50 ms phủ từ f1 lên ≈ 1,4·f1 (nửa octave), nằm dưới băng cần đo.
  - Fade-out 10 ms phủ khoảng 0,1 octave cuối.
- **Quyết định:** Đồng ý đề xuất: fade-in 50 ms, fade-out 10 ms, nửa Hann. (Anh Hiển, 2026-12-03)

### 1.1-Q2 🎧 Farina 2000 hay sweep đồng bộ pha (Novák 2015)
- **Đề xuất:** Farina 2000, như phase file ghi.
- **Novák 2015:** IR hài nằm ở vị trí tính trước được, nhưng thời lượng sweep phải làm tròn theo f1. Chỉ cần nếu phân tích méo hài chi tiết; đề xuất để dành cho sau.
- **Quyết định:** Đồng ý đề xuất: Farina 2000. (Anh Hiển, 2026-12-03)

### 1.1-Q3 🎧 Mức điều chuẩn của hàm truyền hai kênh
- **Công thức:** `H = Y·X̄ / (|X|² + ε(f))`, trong đó ε tính tương đối theo `max|X|²`.
- **Đề xuất:** ε = −60 dB trong băng sweep, 0 dB ngoài băng, chuyển tiếp cos² dài 1/3 octave.
- **Hệ quả:**
  - Trong băng, sai lệch < 0,01 dB ở chỗ kích thích cách đỉnh ≤ 30 dB, và 0,086 dB ở chỗ cách đỉnh 40 dB. Sweep hồng 20 Hz – 20 kHz trải 30 dB.
  - Ngoài băng, nhiễu không bị khuếch đại. Đo được |H| = 8·10⁻⁷ khi có điều chuẩn, so với 0,81 khi bỏ.
- **Quyết định:** Đồng ý đề xuất: −60 dB trong băng, 0 dB ngoài băng, chuyển tiếp cos² 1/3 octave. (Anh Hiển, 2026-12-03)

### 1.1-Q4 🎧 Định nghĩa "trễ hệ thống"
- **Đề xuất:** thời điểm **đỉnh IR**, nội suy sinc, chính xác ≈ 0,001 mẫu. Với đường điện (loopback, G test), đỉnh đúng là thời điểm tới.
- **Rủi ro với đường âm:** phản xạ có thể mạnh hơn tiếng trực tiếp. Test tổng hợp đã gặp đúng trường hợp này khi đuôi IR ở −10 dB RMS.
- **Phương án khác:** thời điểm tới đầu tiên, theo ngưỡng so với đỉnh. Precedence ở Phase 4 cần cách này; đề xuất làm ở task 2.x.
- **Quyết định:** Đồng ý đề xuất: đỉnh IR (nội suy sinc dưới mẫu) cho Phase 1. Phương pháp first-arrival để Phase 2, khi cần Haas tại ghế. (Anh Hiển, 2026-12-03)

## Task 1.2: Toán vòng hở (PR #18)

### 1.2-Q1 🎧 Phạm vi G ở Phase 1
- **Đề xuất trong code:** G gồm level + delay điểm giao `CL_Matrix`, `CL_InGain`, `CL_Master`, `CL_ZoneLevel`, và trễ chung Dante/Tesira. Limiter = 1 (B16).
- **Chưa có:**
  - `CL_InFilter` (HPF/LPF) và `CL_ZonePEQ`;
  - `CL_Gate`;
  - các nút **mute** của InGain, Master và điểm giao. Hiện biểu diễn tầng bị mute bằng cách bỏ điểm giao của nó.
- **Hệ quả:** thiếu HPF/LPF nên biên dự đoán ngoài băng voice lift bị **bi quan**: dự đoán nguy hiểm hơn thực tế.
- **Anh chọn:** thêm HPF/LPF Butterworth chuẩn ngay, hay chờ xác minh công thức bộ lọc Tesira (xem `docs/bench/device-commands-1.3.md`)?
- **Quyết định:** Đồng ý đề xuất: giữ phạm vi hiện tại. Thêm InFilter và ZonePEQ khi anh đã xác minh công thức biquad của Tesira (C8, C9 trong `docs/bench/device-commands-1.3.md`). (Anh Hiển, 2026-12-03)

### 1.2-Q2 Băng tìm tần số nguy hiểm nhất
- **Đề xuất:** mặc định là toàn trục; task 1.5 truyền 125 Hz – 8 kHz.
- **Lưu ý:** toàn trục gồm cả bin DC và Nyquist, nơi H đo được không đáng tin, nên "tần số nguy hiểm" có thể rơi vào đó.
- **Anh chọn:** đặt 125 Hz – 8 kHz làm mặc định không?
- **Quyết định:** Đồng ý đề xuất: mặc định toàn trục; task 1.5 truyền 125 Hz – 8 kHz. (Anh Hiển, 2026-12-03)

### 1.2-Q3 Điểm giao tắt
- **Đề xuất:** điểm giao **tắt** = không có `Crosspoint` (gain 0). Level −100 dB được giữ đúng là −100 dB, không coi là tắt.
- **Quyết định:** Đồng ý đề xuất. (Anh Hiển, 2026-12-03)

### 1.2-N1 🎧 Ghi phát hiện về gate vào ADR-0010
- **Phát hiện** (reviewer, đã có test): "mọi lobe mở" **không** phải trường hợp xấu nhất cho ổn định.
  - Hai đường có thể triệt tiêu nhau một phần về pha, nên tắt một lobe có thể làm biên giảm.
  - Ví dụ: G = [1, 1], H = [1, −0,9]ᵀ cho biên +20 dB khi cả hai lobe mở, và 0 dB khi tắt lobe 2.
- **Mâu thuẫn với tài liệu hiện có:**
  - `docs/spec/00-overview.md` §4 ghi mức an toàn *Ổn định* là "biên ≥ 6 dB khi **mọi lobe cùng mở** (trường hợp xấu nhất, không phụ thuộc gating)". Phần trong ngoặc là **sai**: với hệ nhiều kênh, mọi lobe mở không phải cận trên.
  - `tesira-template.md` §3 ghi "thiết kế phải ổn định cả khi mọi lobe mở". Câu đó vẫn đúng, nhưng chưa đủ.
  - B13 nói tới tập con khi dùng gate, và là cách đúng; nhưng B13 vẫn dựa trên giả định "mọi lobe mở = xấu nhất" khi không gate.
- **Đề xuất:** sửa overview §4 (bỏ "trường hợp xấu nhất, không phụ thuộc gating"), và thêm vào ADR-0010: "Nếu dùng `CL_Gate`, phải kiểm ổn định cho mọi tập con lobe có thể mở cùng lúc, hoặc cho tập con xấu nhất tìm bằng tính toán." Task 1.5 đã định ring-out với từng tập con.
- Cũng nên ghi rõ:
  - biên chỉ bất biến với **pha chung** của mọi đường (ví dụ trễ Tesira);
  - **pha tương đối** giữa các đường (delay điểm giao, người đi lại, nhiệt độ) làm biên thay đổi, và khoản này thuộc ngân sách bất định ở task 1.4.
- **Quyết định:** Đồng ý đề xuất: sửa overview §4 và bổ sung ADR-0010 (kiểm ổn định cho các tập con lobe bị gate; biên chỉ bất biến với pha chung). Thuật toán tìm tập con xấu nhất để Phase 3 (solver). (Anh Hiển, 2026-12-03)
