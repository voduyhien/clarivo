# Đặc tả tổng quan — VoiceLift Tuner

> Tài liệu gốc về chức năng. Mọi giai đoạn phát triển đều đối chiếu với file này.
> Thuật ngữ tiếng Anh giữ nguyên khi là thuật ngữ chuyên ngành.

## 1. Mục tiêu sản phẩm

Phần mềm desktop (macOS + Windows) giúp kỹ sư AV **đo, tính toán, áp cấu hình và nghiệm thu**
hệ thống voice lift dùng Shure MXA920 + Biamp Tesira, có **biên hồi tiếp được dự đoán và kiểm chứng**,
cùng báo cáo nghiệm thu có số liệu.

## 2. Phần cứng mục tiêu

| Thành phần | Phạm vi |
|---|---|
| Microphone | Shure MXA920, N = 1..10, tối đa 8 coverage area mỗi mic, lấy **output riêng từng coverage area** |
| DSP | Biamp Tesira (dùng file thiết kế theo template — xem `tesira-template.md`) |
| Loa | M = 4..40, gom thành zone |
| Mic đo | Earthworks M23 cắm vào **analog input của Tesira** (ADR-0002) |
| I/O PC | Dante Virtual Soundcard (tối đa 64 kênh) |
| Loa giả người nói | Loa nhỏ có dây từ output Tesira (đo hàm truyền) hoặc tự phát WAV (STIPA) |

## 3. Mô hình dữ liệu

```
Project (tên, khách hàng, địa điểm, kỹ sư, ngày tạo, đơn vị hiển thị m | ft)
 └─ Room (tên, kích thước, chiều cao trần, ghi chú bề mặt)
     ├─ Layout
     │   ├─ Seat[] (tên A1.., vị trí 3D, cao độ tai mặc định 1.2 m)
     │   ├─ SpeakerZone[] → Speaker[] (model, vị trí, cao độ, hướng chiếu, output Tesira)
     │   ├─ MicArray[] (MXA920: IP, vị trí, cao độ) → CoverageArea[] (đa giác, input Tesira)
     │   ├─ TalkerPosition[] (vị trí, cao độ miệng 1.6/1.2 m, hướng quay mặt, mức giọng)
     │   └─ MeasurementPoint[] (sinh tự động từ ghế, sửa được)
     ├─ DeviceConfig (Tesira IP, template version, ánh xạ kênh, DVS device)
     ├─ Session[] (ngày giờ, kỹ sư, điều kiện phòng: HVAC, cửa, rèm, số người, nhiệt độ, ghi chú)
     │   └─ Measurement[] (loại, nguồn, điểm thu, IR WAV, kết quả, hash cấu hình lúc đo)
     ├─ Plan[] (phương án tính toán: mục tiêu, ma trận gain/delay/EQ, dự đoán)
     └─ TesiraSnapshot[] (trạng thái trước/sau khi áp)
```

Quy tắc:
- Lưu nội bộ bằng **mét**; hiển thị m hoặc ft-in.
- Số lượng loa/mic **đếm từ bản vẽ**; có thể nhập số theo thiết kế để cảnh báo lệch.
- Mỗi Measurement gắn **hash hình học** của các đối tượng liên quan và **hash cấu hình Tesira**.
  Khi đối tượng bị dời/sửa → Measurement liên quan bị đánh dấu **cần đo lại (stale)**.

## 4. Quy trình làm việc (wizard 9 bước, làm tiếp được nhiều ngày)

| Bước | Tên | Kết quả chính |
|---|---|---|
| ① | Mặt bằng | Phòng, ghế, loa, mic, coverage, người nói, điểm đo |
| ② | Kết nối | Kiểm tra template Tesira, MXA920, DVS; hiệu chuẩn M23 (94 dB); snapshot ban đầu |
| ③ | Line check | Đúng kênh, phân cực, mức; nền ồn phòng & từng coverage; gain structure |
| ④ | Loa → Ghế | IR tại điểm đo; RT60/EDT/C50 theo octave; EQ zone; bản đồ mức & độ đồng đều |
| ⑤ | Loa → Mic | Cố định xử lý MXA920; ma trận H(f) [loa × coverage]; heatmap ghép âm |
| ⑥ | Tính toán | Mục tiêu → ma trận gain, delay, EQ; biên hồi tiếp dự đoán; bản đồ lift & STI dự đoán |
| ⑦ | Loa giả | Lift thật, STIPA, kiểm tra Haas, so với dự đoán, theo từng vị trí người nói |
| ⑧ | Ring-out | Tăng dần có bảo vệ; ghi ngưỡng thật; so với dự đoán |
| ⑨ | Báo cáo | PDF nghiệm thu; lưu preset & dự án |

Trạng thái wizard được lưu; mở dự án là quay lại đúng bước đang dở.

## 5. Thuật toán cốt lõi

- **Kích thích**: exponential sine sweep (Farina 2000); pink noise cho line check; STIPA cho STI.
- **Đo hai kênh**: mọi phép đo chia cho kênh **loopback tham chiếu** trong Tesira để loại độ trễ DVS/DSP.
- **Phân tích IR**: Schroeder backward integration, bù nhiễu (Lundeby), EDT/T20/T30, C50/D50 (ISO 3382).
- **STI**: phương pháp gián tiếp từ IR + mức ồn, và phương pháp trực tiếp STIPA (IEC 60268-16:2020).
- **Hồi tiếp nhiều kênh**: L(f) = G(f)·H(f); biên hồi tiếp = −20·log10(max|λ(L(f))|) trên toàn dải
  (tiêu chí Nyquist tổng quát).
- **Solver**: tối đa hoá lift/STI tại ghế với ràng buộc biên ≥ mục tiêu; delay từ hình học + offset Haas.
- **Ồn khán giả**: mỗi người là một nguồn (mức theo kịch bản); trường trực tiếp + trường vang từ RT60 đo;
  tính cả ồn lọt vào coverage area và bị khuếch đại qua ma trận.

## 6. Tiêu chí nghiệm thu mặc định (chỉnh được theo dự án)

| Chỉ tiêu | Mặc định |
|---|---|
| Biên hồi tiếp | ≥ 6 dB |
| STI tại ghế (có ồn khán giả) | ≥ 0.60 |
| Độ đồng đều mức 500 Hz–4 kHz | ±3 dB |
| Lift tại hàng cuối | +4 … +8 dB |
| Haas | Tiếng trực tiếp tới trước; tiếng loa trễ 5–30 ms; không vượt trực tiếp quá ~10 dB |

## 7. An toàn

- Giới hạn mức phát, ramp gain, nút dừng khẩn cấp (laptop + iPad), bộ phát hiện hồi tiếp luôn chạy.
- Mất kết nối / lỗi → tắt kích thích, khôi phục snapshot an toàn.

## 8. Giao diện

- Desktop Tauri; giao diện tối; trình vẽ mặt bằng chính xác (nhập số, snap, thước đo, DXF nền,
  công cụ dãy ghế thẳng/cong, mặt cắt đứng); cửa sổ đo (IR, biên độ/pha, RTA, RT60, biên hồi tiếp);
  heatmap; chế độ **iPad qua LAN** (có mã ghép nối) cho người cầm mic đo.

## 9. Ngoài phạm vi phiên bản 1

- DSP khác Tesira (Q-SYS, Symetrix) — kiến trúc cho phép thêm sau.
- Mô phỏng âm học ray-tracing đầy đủ trước khi có phòng thật.
- Điều khiển Dante routing tự động (người dùng route bằng Dante Controller theo hướng dẫn).
