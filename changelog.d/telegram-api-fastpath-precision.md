---
bump: patch
title: Speed up Telegram API models, unlock Max Saving fast path, and tighten tool forcing
---
## vi
### Cải thiện
- Tăng tốc phản hồi trên Telegram cho các model DeepSeek chạy qua cổng OpenAI Compatible: câu chào hỏi và trò chuyện ngắn giờ tắt chế độ suy nghĩ sâu không cần thiết để đáp nhanh ngay lập tức, vẫn giữ suy luận đầy đủ cho việc lập kế hoạch và gọi công cụ.
- Mở đường tắt tiết kiệm token thực sự cho các bộ não dùng API key ở mức Siêu tiết kiệm trên cả Telegram và trình duyệt, kèm hiển thị bản nháp đang gõ trực tiếp cho các câu trả lời dài.

### Sửa lỗi
- Khắc phục lỗi ép gọi nhầm công cụ khi người dùng chỉ nhắn tin thường, bàn phương án hoặc viết bài có chứa các từ trùng âm như nội dung, post hay task.

## en
### Improved
- Sped up Telegram replies on DeepSeek models running over OpenAI Compatible gateways: greetings and short casual messages now skip unnecessary deep thinking to answer right away while keeping full reasoning for planning and tool turns.
- Unlocked the Max Saving fast path for API-key brains on both Telegram and the web chat using the soft context ceiling, with live streaming previews on longer fast-path replies.

### Fixed
- Stopped falsely forcing tool calls during casual chat, brainstorming, or content writing when messages contained overlapping words such as post, task, or common Vietnamese homographs.
