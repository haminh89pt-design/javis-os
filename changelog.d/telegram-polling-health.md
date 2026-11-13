---
bump: patch
title: Telegram polling reports connection failures accurately
---
## vi
### Sửa lỗi
- Telegram hiển thị lỗi khi vòng nhận tin mất kết nối và tự xoá lỗi khi kết nối phục hồi. Nhật ký lỗi có thời gian để đối chiếu sự cố và không ghi địa chỉ có thể chứa token bot.

## en
### Fixed
- Telegram shows polling connection errors and clears them after recovery. Polling error logs include timestamps for diagnosis without recording URLs that may contain the bot token.
