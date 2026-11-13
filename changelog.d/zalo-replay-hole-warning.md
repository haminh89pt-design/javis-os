---
bump: patch
title: Zalo bots warn when a long outage was never replayed
---
## vi
### Sửa lỗi
- Sau một lần mất kết nối Zalo từ 15 phút trở lên (vd tắt máy qua đêm), nếu Zalo không phát lại tin nào trong khoảng đó thì lượt đọc bù báo lên chuông, ghi rõ khung giờ bị hở để nhắc phụ huynh gửi lại bill. Trước đây javis-zalo vẫn ghi khoảng đó là "đã lấy đủ" và lượt đọc bù im lặng với 0 ảnh.

## en
### Fixed
- After a Zalo outage of 15 minutes or more (a machine off overnight, say), the catch-up scan rings the bell with the exact period when Zalo replayed nothing from it, so parents can be asked to resend bills. javis-zalo used to mark such a period recovered and the scan stayed silent with 0 photos.
