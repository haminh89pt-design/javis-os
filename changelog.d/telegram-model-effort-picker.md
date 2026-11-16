---
bump: minor
title: Pick the reasoning level and shortcut models in the Telegram /model menu
---
## vi
### Thêm mới
- Trong `/model` trên Telegram, chọn model xong là chọn tiếp mức suy luận (low, medium, high, xhigh). Mức lưu riêng cho từng cuộc trò chuyện và là mức nền: bot vẫn tự hạ hoặc nâng theo câu hỏi. `/model theo` xóa luôn mức này.
- Màn đầu `/model` có nút tắt Opus 5.5, Sonnet 5.5, Astra 6, Terra 6.1 và Hydrogen (low, medium, high). Model của mỗi nút lấy từ danh sách của chính nhà cung cấp, nhà nào chưa kết nối thì nút ẩn.

## en
### Added
- In Telegram `/model`, picking a model now leads to a reasoning level step (low, medium, high, xhigh). The level is stored per chat and is a base level: the bot still lowers or raises it per message. `/model theo` clears it too.
- The first `/model` screen has shortcut buttons for Opus 5.5, Sonnet 5.5, Astra 6, Terra 6.1 and Hydrogen (low, medium, high). Each button's model comes from the provider's own list, and a provider that is not connected hides its buttons.
