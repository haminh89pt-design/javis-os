bump: patch
title: Owner Telegram turns keep Codex warm and retry dropped polling fast
---
## vi
### Sửa lỗi
- Lượt Telegram của chủ giữ app-server Codex ấm giữa các lượt như chat dashboard, tránh khởi động nguội 20 đến 130 giây. Bot khách vẫn chạy một tiến trình mỗi lượt.
- Vòng nhận tin Telegram thử lại sau 1 giây khi long-poll bị rớt (ReadTimeout, ReadError, ConnectTimeout) thay vì chờ 5 giây.

## en
### Fixed
- The owner's Telegram turns keep the Codex app-server warm between turns like a dashboard chat, avoiding 20 to 130 s cold starts. Customer bots still run one process per turn.
- Telegram polling retries after 1 s when a long-poll drops (ReadTimeout, ReadError, ConnectTimeout) instead of waiting 5 s.
