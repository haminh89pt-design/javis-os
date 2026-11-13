---
bump: patch
title: Telegram Codex turns retry once when Codex goes silent, and log their timing
---
## vi
### Sửa lỗi
- Lượt Telegram chạy Codex mà Codex mở lượt rồi im quá 45 giây (không chữ, không công cụ) thì Javis huỷ tiến trình và chạy lại đúng một lần, cùng model. Vẫn im thì báo lỗi rõ thay vì để bot im nhiều phút. Đổi trần bằng `JAVIS_TG_CODEX_FIRST_OUTPUT_S` (0 = tắt).
- Mỗi lượt Telegram chạy Codex ghi một dòng `[tg timing]` (ấm hay nguội, thời gian tới chữ đầu tiên, tổng thời gian, số công cụ) để truy vết khi bot chậm.

## en
### Fixed
- A Telegram turn on Codex that opens and then stays silent for 45 s (no text, no tool) is killed and run once more on the same model. If it stays silent, a clear error replaces minutes of silence. Set the limit with `JAVIS_TG_CODEX_FIRST_OUTPUT_S` (0 turns it off).
- Each Telegram Codex turn logs a `[tg timing]` line (warm or cold, time to first output, total time, tool count) for tracing slow replies.
