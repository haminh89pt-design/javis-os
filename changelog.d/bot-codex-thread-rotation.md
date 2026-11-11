---
bump: patch
title: Chatbot Codex threads start fresh once they grow, so replies stop slowing down over the day
---
## vi
### Sửa lỗi
- Chatbot chạy Codex (Zalo, Telegram khách) giờ tự mở mạch mới khi lượt vừa rồi vượt 2 triệu token vào, mồi lại bằng vài lượt gần nhất. Trước đây mạch của bot sống tới lần khởi động lại nên càng về tối mỗi lượt càng chậm: một bot học phí đo được từ 22-55 giây lên 80-183 giây mỗi lượt trong khi công cụ chỉ mất khoảng 1 giây.

## en
### Fixed
- Chatbots on Codex (Zalo, Telegram customers) now open a fresh thread once a turn passes 2 million input tokens, seeded with the last few turns. Before, a bot's thread lived until the server restarted, so turns got slower all day: one tuition bot went from 22-55 s to 80-183 s per turn while its tools took about 1 s.
