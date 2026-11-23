---
bump: minor
title: Telegram bots text like a person
---
## vi
### Thêm mới
- Câu trả lời tán gẫu được tách thành 2-3 tin ngắn, có hiện "đang nhập" giữa các tin, như người nhắn liền mấy tin.
- Báo cáo, số liệu, danh sách việc vẫn gửi gọn thành một tin như cũ.
- Lời cảm ơn, "ok", lời yêu thương có thể được đáp bằng một emoji thả lên tin của bạn.
- Mọi model đều nhận phong cách nhắn tin tự nhiên này, không chỉ các model nhẹ. Tắt tách tin bằng `JAVIS_TG_HUMAN_SPLIT=0`.

## en
### Added
- Chatty answers go out as 2-3 short bubbles with a typing pause between them, like a person texting.
- Reports, figures and task lists still arrive as one message.
- A thanks, "ok" or affection message can be answered with an emoji reaction on your message.
- Every model now gets the human texting style, not only the light ones. Turn splitting off with `JAVIS_TG_HUMAN_SPLIT=0`.
