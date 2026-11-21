"""Verification for Telegram UI/UX improvements: formatted callbacks, zero dead-ends, smart layout, stop/model actions."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import httpx

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-uiux-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
BRAIN_DIR = TEMP_ROOT / "brains" / "BrainUI"
STATE_DIR = TEMP_ROOT / "state"
HOME_DIR = TEMP_ROOT / "home"
for d in (BRAIN_DIR, STATE_DIR, HOME_DIR):
    d.mkdir(parents=True, exist_ok=True)

os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)
os.environ["HOME"] = str(HOME_DIR)
os.environ["USERPROFILE"] = str(HOME_DIR)
(STATE_DIR / "mcp_servers.json").write_text(json.dumps({"version": 2, "connections": []}), encoding="utf-8")

sys.path.insert(0, str(ROOT / "server"))

import channel_context  # noqa: E402
import main  # noqa: E402
import model_routing  # noqa: E402
import telegram_bot  # noqa: E402
import telegram_control  # noqa: E402
import telegram_menu  # noqa: E402
from telegram_bot import TelegramBot  # noqa: E402


def _all_buttons(markup: dict | None) -> list[dict]:
    return [b for row in (markup or {}).get("inline_keyboard", []) for b in row]


def _make_client(calls: list, *, fail_html: bool = False):
    mid = 500

    def handler(request):
        nonlocal mid
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        calls.append((method, payload))
        if fail_html and method in ("sendMessage", "editMessageText") and payload.get("parse_mode") == "HTML":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse entities"})
        if method == "sendMessage":
            mid += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": mid}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class TelegramUiUxTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main._TG_SESS["100"] = {"brain": str(BRAIN_DIR), "last": None}
        main._TG_ASK_MAP.clear()
        telegram_control.set_pin("100", str(BRAIN_DIR))

    def test_markdown_checkboxes_hr_and_bold_links(self):
        sample = (
            "### Kế hoạch hôm nay\n"
            "- [ ] Kiểm tra đơn hàng\n"
            "- [x] Chốt báo cáo\n"
            "---\n"
            "Xem [**Báo cáo v2**](https://example.com/report)"
        )
        rendered = telegram_bot.md_to_tg_html(sample)
        ET.fromstring(f"<tg>{rendered}</tg>")
        self.assertIn("☐ Kiểm tra đơn hàng", rendered)
        self.assertIn("☑ Chốt báo cáo", rendered)
        self.assertIn("──────────", rendered)
        self.assertIn('<a href="https://example.com/report"><b>Báo cáo v2</b></a>', rendered)

    async def test_callback_edits_with_html_and_fallback(self):
        async def _cb(data, chat=None):
            return {
                "text": "**🎛 Bảng điều khiển**\n> Model: `gemini-4-neon-xhigh`",
                "reply_markup": {"inline_keyboard": [[{"text": "🏠 Menu", "callback_data": "mn:home"}]]},
                "alert": "",
            }

        bot = TelegramBot("123:TOK", "100", lambda *a: None, callback_fn=_cb, owner_user_ids="100")
        calls = []
        async with _make_client(calls) as client:
            await bot._handle_callback(client, {
                "id": "cq1",
                "from": {"id": 100},
                "message": {"message_id": 42, "chat": {"id": 100, "type": "private"}},
                "data": "mn:home",
            })
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0].get("parse_mode"), "HTML")
        self.assertIn("<b>🎛 Bảng điều khiển</b>", edits[0]["text"])
        self.assertIn("<blockquote>", edits[0]["text"])

        # Fallback to plain text when Telegram rejects HTML parse.
        calls_fb = []
        async with _make_client(calls_fb, fail_html=True) as client:
            await bot._handle_callback(client, {
                "id": "cq2",
                "from": {"id": 100},
                "message": {"message_id": 42, "chat": {"id": 100, "type": "private"}},
                "data": "mn:home",
            })
        edits_fb = [p for m, p in calls_fb if m == "editMessageText"]
        self.assertEqual(len(edits_fb), 2)
        self.assertEqual(edits_fb[0].get("parse_mode"), "HTML")
        self.assertNotIn("parse_mode", edits_fb[1])

    async def test_progress_stop_button_and_quota_switch_model_button(self):
        async def _slow_tools(text, meta, progress):
            await progress("⚙ Đang gọi: Read")
            await progress("⚙ Đang gọi: Grep")
            return {"text": "Xong 2 bước."}

        bot = TelegramBot("123:TOK", "100", _slow_tools, owner_user_ids="100")
        calls = []
        async with _make_client(calls) as client:
            await bot._handle_turn(client, "100", "kiểm tra", {"chat_id": "100", "message_id": 1})
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertGreaterEqual(len(edits), 2)
        # Mid-turn progress carries the 1-tap Stop button; final trace clears it.
        mid_cbs = [b["callback_data"] for b in _all_buttons(edits[0].get("reply_markup"))]
        self.assertIn(telegram_bot.STOP_CB, mid_cbs)
        self.assertEqual(edits[-1].get("reply_markup"), {"inline_keyboard": []})

        # Clicking Stop callback dispatches /stop.
        stopped = []

        async def _cmd(cmd, arg, chat, meta):
            stopped.append((cmd, chat))
            return {"reply": "⏹ Đã dừng."}

        bot.command_fn = _cmd
        calls_stop = []
        async with _make_client(calls_stop) as client:
            await bot._handle_callback(client, {
                "id": "cq-stop",
                "from": {"id": 100},
                "message": {"message_id": 501, "chat": {"id": 100, "type": "private"}},
                "data": telegram_bot.STOP_CB,
            })
        self.assertEqual(stopped, [("stop", "100")])

        # Quota error includes both Retry and Switch model buttons.
        async def _quota_err(text, meta, progress):
            return {"text": "⚠ Lỗi 429 rate limit exceeded"}

        bot_err = TelegramBot("123:TOK", "100", _quota_err)
        calls_err = []
        async with _make_client(calls_err) as client:
            await bot_err._handle_turn(client, "100", "hỏi", {"chat_id": "100", "message_id": 2})
        sends = [p for m, p in calls_err if m == "sendMessage"]
        err_cbs = [b["callback_data"] for b in _all_buttons(sends[-1].get("reply_markup"))]
        self.assertEqual(err_cbs, [telegram_bot.RETRY_CB, "mn:go:main:model"])

    async def test_ask_preserves_original_message_and_desc_and_smart_wrap(self):
        raw = (
            "Phân tích xong doanh thu.\n"
            '<!-- JAVIS_ASK: {"header":"Kỳ báo cáo","question":"Anh muốn xem kỳ nào?",'
            '"options":[{"label":"Tuần này","desc":"7 ngày gần nhất"},'
            '{"label":"So sánh chi tiết với tháng trước","desc":"Kèm tỷ lệ tăng trưởng"}]} -->'
        )
        clean, btns = channel_context.extract_telegram_controls(raw)
        self.assertIn("**Kỳ báo cáo**", clean)
        self.assertIn("7 ngày gần nhất", clean)
        self.assertIn("Kèm tỷ lệ tăng trưởng", clean)
        kb = main._tg_build_ask_markup(btns, "100")
        # Short label stays in row 0, long label (>18 chars) gets its own dedicated row.
        self.assertEqual(len(kb["inline_keyboard"]), 2)
        self.assertEqual(len(kb["inline_keyboard"][0]), 1)
        self.assertEqual(len(kb["inline_keyboard"][1]), 1)

        # CARD buttons honor the documented "reply" field.
        raw_card = '<!-- JAVIS_CARD: {"type":"buttons","buttons":[{"label":"Có","reply":"Thực hiện ngay"}]} -->'
        _, c_btns = channel_context.extract_telegram_controls(raw_card)
        self.assertEqual(c_btns[0]["value"], "Thực hiện ngay")

        # Clicking ask button keeps original message text and appends choice line.
        cb_tok = kb["inline_keyboard"][0][0]["callback_data"]

        async def _ok_answer(*_a, **_k):
            return {"text": "ok"}

        bot = TelegramBot("123:TOK", "100", _ok_answer, callback_fn=main._tg_callback, owner_user_ids="100")
        calls = []
        async with _make_client(calls) as client:
            await bot._handle_callback(client, {
                "id": "cq-ask",
                "from": {"id": 100},
                "message": {"message_id": 88, "chat": {"id": 100, "type": "private"}, "text": "Phân tích xong doanh thu."},
                "data": cb_tok,
            })
            await asyncio.sleep(0.03)
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertIn("Phân tích xong doanh thu.", edits[0]["text"])
        self.assertIn("Đã chọn: Tuần này", edits[0]["text"])

    async def test_model_menu_tracks_chat_pin_and_unpin_and_level_rows(self):
        fake_lists = {
            "anthropic-cli": ["opus", "sonnet"],
            "antigravity-cli": ["gemini-4-neon-xhigh"],
        }
        settings = {
            "model": {
                "main": {"provider": "antigravity-cli", "model": "gemini-4-neon-xhigh"},
                "telegram_chats": {"100": {"provider": "anthropic-cli", "model": "sonnet", "reasoning": "medium"}},
            }
        }

        async def _fake_models(pid):
            ids = fake_lists.get(pid, [])
            main._TG_MODEL_LISTS[pid] = ids
            return ids

        with mock.patch.object(main.cfgmod, "read_settings", lambda: settings), \
             mock.patch.object(main.cfgmod, "write_settings", lambda s: None), \
             mock.patch.object(main, "_tg_prov_ready", lambda pid, m: pid in fake_lists), \
             mock.patch.object(main, "_tg_models_for", _fake_models):
            kb = await main._model_provider_kb("100")
            btns = _all_buttons(kb)
            # Must tick Claude Code (the chat's pinned provider), NOT Antigravity (main web model).
            claude_btn = next(b for b in btns if b["callback_data"] == "mp:anthropic-cli")
            agy_btn = next(b for b in btns if b["callback_data"] == "mp:antigravity-cli")
            sonnet_btn = next(b for b in btns if b["callback_data"] == "mk:sonnet")
            self.assertTrue(claude_btn["text"].startswith("✓ "))
            self.assertFalse(agy_btn["text"].startswith("✓ "))
            self.assertTrue(sonnet_btn["text"].startswith("✓ "))
            self.assertTrue(any(b["callback_data"] == "mr:unpin" for b in btns))

            # Unpin button clears pin and stays on updated model view.
            unpinned = await main._tg_callback("mr:unpin", chat="100")
            self.assertEqual(model_routing.telegram_pin(settings["model"], "100"), {})
            self.assertFalse(any(b["callback_data"] == "mr:unpin" for b in _all_buttons(unpinned["reply_markup"])))

        # Reasoning keyboard must not cram 5 buttons into 1 row.
        lvl_kb = main._model_level_kb("anthropic-cli", "sonnet", "medium")
        self.assertTrue(all(len(row) <= 3 for row in lvl_kb["inline_keyboard"]))

    async def test_menu_badges_friendly_provider_and_zero_dead_end_nav(self):
        settings = {"model": {"main": {"provider": "antigravity-cli", "model": "gemini-4-neon-xhigh"}}}
        fake_view = {"columns": {"blocked": [{"id": "t1", "title": "Duyệt đơn"}], "running": [], "ready": []}}
        with mock.patch.object(main.cfgmod, "read_settings", lambda: settings), \
             mock.patch.object(main.tasks_feature, "board_view", return_value=fake_view):
            m_res = await telegram_menu.home("100", str(BRAIN_DIR))
            self.assertIn("Antigravity", m_res["text"])
            self.assertNotIn("antigravity-cli", m_res["text"])
            rows = m_res["reply_markup"]["inline_keyboard"]
            self.assertEqual([b["callback_data"] for b in rows[0]], ["mn:go:main:brain", "mn:go:main:model"])
            tasks_btn = next(b for b in _all_buttons(m_res["reply_markup"]) if b["callback_data"] == "mn:go:main:tasks")
            self.assertIn("⚠1", tasks_btn["text"])

        # Toggling a setting keeps navigation back to System and Home Menu.
        sg_res = await main._tg_callback("sg:trace", chat="100")
        last_cbs = [b["callback_data"] for b in sg_res["reply_markup"]["inline_keyboard"][-1]]
        self.assertEqual(last_cbs, ["mn:cat:sys", "mn:home"])

        # Human-readable file size and icons in /files.
        big_pdf = BRAIN_DIR / "report.pdf"
        big_pdf.write_bytes(b"x" * 2048)
        f_txt, f_kb = main._tg_files_view_and_kb_sync(str(BRAIN_DIR))
        self.assertIn("2.0 KB", f_txt)
        self.assertIn("📑", f_txt)
        self.assertTrue(any("2.0 KB" in b["text"] for b in _all_buttons(f_kb)))

    def test_preview_cleans_markdown_and_send_text_uses_html(self):
        prev = main._tg_nhap_preview("### Tiêu đề\nĐây là **phần quan trọng** đang gõ")
        self.assertNotIn("###", prev)
        self.assertNotIn("**", prev)
        self.assertTrue(prev.startswith("✍ "))

        async def _check_send_text():
            bot = TelegramBot("123:TOK", "100", lambda *a: None)
            calls = []
            client = _make_client(calls)
            with mock.patch.object(telegram_bot.httpx, "AsyncClient", return_value=client):
                ok, err = await bot.send_text("100", "**Hoàn tất** kiểm tra `ok`.")
            self.assertTrue(ok, err)
            sends = [p for m, p in calls if m == "sendMessage"]
            self.assertEqual(sends[0].get("parse_mode"), "HTML")
            self.assertIn("<b>Hoàn tất</b>", sends[0]["text"])

        asyncio.run(_check_send_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
