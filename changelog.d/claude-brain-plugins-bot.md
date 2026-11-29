---
bump: patch
title: A bot on Claude Code keeps its brain's own plugin tools, on the right brain
---
## vi
### Sửa lỗi
- **Bot chạy trên Claude Code không còn mất công cụ plugin riêng của brain.** Trước đây bot ở mức Toàn quyền chạy qua Claude Code thì không thấy plugin của brain (như công cụ ghi sổ học phí), nên không ghi được bill mà chỉ báo chủ.
- **Mỗi lượt Claude Code gắn đúng brain cho hub.** Hub không còn đoán theo hội thoại vừa mở, nên một tab ở brain khác không kéo bot sang nhầm brain.

## en
### Fixed
- **A bot running on Claude Code no longer loses its brain's own plugin tools.** A bot at Full access on Claude Code could not see the brain's plugins (such as the fee ledger tool), so it could not record a bill and only alerted the owner.
- **Each Claude Code turn tells the hub which brain it belongs to.** The hub no longer guesses from the chat opened last, so a tab in another brain cannot pull the bot onto the wrong brain.
