---
bump: patch
title: Telegram turns log how long each stage took
---
## vi
### Sửa lỗi
- Mỗi lượt trả lời trên Telegram ghi một dòng `[tg timing]` vào nhật ký, tách thời gian chờ thành từng khâu: Telegram chuyển tin tới trễ bao lâu, tin nằm chờ bao lâu, engine trả tín hiệu đầu tiên sau bao lâu, chạy hết bao lâu, và gửi câu trả lời mất bao lâu. Nhờ vậy biết ngay bot chậm ở khâu nào.

## en
### Fixed
- Every Telegram turn writes one `[tg timing]` log line that splits the wait into stages: Telegram delivery delay, time in queue, time to the engine's first event, total engine time, and time to send the reply, so a slow reply points straight at its cause.
