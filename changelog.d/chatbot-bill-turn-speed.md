---
bump: patch
title: Chatbot bill turns run faster and stop typing once answered
---
## vi
### Sửa lỗi
- Bot chạy ChatGPT (Codex) nhận ảnh khách gửi ngay trong lượt đầu, không còn mất một vòng model chỉ để mở ảnh.
- Công cụ của bot đã gửi xác nhận vào nhóm thì dòng "đang soạn tin" tắt ngay, không chờ model nói xong.
- Tin chữ đã được ghép vào bill ở lượt trước thì lượt riêng của tin đó được bỏ qua, không gọi model, tin vẫn vào Hộp thư.
- Bot dùng đúng model và mức suy nghĩ ghi trong Agent của nó. Trước đây khi danh mục model trống, model ghim bị bỏ và Codex chạy model mặc định; mức suy nghĩ thì theo thẻ ChatGPT của chủ.

## en
### Fixed
- Bots on ChatGPT (Codex) get the customer's photo inside their first turn instead of spending a model round opening it.
- Once a bot's own tool has posted the confirmation to the group, the typing indicator stops right away instead of when the model finishes.
- A text already paired into a bill by an earlier turn no longer gets its own model turn; it still lands in the inbox.
- Bots run the model and effort their Agent sets. With an empty model catalog the pinned model used to be dropped for the Codex default, and the effort came from the owner's ChatGPT card.
