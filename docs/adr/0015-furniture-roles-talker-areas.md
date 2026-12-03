# ADR-0015: Nội thất, vai trò chỗ ngồi, khu vực người nói, mẫu phòng

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-03

## Bối cảnh
Kỹ sư cần vẽ phòng như bản thiết kế nội thất thật: bàn, ghế quanh bàn, bảng, khu vực thầy giáo đứng.
Các đối tượng này không chỉ để nhìn: chúng cho biết **ai nói, ai nghe, quay mặt về đâu**.

## Quyết định
- **Furniture** (không tham gia tính âm học, chỉ sinh và ràng buộc hình học):
  `Table` (CHỮ NHẬT | VUÔNG | TRÒN | OVAL | CHỮ U | tuỳ ý đa giác; kích thước, góc xoay, cao độ mặt bàn 0,75 m),
  `Board` (bảng/màn hình: đoạn thẳng trên tường, có hướng mặt), `Lectern` (bục phát biểu), `Obstacle` (cột, tủ).
- **Sinh ghế theo bàn**: chọn bàn → số ghế mỗi cạnh hoặc khoảng cách ghế → ghế tự đặt quanh bàn và **quay mặt vào bàn**.
  Dời/xoay bàn thì ghế đi theo; vẫn sửa, xoá, thêm từng ghế. Ghế có `facing` (hướng quay mặt).
- **Vai trò chỗ ngồi** `SeatRole`: NGHE | NÓI VÀ NGHE. Phòng họp: mặc định mọi ghế quanh bàn là NÓI VÀ NGHE
  (many-to-many). Lớp học: ghế học sinh mặc định NGHE, đổi được (hỏi đáp).
- **TalkerArea** (khu vực người nói): đa giác (vd dải trước bảng), cao độ miệng 1,6 m, hướng mặc định vuông góc ra xa `Board`.
  Phần mềm lấy **điểm đại diện** trong vùng (tâm + các điểm biên xa nhau, số điểm cấu hình được) làm TalkerPosition để đo D và M.
- **Nhóm người nói theo lobe**: ghế NÓI VÀ NGHE được gán vào lobe gần điểm ngắm nhất; mỗi nhóm có một hoặc hai vị trí đại diện để đặt
  loa giả. Không đo từng ghế nói — số phép đo tăng theo số lobe, không theo số ghế.
- **Mẫu phòng** (tạo nhanh, sửa được mọi thứ sau đó): Lớp học (bảng + khu thầy + dãy bàn ghế), Phòng họp bàn dài, Bàn chữ U,
  Bàn tròn, Hội trường (ghế dãy, sàn dốc tuỳ chọn), Phòng đào tạo (cụm bàn nhóm).
- Dữ liệu dùng cho tính toán: vị trí và hướng tai (ghế), vị trí và hướng miệng (ghế nói, TalkerArea), nhóm người nói ↔ lobe,
  gợi ý đặt lobe (phủ các nhóm người nói) và gợi ý điểm đo. Bàn, bảng, vật cản **không** đưa vào mô hình âm học — ảnh hưởng của chúng
  đã nằm trong số đo.

## Hệ quả
- Kiểm tra hợp lệ: ghế không chồng bàn/vật cản; ghế NÓI không thuộc lobe nào → cảnh báo "chỗ này nói không ai nghe thấy".
- Loa giả người nói đặt theo `facing` của vị trí đại diện (ảnh hưởng tới D và M).
- Mẫu phòng và bảng công cụ kéo–thả là phần chính của trải nghiệm "thân thiện, dễ dùng".
