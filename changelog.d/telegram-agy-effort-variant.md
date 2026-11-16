---
bump: patch
title: Telegram turns on Antigravity switch to a lower model variant when adaptive effort lowers the level
---
## vi
### Cải thiện
- Lượt Telegram chạy Antigravity không còn dùng biến thể xhigh cho câu ngắn. Antigravity ghi mức suy luận trong tên model, nên trước đây cơ chế tự hạ mức chỉ thêm câu nhắc vào prompt, một câu "ok" vẫn mất 1 đến 4 phút. Giờ khi lượt được tự hạ mức, bot chuyển sang biến thể thấp hơn của cùng model (ví dụ `gemini-4-hydrogen-xhigh` xuống `-low`), chỉ khi biến thể đó có trong catalog và không bao giờ cao hơn biến thể chủ đã chọn. Ghi sự kiện `effort.agy_variant`.
- Lượt Telegram qua Antigravity ghi `engine.first_output` để đo được độ trễ trong `runtime.db`.

## en
### Improved
- Telegram turns on Antigravity no longer run the xhigh variant for short messages. Antigravity carries effort in the model name, so adaptive effort only added a prompt hint and a one-word reply still took 1 to 4 minutes. When adaptive effort lowers a turn, the bot now switches to the lower variant of the same model (for example `gemini-4-hydrogen-xhigh` to `-low`), only if that variant is in the catalog and never above the variant the owner picked. Logged as `effort.agy_variant`.
- Telegram turns on Antigravity record `engine.first_output`, so their latency shows up in `runtime.db`.
