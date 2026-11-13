---
bump: patch
title: Owner Telegram stays warm after shell commands, low effort for plain photos, more small talk on the fast path
---
## vi
### Cải thiện
- Codex giữ ấm sau một lượt có chạy lệnh shell, miễn là lệnh đó đã thoát hẳn. Trước đây mọi lượt có lệnh đều làm lượt sau khởi động lạnh (6 đến 33 giây mới ra chữ đầu). Lệnh còn chạy nền thì vẫn trả tiến trình như cũ.
- Ảnh gửi qua Telegram không kèm chú thích, hoặc chú thích ngắn không có từ hành động, chạy ở mức suy nghĩ `low`.
- Đường tắt small talk nhận thêm "Chào e yêu", "E khỏe k", "E ăn chưa" và các câu hỏi thăm tương tự.

## en
### Improved
- Codex stays warm after a turn that ran shell commands, as long as they all exited. Before, every such turn made the next one cold (6 to 33 s to the first word). A command still running still hands the process back.
- A Telegram photo with no caption, or a short caption with no action word, runs at `low` reasoning.
- The small-talk fast path also takes Vietnamese texting-style greetings and how-are-you messages (short "e" for "em", "k" for "khong").
