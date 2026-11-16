# Tối ưu bot Telegram theo từng nhánh engine (không đụng UI/UX)

Chủ repo 16/11/2026: tối ưu bot Telegram, cả 4 nhánh (Claude Code, Antigravity, Gemini API, Codex), làm từng nhánh, Claude trước. Mục tiêu: giảm độ trễ, giữ chất lượng model.

## Số đo nền (runtime.db, 3 ngày tới 16/11/2026, 1.063 lượt Telegram)
- Codex terra: trung vị 5 s, p95 23 s, warm 84%.
- Claude Code (opus/sonnet): tổng 22 đến 90 s; `[tg timing]` cho warm=False, first_event ~10 s; log có `config changed (effort)`.
- Antigravity hydrogen-xhigh: trung vị 142 s, 33k đến 100k token ra mỗi lượt; hydrogen-medium ~7 s.
- Gemini API (`gemini-4-hydrogen`): 7 lượt, trung vị 37 s, 3 lỗi `api_error_event`.
- Lưu ý: `tokens_in` của Claude cộng cả cache_read của mọi lần gọi trong lượt (claude_sdk_engine.py:412), nên 200k đến 400k phần lớn là đọc lại cache qua vòng tool, không phải prompt mới.

## Nhánh 1: Claude Code (đợt 1 đã làm)
- [x] Tự hạ mức không giết slot warm (`_tg_claude_keep_warm_effort`, sự kiện `effort.warm_kept`).
- [x] Ghi `engine.first_output` cho Claude.
- [ ] Sau `/restart`: đo lại. Mong đợi lượt thứ hai trở đi warm=True, first_event dưới ~3 s.
- [ ] Lượt đầu sau restart luôn lạnh vì `session_id` chưa có: xem có nạp lại `cli_session_id` từ store để prewarm được không.
- [ ] Vòng tool dài (một lệnh Bash 19 s): xem lượt nào gọi tool không cần thiết trên Telegram.

## Nhánh 2: Antigravity
- [x] Ghi `engine.first_output` cho antigravity-cli. Warm không làm được: `agy -p` mở tiến trình mới mỗi lượt.
- [x] Nguyên nhân xhigh chậm: mức nằm trong tên model nên tự hạ mức không tới model. Đã đổi đuôi biến thể xuống khi tự hạ (`_tg_agy_model_theo_muc`, sự kiện `effort.agy_variant`).
- [ ] Sau `/restart`: đo lại câu ngắn trên hydrogen-xhigh, mong đợi gần mức hydrogen-low/medium (~7 s).

## Nhánh 3: Gemini API (chủ repo bỏ, 16/11/2026)
- [-] Tra 3 lỗi `api_error_event`, đo first_output.

## Nhánh 4: Codex
- [x] Lượt lạnh 17% (first_output trung vị 6 s, warm 3 s): cùng nguyên nhân với Claude, `model_reasoning_effort` nằm trong fingerprint slot. Đã sửa `_tg_codex_keep_warm_effort` (sự kiện `effort.warm_kept`, engine=codex).
- [x] Đuôi dài (>60 s) là lượt nhiều vòng tool, 200k đến 5M token vào: việc thật, không phải độ trễ engine.
- [x] `TypeError` gpt-6-luna: 6 lượt dồn trong 19:14 đến 19:22 ngày 15/11, 14 lượt luna sau đó không lỗi; không còn traceback trong log nên không truy tiếp.
- [ ] Sau `/restart`: đo lại tỉ lệ warm.

## Dùng chung (làm khi gặp ở nhánh đầu tiên cần)
- Phần prompt cố định ~17k ký tự mỗi lượt (channel contract ~9,7k, skill router ~7,2k).
- Nhánh trả lời nhanh: 674 lượt rơi `intent_uncertain`, chỉ 19 lượt đi đường tắt.
