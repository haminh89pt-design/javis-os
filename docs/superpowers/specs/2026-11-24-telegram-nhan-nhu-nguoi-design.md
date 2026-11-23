# Bot Telegram nhắn tin như người

Ngày: 2026-11-24. Cỡ việc: thay đổi nhỏ-vừa (bản thiết kế ngắn).

## Mục đích và lý do
Chủ repo thấy bot Telegram nhắn "máy": mỗi câu trả lời là một khối tin to, gửi ra ngay không có nhịp gõ, và câu xã giao ("ok", "cảm ơn em") cũng được đáp bằng nguyên một câu. Muốn bot nhắn giống người hơn ở MỌI bot (bot của chủ và bot chuyên trách cho khách).

## Mục tiêu
1. Câu trả lời kiểu trò chuyện được tách thành vài tin ngắn theo ý (tối đa 3 tin).
2. Giữa các tin có chấm "đang nhập…" với độ dài theo độ dài tin kế tiếp.
3. Tin xã giao thuần (cảm ơn, ok, thả tim) có thể được đáp bằng một cảm xúc (reaction) thay vì một tin.
4. Quy tắc giọng văn "nhắn như người" (`HUMAN_TEXTING_STYLE` trong `server/channel_context.py`) áp cho mọi model trên Telegram, không chỉ model nhẹ.

## Không làm (non-goals)
- Câu trả lời nhiều số liệu, báo cáo, danh sách việc, có tiêu đề, bảng hay code: GIỮ NGUYÊN một tin như hiện nay (chủ repo chốt).
- Không đổi dòng vết tool và nút Dừng của bot chủ (chủ chưa yêu cầu ẩn). Bot chuyên trách (`giau_trang_thai`) vẫn ẩn trạng thái như cũ.
- Không đổi tin thoại trả lời (TTS vẫn đọc cả câu trả lời).

## Chống mục tiêu (anti-goals)
- Không để lọt dấu hiệu kỹ thuật nào ra màn hình.
- Không làm chậm đáng kể: tổng thời gian chờ thêm do nhịp gõ có trần.
- Không xé một câu trả lời số liệu thành nhiều mảnh khó đọc lại.
- Không làm rơi chữ nào: nếu tách hỏng thì gửi một tin như cũ.

## Các cách đã cân nhắc
1. Server tự chia theo đoạn: chạy với mọi model nhưng chỗ ngắt có khi gượng.
2. Model tự đánh dấu chỗ tách: tự nhiên nhất nhưng model nhẹ hay quên, dấu có thể lọt ra.
3. **Kết hợp (chủ repo chọn):** prompt dặn model viết mỗi ý thành một đoạn ngắn = một tin; server chia theo đoạn (dòng trống) và CHỈ chia khi câu trả lời là kiểu trò chuyện. Không có dấu hiệu đặc biệt.

## Hành vi đã chốt
- **Điều kiện chia** (gọi là "câu trò chuyện"): có 2 đoạn trở lên, tổng ngắn (gợi ý dưới ~700 ký tự), không có dòng gạch đầu dòng/đánh số, tiêu đề `#`, khối code, bảng `|`, không phải tin lỗi. Không thỏa -> gửi một tin như cũ.
- **Tối đa 3 tin**: dư đoạn thì gộp phần đuôi vào tin cuối.
- **Nhịp gõ**: trước mỗi tin từ tin thứ 2 trở đi gửi `typing` rồi chờ theo độ dài tin đó, có sàn và trần mỗi tin, có trần tổng (em đề xuất khoảng 0,8-2,5 giây mỗi tin, tổng không quá ~5 giây; người làm được chỉnh).
- **Nút bấm** (reply_markup) gắn vào tin CUỐI. **Trích tin** trong nhóm (reply_parameters) chỉ ở tin ĐẦU. Forum topic giữ nguyên cho mọi tin.
- **Bot chủ**: khi chia nhiều tin thì bỏ qua đường "sửa tin trạng thái thành câu trả lời" (edit in place); tin trạng thái thu về dòng vết như hiện nay, các tin ngắn gửi sau.
- **Đáp bằng cảm xúc**: prompt cho phép model trả lời tin xã giao thuần bằng ĐÚNG một emoji. Khi cả câu trả lời chỉ là một emoji thuộc danh sách reaction Telegram cho phép (ví dụ 👍 ❤ 🥰 😁 🙏 👌), bot thả reaction lên tin của người gửi thay vì gửi tin. Reaction thất bại -> gửi emoji đó thành tin thường. Áp cho cả bot chuyên trách.
- **Prompt**: bật `HUMAN_TEXTING_STYLE` cho mọi model trên Telegram, thêm 2 dòng: (a) trò chuyện thì mỗi ý một đoạn ngắn, 1-3 đoạn; (b) tin cảm ơn/ok thuần có thể đáp bằng đúng một emoji. Giữ quy tắc báo cáo số liệu viết gọn một khối.
- **Tắt được**: một công tắc env/setting (ví dụ `JAVIS_TG_HUMAN_SPLIT`, mặc định bật) để quay về một tin như cũ.

## Ràng buộc
- Mã chính: `server/telegram_bot.py` (`_send`, `_send_chunks`, nhánh gửi câu trả lời cuối lượt quanh `_can_edit_in_place`, `_react`, `_reaction_enabled`), `server/channel_context.py` (`HUMAN_TEXTING_STYLE`, cờ `human_style`), chỗ gọi trong `server/main.py`.
- Quy ước dev: theo `docs/quy-uoc-dev.md` (nhánh riêng, `changelog.d/<slug>.md`, không sửa VERSION/CHANGELOG).
- Kiểm thử Mức 3: logic chia tin, điều kiện "câu trò chuyện", đáp bằng reaction, gắn nút/trích tin đúng tin, công tắc tắt. Viết test và chạy xanh.

## Để người làm tự quyết
- Ngưỡng độ dài chính xác và công thức nhịp gõ (trong khung trên).
- Danh sách emoji reaction cụ thể (lấy theo danh sách Telegram cho phép).
- Tên hàm, chỗ đặt hàm tách.
