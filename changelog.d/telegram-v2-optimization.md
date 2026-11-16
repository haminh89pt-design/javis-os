---
bump: minor
title: Overhaul Telegram bot reliability, speed, control commands, and formatting
---
## vi
### Thêm mới
- Thêm 9 lệnh điều khiển cho chủ bot trên Telegram (`/connections`, `/plugins`, `/reminders`, `/projects`, `/files`, `/inbox`, `/logs`, `/settings`, `/restart`) kèm nút bấm inline, gửi tệp trong brain về khung chat qua `sendDocument`, và xác nhận 2 bước trong 60 giây trước các thao tác nhạy cảm hoặc khởi động lại server.
- Bổ sung bộ đếm thời gian chi tiết trên dòng `[tg timing]` (`engine`, `model`, `warm`, `fast_path`, `effort`, `fmt_fallback`, `edit_ms`, `reply_ms`, `tools_ms`, `slow_tool`), công cụ phân tích log `tools/tg_timing_report.py`, và thống kê mở rộng trên `GET /telegram/status`.
- Bảo vệ nút bấm inline bằng danh sách `owner_user_ids` (kiểm `from.id` cả trong nhóm và chat riêng), ghi nhật ký thao tác đã lọc bí mật (`tg_control_audit.jsonl`), chuyển `JAVIS_ASK` / `JAVIS_CARD` thành nút bấm Telegram thật, gom album `media_group_id`, đọc tin chuyển tiếp / reply tệp không phải ảnh, và nhận diện vị trí, danh bạ, bình chọn, sticker, GIF.
- Hỗ trợ tuỳ chọn phản hồi bằng giọng nói (`telegram.voice_reply`, mặc định tắt) cho chủ bot.

### Cải thiện
- Chuyển định dạng mặc định sang HTML qua `md_to_tg_html` (fallback tự động MarkdownV2 rồi chữ thường), chia tin dài giữ nguyên khối code (`smart_split_message`), và bật sửa tại chỗ (`edit_in_place`) với câu trả lời ngắn gọn ngay trong bong bóng trạng thái.
- Hâm nóng engine chủ động sau khi bật bot, sắp xếp lại prompt tĩnh trước ngữ cảnh động trong `build_channel_block("telegram", ...)`, tinh chỉnh `effort` thích ứng cho câu hỏi cần dữ liệu sống hoặc nối tiếp công cụ, và chuẩn hoá thông báo lỗi dễ hiểu kèm nút Thử lại (`tn:retry`).
- Chặn công cụ `javis_ui` mở tab trình duyệt khi phiên đang chạy từ kênh ngoài web như `tg:` hoặc `zalo:`.

### Sửa lỗi
- Hàng đợi tuần tự theo từng chat, lưu durable `offset`, thử lại khi nghẽn mạng / 429 kèm outbox bù tin chưa gửi, xử lý `edited_message`, watchdog tự làm mới HTTP client khi polling treo, gom tin offline theo `JAVIS_TG_CATCHUP_MIN`, tách luồng lệnh `/` khỏi hàng đợi lượt nặng, và mặc định vết công cụ `telegram.trace = "tools"` mà vẫn giữ nguyên im lặng ở chế độ bot khách.

## en
### Added
- Added 9 owner control commands on Telegram (`/connections`, `/plugins`, `/reminders`, `/projects`, `/files`, `/inbox`, `/logs`, `/settings`, `/restart`) with inline keyboards, vault-scoped file downloads via `sendDocument`, and 60-second two-step inline confirmation before destructive actions or `/restart`.
- Added granular Telegram timing fields to `[tg timing]` (`engine`, `model`, `warm`, `fast_path`, `effort`, `fmt_fallback`, `edit_ms`, `reply_ms`, `tools_ms`, `slow_tool`), the `tools/tg_timing_report.py` log analyzer, and expanded `GET /telegram/status` health metrics.
- Enforced `owner_user_ids` checks on inline callbacks using `from.id`, sanitized control audit logs (`tg_control_audit.jsonl`), native inline button rendering for `JAVIS_ASK` / `JAVIS_CARD` outputs, `media_group_id` album batching, forwarded/non-image reply ingestion, and richer handling for location, contact, poll, sticker, and GIF updates.
- Added opt-in owner voice reply mode (`telegram.voice_reply`, disabled by default).

### Improved
- Switched default Telegram formatting to HTML (`md_to_tg_html`) with automatic MarkdownV2 and plain-text fallback, code-fence-aware `smart_split_message`, and `edit_in_place` delivery of short final replies in the existing status message.
- Added startup warm-engine prewarming, cache-friendlier prompt ordering in `build_channel_block("telegram", ...)`, adaptive reasoning effort tuning for live-data and follow-up tool turns, and clearer error copy with a Retry inline button (`tn:retry`).
- Prevented `javis_ui` from attempting browser actions on non-web sessions (`tg:`, `zalo:`, etc.).

### Fixed
- Added per-chat sequential execution lanes, durable update offset persistence, transient/429 send retries with outbox recovery, `edited_message` handling, polling stall watchdog HTTP client rebuilds, `JAVIS_TG_CATCHUP_MIN` offline backlog handling, non-blocking command dispatch, and `telegram.trace = "tools"` default while preserving silent human-mode behavior for customer bots.
