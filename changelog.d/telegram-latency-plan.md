bump: patch
title: Faster owner Telegram turns - lower effort for short questions, calls off the critical path, longer warm Codex
---
## vi
### Cải thiện
- Lượt Telegram của chủ: câu ngắn không có từ khoá hành động chạy ở mức suy nghĩ `low` (tắt bằng `JAVIS_TG_ADAPTIVE_EFFORT=0`); có thể đặt riêng bằng `model.telegram.reasoning`. Đường tắt small talk chạy `low` và ghi sự kiện `fast_path.decision` để biết vì sao chạy hay không.
- Tin trạng thái và chấm "đang nhập" gửi song song với engine (tối đa 5 giây mỗi lời gọi), câu trả lời và dòng vết gửi cùng lúc.
- Codex của chủ trên Telegram giữ ấm 30 phút (`JAVIS_WARM_IDLE_OWNER_S`) và được mở lại ngay khi tin của chủ tới.

### Sửa lỗi
- Đổi mức suy nghĩ giữa các lượt không còn để lại hai mục `model_reasoning_effort` trên cùng tiến trình Codex.
- Log `[tg session] forget ... by=...` cho biết ai ngắt liên kết phiên Telegram.

## en
### Improved
- Owner Telegram turns: short questions with no action keyword run at `low` reasoning (off with `JAVIS_TG_ADAPTIVE_EFFORT=0`); a separate effort can be set with `model.telegram.reasoning`. The small-talk fast path runs at `low` and records a `fast_path.decision` event.
- The status message and typing dot go out beside the engine (5 s cap per call); the reply and the trace edit are sent together.
- The owner's Telegram Codex stays warm for 30 minutes (`JAVIS_WARM_IDLE_OWNER_S`) and is reopened as soon as the owner's message arrives.

### Fixed
- Changing the reasoning effort between turns no longer leaves two `model_reasoning_effort` entries on the same Codex process.
- A `[tg session] forget ... by=...` log line shows who cut a Telegram session link.
