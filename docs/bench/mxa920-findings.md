# Khảo sát MXA920 (task 1.4)

Trạng thái: **khung, chờ số đo bàn thử.** Script đã sẵn sàng và đã chạy hết quy trình trên bàn thử giả lập. Các mục
"Kết quả" và "Kết luận" được điền sau khi anh chạy trên MXA920 thật.

## Mục đích

Cổng Phase 1 cần hai con số:
1. **Cấu hình MXA920 cho H lặp lại ≤ 0,5 dB** (200 Hz – 8 kHz). Cấu hình này sẽ được ghi vào ADR-0009.
2. **Ngân sách bất định (dB)** cộng vào biên mục tiêu (`docs/spec/00-overview.md`, "Yêu cầu đo để mô hình tin được").

Ngân sách phải tính cả thay đổi **pha tương đối** giữa các đường: người đi lại, cửa, nhiệt độ. Những thay đổi này làm đổi
ρ(G·H) dù |H| gần như không đổi (`engine/src/clarivo/model/open_loop.py`).

## Cách chạy

```bash
cd spike
uv run --project ../engine python -m bench survey --config bench.local.toml
# Dựng lại báo cáo từ file đã lưu, không phát âm:
uv run --project ../engine python -m bench survey-report --dir ~/ClarivoBench/<ngày-giờ>-survey
```

- Các kịch bản lấy từ mục `[[survey.scenario]]` trong file cấu hình; kịch bản đầu tiên là tham chiếu.
- Với mỗi kịch bản, script in hướng dẫn rồi chờ Enter. Sau đó nó đo H của mọi zone, hỏi `[y/N]` trước mỗi zone như
  `measure-h`.
- Script không gửi lệnh nào tới MXA920 hay Tesira (F2, F3 trong `device-commands-1.3.md` còn TO VERIFY): anh bật/tắt IntelliMix
  bằng tay.
- Giữ nguyên gain MXA920 và vị trí lobe trong suốt khảo sát; nếu phải đổi thì bắt đầu khảo sát mới.

## Kịch bản (file mẫu `spike/bench.example.toml`)

| Kịch bản | Điều kiện | Số lần | Tính vào ngân sách |
|---|---|---|---|
| `ref` | IntelliMix tắt/bypass, cửa đóng, phòng trống | 3 | có |
| `intellimix_on` | Bật AGC + NR + automix (AEC để tắt: không có tín hiệu tham chiếu xa) | 3 | không: để chứng minh phải tắt |
| `people_walking` | 1–2 người đi lại liên tục giữa loa và MXA920 trong lúc đo | 5 | có |
| `door_open` | Mở cửa | 3 | có |
| `level_minus_10` | Như `ref`, mức phát −10 dB | 3 | không: kiểm tuyến tính |

Muốn thử thêm điều kiện khác, anh thêm một bảng `[[survey.scenario]]`, không cần sửa code. Ví dụ: bật riêng từng chức năng
IntelliMix, hoặc đo lúc điều hoà chạy.

## Các chỉ số trong báo cáo

Mọi chỉ số chỉ tính trên các lobe (M23 không thuộc H) và trong băng 200 Hz – 8 kHz.
- **Độ lặp:** max − min của |H| giữa các lần đo trong cùng một kịch bản, theo dải 1/3 octave.
  - Tóm tắt bằng P95 và giá trị lớn nhất trên mọi (lobe, zone, dải).
  - Bản băng hẹp chỉ để tham khảo: giá trị max của nó bị các điểm lõm sâu của H chi phối.
- **|ΔH|:** mức dải trung bình của kịch bản trừ mức dải trung bình của tham chiếu.
- **Δ biên:**
  - Biên ổn định −20·log10 ρ(G·H) được tính với G tham chiếu: mọi điểm giao 0 dB, không delay.
  - Lấy giá trị nhỏ nhất trong từng dải, vì vòng hú ở bin xấu nhất.
  - Trừ biên trung bình của tham chiếu. Giá trị âm nghĩa là biên giảm.
  - G đều có hạng 1 (g·1·1ᵀ), nên G·H chỉ có một trị riêng khác 0 là g·Σ H_lz. Vì vậy biên đúng bằng **−20·log10 |Σ H|**:
    tổng đồng pha của mọi đường lobe × zone, ứng với trường hợp "mọi lobe tới mọi zone, không mix-minus".
  - Δ biên không phụ thuộc mức gain hay trễ chung chọn cho G, và vẫn thấy thay đổi pha tương đối giữa các đường. Nhưng nó
    đánh trọng số các đường khác với G mix-minus thật, và không phân biệt lobe với zone.
- **PNR trung vị:** khi hạ mức 10 dB, PNR phải giảm **ít nhất** 10 dB.
  - Trên bàn thử giả lập nó giảm khoảng 12 dB. Phần dư đến từ các bin gần mép băng sweep, nơi nhiễu loopback vượt ngưỡng
    điều chuẩn −60 dB.
  - Nếu PNR giảm ít hơn 10 dB thì nền "nhiễu" phụ thuộc vào tín hiệu, ví dụ méo hoặc tiếng vang chưa tắt.
- **Ngân sách đề xuất:** |Δ biên| lớn nhất trên các kịch bản tính vào ngân sách, làm tròn lên bội 0,5 dB.

## Giả định cần anh kiểm

1. **Δ biên tính với G đều** chỉ là đại diện. Với G mix-minus hoặc G có delay, trọng số các đường khác đi. Task 1.5 tính lại Δ
   biên bằng các H đo ở đây với 3 cấu hình G thật.
2. **Cực tiểu trong dải nhạy với nhiễu.** Trên bàn thử giả lập, khi chỉ có nhiễu, Δ biên tới 0,05 dB (sweep 1 s). Dùng sweep 5 s
   và kiểm PNR trước khi kết luận.
3. **Người đi lại trong lúc sweep** cho ra một H "nhoè" chứ không phải H tức thời. Em coi đây là đúng thứ cần đo, vì voice lift
   cũng chạy trong lúc có người đi lại.
4. **Kiểm tuyến tính chỉ hạ mức**, vì trần zone là −12 dBFS và mức tham chiếu là −20 dBFS. Méo ở mức vận hành cao hơn không
   được kiểm ở đây.
5. **H_k ghép từ lần đo k của từng zone.** Các zone đo lần lượt, không đồng thời.

## Kết quả — chờ số đo bàn thử

(Dán bảng "Tổng hợp" của `report.md` vào đây, kèm ngày đo, phòng, sơ đồ trong `docs/bench/bench-setup.md`, cấu hình lobe và
gain MXA920.)

## Kết luận — chờ số đo bàn thử

- Cấu hình MXA920 cho H lặp lại ≤ 0,5 dB: …
- Ngân sách bất định: … dB (đề xuất từ script: …; anh chốt).
- IntelliMix bật làm H thay đổi …, xác nhận / không xác nhận việc tắt trong ADR-0009.
- Tuyến tính: |ΔH| giữa hai mức = … dB.

## Việc sau khi có số

- Ghi cấu hình MXA920 đã chọn vào ADR-0009 (mục cổng Phase 1: "cấu hình đó ghi vào ADR-0009").
- Ghi ngân sách vào `docs/spec/00-overview.md`.
- Chốt các câu hỏi 1.4-Q1..Q5 (`PENDING-DECISION(task-1.4, Qn)`: Q1, Q2 trong `spike/bench/survey_analysis.py`; Q3–Q5 trong
  `spike/bench.example.toml`).
