---
bump: patch
title: Telegram turns on Claude Code keep the warm process when adaptive effort lowers the level
---
## vi
### Cải thiện
- Lượt Telegram chạy Claude Code không còn mở lại tiến trình `claude` chỉ vì cơ chế tự hạ mức suy luận (ví dụ high xuống low cho câu ngắn). Khi tiến trình chạy sẵn đang ở mức cao hơn, lượt đó giữ mức của tiến trình, nên không mất khoảng 10 giây khởi động lại. Mức cao hơn tiến trình vẫn mở lại như trước. Ghi sự kiện `effort.warm_kept`.
- Lượt Telegram qua Claude Code ghi `engine.first_output` (thời gian ra chữ đầu, có chạy sẵn hay không) như nhánh Codex, để đo được độ trễ trong `runtime.db`.

## en
### Improved
- Telegram turns on Claude Code no longer reopen the `claude` process just because adaptive effort lowered the level (for example high to low on a short message). When the warm process runs a higher effort, the turn keeps it and skips the roughly 10 second cold start. A higher level than the warm process still reopens it as before. Logged as `effort.warm_kept`.
- Telegram turns on Claude Code record `engine.first_output` (time to first output, warm or not) like the Codex branch, so their latency shows up in `runtime.db`.
