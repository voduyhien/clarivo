# ADR-0014: Vẽ 2D, lưu 3D; vùng sàn có cao độ (sàn dốc, bậc, bục)

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
Khoảng cách thật loa–tai, miệng–mic, loa–mic là khoảng cách 3D và quyết định delay, mức, EAD.
Hội trường và giảng đường có sàn dốc hoặc bậc; phòng có bục sân khấu.

## Quyết định
- Kỹ sư vẽ trên mặt bằng 2D; mọi đối tượng lưu `Point3D`. Chiều cao là thuộc tính, có mặc định:
  tai người ngồi 1,2 m; miệng ngồi 1,2 m / đứng 1,6 m; loa trần và MXA920 bằng cao độ trần; M23 1,2 m.
- Cao độ của ghế, người nói, điểm đo là **cao độ so với sàn tại chỗ**; cao độ tuyệt đối = cao độ sàn + giá trị đó.
- `FloorRegion`: đa giác trên mặt bằng có cao độ sàn, kiểu PHẲNG (bục, bậc) hoặc DỐC (cao độ tại hai cạnh, nội suy tuyến tính).
  Ngoài mọi vùng thì sàn = 0. Vùng không được chồng lên nhau. Công cụ dãy ghế có tham số "mỗi hàng nâng".
- Loa và MXA920 lưu cao độ tuyệt đối riêng từng thiết bị (đủ cho trần giật cấp, loa treo tường với góc ngang và góc chúi).
  **Không mô hình hoá hình dạng trần** — kết quả dựa trên số đo, không dựa trên mô phỏng phản xạ.
- UI: panel thuộc tính (sửa hàng loạt), mặt cắt đứng theo đường cắt bất kỳ, khung nhìn 3D chỉ để xem.
- Kiểm tra chéo: delay đo được lệch khoảng cách 3D trên bản vẽ quá ngưỡng → cảnh báo vị trí trên bản vẽ có thể sai.

## Hệ quả
Hình học là điểm khởi đầu và công cụ kiểm tra; sai vài chục cm không làm hỏng kết quả căn chỉnh.
VirtualRoom (phòng hộp) bỏ qua FloorRegion ngoài việc đặt đúng cao độ nguồn và điểm thu.
