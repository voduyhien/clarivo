# ADR-0009: MXA920 chạy Steerable Coverage (lobe cố định) cho voice lift

- Trạng thái: Đã chấp nhận (thay bản cũ "output riêng từng coverage area")
- Ngày: 2026-12-03

## Bối cảnh
Mô hình hồi tiếp cần đường zone → mic **bất biến theo thời gian**. Ở Automatic Coverage, MXA920 tự xoay
búp thu theo người nói nên hàm truyền thay đổi liên tục. Shure khuyến nghị Steerable Coverage cho voice lift:
tối đa 8 lobe đặt cố định, mỗi lobe một output riêng để định tuyến tới từng zone loa.

## Quyết định
- Voice lift dùng **Steerable Coverage**; mỗi lobe là một kênh vào ma trận. Thực thể domain là `Lobe`
  (vị trí ngắm 3D, độ rộng), thuộc một `MicArray`.
- Trên các kênh lobe dùng cho voice lift: tắt AGC, giảm nhiễu, AEC và automix nội bộ của MXA920
  (tên tham số và hành vi thật xác minh ở Phase 1).
- N = 10 × 8 = 80 lobe > 64 kênh DVS → đo H theo lô.
- Automatic Coverage nằm ngoài phạm vi v1.

## Hệ quả
- H đo một lần là dùng được; dự đoán có cơ sở.
- Kỹ sư phải đặt lobe theo chỗ ngồi/vị trí người nói; Clarivo hỗ trợ bằng cách vẽ lobe trên mặt bằng và
  gợi ý lobe nào đang "nhìn" vào loa (từ H).
- Phòng vừa cần hội nghị vừa cần voice lift: nhánh hội nghị có thể cần cấu hình riêng — ngoài phạm vi v1.
