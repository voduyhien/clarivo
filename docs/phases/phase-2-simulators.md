# Phase 2 — Ports và bộ giả lập

**Mục tiêu:** định nghĩa interface thiết bị và xây phòng ảo + Tesira/MXA920 giả để chạy use case không cần phần cứng.
**Tag:** `v0.2-sim`
**Phụ thuộc:** Phase 1.

## 2.1 — Ports
```
/task 2.1
Trong ports/: định nghĩa Protocol nhỏ, đúng việc (ADR-0001):
- AudioIO: liệt kê kênh, play_and_record(stimulus theo kênh phát, danh sách kênh thu) → bản ghi, có hủy giữa chừng.
- DspController: kết nối/kiểm tra template, set/get gain điểm giao matrix, delay zone, PEQ, level/mute,
  router đo, snapshot/restore.
- MicArrayController: liệt kê coverage, freeze_processing()/restore_processing(), gain kênh.
- Clock, ProjectRepository (chỉ khai báo, cài đặt ở Phase 5).
Kiểu dữ liệu trao đổi là value object trong domain/ hoặc dataclass trong ports/, không dùng dict tự do.
Viết SafetyGuard trong application/: giới hạn mức, ramp, e-stop, callback dò hồi tiếp; mọi phát âm đi qua nó.
Test SafetyGuard bằng fake đơn giản.
```

## 2.2 — VirtualRoom
```
/task 2.2
Trong adapters/sim/virtual_room/: dựng phòng hộp từ domain Room (pyroomacoustics, image-source +
hấp thụ theo octave cấu hình được), sinh IR loa→ghế, loa→coverage area (xấp xỉ điểm thu có hướng tại
tâm coverage, cao độ trần — ghi rõ giả định), loa giả người nói→ghế/coverage. Thêm nền ồn.
Cài AudioIO giả: nhận kích thích + trạng thái FakeTesira (routing/gain/delay/EQ) → tạo bản ghi tại
M23 (đặt ở điểm đo hiện tại) và tại các coverage. Kết quả xác định theo seed.
Test: RT60 đo lại từ IR mô phỏng khớp Sabine/Eyring trong ngưỡng biện giải; trễ khớp khoảng cách/c.
```

## 2.3 — FakeTesira
```
/task 2.3
Trong adapters/sim/fake_tesira/: server TCP asyncio nói TTP với đúng tập lệnh trong
docs/spec/device-protocols.md (kể cả banner, +OK, -ERR). Lưu trạng thái block theo
docs/spec/tesira-template.md. Có thể nạp "thiết kế thiếu tag" để test bước kiểm tra template.
Viết adapter thật adapters/tesira_ttp/ (client) dùng được cho cả server giả và thiết bị thật:
bảng lệnh tập trung một chỗ, hàng đợi lệnh, timeout, kết nối lại. Contract test trong tests/contract/
chạy với FakeTesira (thiết bị thật sẽ thêm ở Phase 4).
```

## 2.4 — FakeMXA920
```
/task 2.4
Tương tự 2.3 cho Shure command strings (TCP 2202): server giả + client adapters/shure_mxa/ + contract test.
Lệnh nào trong device-protocols.md còn TO VERIFY thì cài sau một hàm tên rõ ràng và ghi chú TODO(verify).
```

## 2.5 — Use case đầu tiên chạy trọn
```
/task 2.5
Trong application/: RunLineCheck (nhận diện kênh, phân cực, mức, nền ồn) và MeasureSpeakerToSeat
(sweep từng loa, đo tại điểm đo, lưu IR + kết quả phân tích). Lắp trong bootstrap.py một cấu hình "simulation".
Integration test: phòng ảo 12 x 9 x 3.2 m, 2 MXA920, 8 loa — line check phát hiện được một loa bị đảo
phân cực và một loa sai kênh do test cố tình cài; MeasureSpeakerToSeat ra RT60 khớp phòng ảo.
```

## Cổng nghiệm thu
- [ ] Contract test xanh cho FakeTesira và FakeMXA920
- [ ] Integration test 2.5 xanh trong CI
- [ ] SafetyGuard có test cho e-stop, ramp, giới hạn mức
- [ ] Anh Hiển review danh sách phương thức của các port (đủ, không thừa)
- [ ] `/gate 2` kết luận ĐẠT
