"""Stage D4 verification: Telegram HTML formatter validity across real conversation replies and mdv2 fallback."""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import httpx  # noqa: E402
import telegram_bot  # noqa: E402
from telegram_bot import TelegramBot  # noqa: E402


# 45 diverse real-world Markdown samples covering headings, bold, italic, snake_case, strikethrough,
# inline code with < > &, fenced code blocks with languages, quotes, nested links, lists, tables,
# crossed emphasis tags, and Vietnamese diacritics.
CURATED_SAMPLES = [
    "Đã xong bước kiểm tra hôm nay.",
    "**Doanh thu hôm nay**: **12,4 triệu** (+8% so với hôm qua).",
    "Kiểm tra biến `order_count` và `pos_order_detail` trước khi chốt.",
    "### Kết quả tổng hợp\n- Tổng đơn: **142**\n- Hoàn thành: **130**\n- Đang xử lý: *12*",
    "Xem hướng dẫn tại [Tài liệu Python (v3.14)](https://docs.python.org/3/library/html.html?a=1&b=2).",
    "> Lưu ý: bot chỉ trả lời khi được gọi tên hoặc reply trực tiếp.\n> Không tự chạy lệnh ghi khi chưa duyệt.",
    "~~Cách cũ không dùng nữa~~ hãy chuyển sang `parse_mode=HTML`.",
    "```python\ndef check(x: int) -> bool:\n    return x < 10 and x > 0\n```",
    "```json\n{\"status\": \"ok\", \"items\": [1, 2, 3]}\n```",
    "| Kênh | Trạng thái | Ghi chú |\n| --- | --- | --- |\n| Telegram | Đang chạy | Ổn định |\n| Zalo | Chờ cấu hình | Chưa bật |",
    "Phép so sánh `a < b && c > d` trong điều kiện `if a & b:`.",
    "Nếu giá trị x < 5 & y > 2 thì gửi cảnh báo ngay.",
    "1. Mở tab Cấu hình\n2. Chọn Engine phù hợp\n3. Bấm Lưu thay đổi",
    "- Mục cấp 1\n  - Mục con `sub_item_one`\n  - Mục con thứ hai với **chữ đậm**",
    "File nằm ở `C:\\Users\\PC\\JavisOS\\server\\telegram_bot.py`.",
    "***Cảnh báo quan trọng***: không tự động chạy lại sau khi đã gọi tool.",
    "Tên biến `user_id`, `chat_id`, `_tg_answer_engine` không được biến thành chữ nghiêng.",
    "Đoạn văn có _nhấn mạnh nghiêng_ xen kẽ snake_case_identifier bình thường.",
    "*Lưu ý nhỏ*: hệ thống cần khởi động lại sau khi đổi cấu hình.",
    "Tỷ lệ thành công là 98.5% trên 200 lượt (cao hơn *kỳ vọng* ban đầu).",
    "Liên hệ [Kho kết nối](https://example.com/path_(v1)/docs) nếu cần xem thêm.",
    "#### Mục tiêu tuần này\n* Giảm độ trễ phản hồi xuống dưới 400ms\n* Tăng tỷ lệ slot ấm lên 95%",
    "+ Bước A: đọc `wiki/index.md`\n+ Bước B: cập nhật `wiki/log.md`",
    "> Dòng trích dẫn 1\nVăn bản thường ở giữa.\n> Dòng trích dẫn 2 có `code < inline >`",
    "Lỗi chồng thẻ **đậm _lồng** nghiêng_ cần tự sửa thay vì vỡ entity.",
    "Khối lệnh shell:\n```bash\nrg -n \"_tg_send\" server/main.py | head -n 5\n```",
    "Bảng số liệu đơn hàng:\n| Ngày | Đơn | Lỗi |\n| :--- | ---: | ---: |\n| 14/11 | 85 | 0 |\n| 15/11 | 92 | 1 |",
    "Giá trị `None`, `True`, `False` giữ nguyên trong mã nội dòng.",
    "Đoạn văn dài có URL thuần https://api.telegram.org/bot/getMe?timeout=25 không cần đổi tag.",
    "So sánh HTML entities: &lt;div&gt; và ký tự & và \"ngoặc kép\".",
    "Danh sách công cụ: `javis_task`, `javis_schedule`, `javis_memory`, `javis_notify`.",
    "Kết quả kiểm tra:\n- CPU: **12%**\n- RAM: **410MB**\n- Uptime: `3h 14m`",
    "Dấu sao đơn lẻ: 2 * 3 * 4 = 24 và 5 * 6 = 30.",
    "Ghi chú có ký hiệu C++ (`vector<int>`) và biểu thức `a <= b`.",
    "## Nhật ký ngày 15/11\n- Đã xử lý xong Giai đoạn C\n- Đang chuyển sang Giai đoạn D",
    "> **Ghi nhớ**: Không tự ý gửi tin cho khách khi chưa được cho phép.",
    "Chuyển đổi __hai gạch dưới__ sang chữ đậm, còn `_mot_gach_` nếu nằm trong chữ `my_func_name` thì giữ nguyên.",
    "Link kèm tiêu đề đậm: xem [**Báo cáo v2**](https://example.org/report) để đối chiếu.",
    "Trích đoạn YAML:\n```yaml\nname: bot-telegram\nenabled: true\ntrace: tools\n```",
    "Không chèn thẻ rỗng khi gặp chuỗi **** hoặc ``.",
    "Mục lục nhanh:\n- **Brain**: `Bot telegram`\n- **Trạng thái**: 🟢 sẵn sàng\n- **Ghi chú**: đã xác minh",
    "Thông báo: hệ thống đã hoàn tất đồng bộ <brain> trong 1.2s & lưu bản sao an toàn.",
    "Tổng kết phiên: 5/5 engine đã qua kiểm thử không mạng (100%).",
    "Gửi kèm ảnh tại đường dẫn `attachments/photo_01.png` để đối chiếu.",
    "Bạn thử gõ `/doctor` hoặc `/status` trên Telegram để kiểm tra nhanh nhé.",
]


def _extract_repo_samples(limit: int = 80) -> list[str]:
    conv_files = sorted((ROOT / "brains").glob("*/memory/conversations/*.md"))
    out = []
    role, buf = None, []
    for fp in conv_files:
        for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^(?:##\s*|[-*]\s*)?(?:\*\*)?(User|Assistant|Javis|Human|Bạn|Chủ)(?:\*\*)?:\s*(.*)$", line, re.I)
            if m:
                if role == "a" and buf:
                    txt = "\n".join(buf).strip().lstrip("* ").strip()
                    if 20 <= len(txt) <= 1800:
                        out.append(txt)
                        if len(out) >= limit:
                            return out
                rraw = m.group(1).lower()
                role = "u" if rraw in ("user", "human", "bạn", "chủ") else "a"
                buf = [m.group(2)] if m.group(2) else []
            else:
                buf.append(line)
        role, buf = None, []
    return out


class TelegramFormattingTests(unittest.IsolatedAsyncioTestCase):
    def test_html_validates_on_all_curated_and_real_samples(self):
        samples = list(CURATED_SAMPLES) + _extract_repo_samples(80)
        self.assertGreaterEqual(len(samples), 45)
        invalid = []
        for idx, sample in enumerate(samples):
            rendered = telegram_bot.md_to_tg_html(sample)
            try:
                ET.fromstring(f"<tg>{rendered}</tg>")
            except ET.ParseError as exc:
                invalid.append((idx, str(exc), rendered[:120]))
        self.assertEqual(invalid, [], f"Invalid HTML samples: {invalid[:3]}")

        # Verify specific Markdown constructs map to Telegram HTML tags accurately.
        html_tbl = telegram_bot.md_to_tg_html(CURATED_SAMPLES[9])
        self.assertIn("• <b>Telegram</b>: Trạng thái: Đang chạy", html_tbl)
        html_bq = telegram_bot.md_to_tg_html(CURATED_SAMPLES[5])
        self.assertIn("<blockquote>", html_bq)
        html_code = telegram_bot.md_to_tg_html(CURATED_SAMPLES[7])
        self.assertIn('<pre><code class="language-python">', html_code)
        self.assertIn("&lt; 10 and x &gt; 0", html_code)
        html_snake = telegram_bot.md_to_tg_html(CURATED_SAMPLES[16])
        self.assertIn("user_id", html_snake)
        self.assertNotIn("<i>id", html_snake)

    async def test_send_defaults_to_html_with_low_fallback_rate_and_mdv2_env_toggle(self):
        samples = list(CURATED_SAMPLES) + _extract_repo_samples(40)
        os.environ.pop("JAVIS_TG_PARSE", None)
        fallback_count = 0

        def handler(request):
            payload = json.loads(request.content.decode("utf-8"))
            if payload.get("parse_mode") == "HTML":
                try:
                    ET.fromstring(f"<tg>{payload['text']}</tg>")
                except ET.ParseError:
                    return httpx.Response(400, json={"ok": False, "description": "can't parse entities"})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

        bot = TelegramBot("tok", ["7"], None)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for sample in samples:
                if await bot._send(client, "7", sample, important=True):
                    fallback_count += 1

        fallback_rate = fallback_count / max(1, len(samples))
        self.assertLess(fallback_rate, 0.02, f"HTML fallback rate too high: {fallback_rate:.3f}")

        # Verify JAVIS_TG_PARSE=mdv2 switches back to MarkdownV2 formatting.
        sent_modes = []

        def md_handler(request):
            payload = json.loads(request.content.decode("utf-8"))
            sent_modes.append(payload.get("parse_mode"))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 2}})

        os.environ["JAVIS_TG_PARSE"] = "mdv2"
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(md_handler)) as client:
                await bot._send(client, "7", "**bold** text", important=False)
        finally:
            os.environ.pop("JAVIS_TG_PARSE", None)

        self.assertEqual(sent_modes, ["MarkdownV2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
