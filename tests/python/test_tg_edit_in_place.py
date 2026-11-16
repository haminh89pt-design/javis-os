"""Stage B1 & B4: edit-in-place fast replies, fallbacks, and tool duration timing."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import contextlib
import io
import json
import os
import re
import unittest
from unittest.mock import patch

import httpx

import telegram_bot
from telegram_bot import TelegramBot


def _make_mock_client(calls, *, fail_edit=False, md_fails=False):
    mid = 100

    def handler(request):
        nonlocal mid
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        calls.append((method, payload))
        if md_fails and method in ("sendMessage", "editMessageText") and payload.get("parse_mode") in ("MarkdownV2", "HTML"):
            return httpx.Response(400, json={"ok": False, "description": "can't parse entities"})
        if method == "editMessageText" and fail_edit and payload.get("text", "") != "":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: message to edit not found"})
        if method == "sendMessage":
            mid += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": mid}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class EditInPlaceAndTimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_fast_plain_reply_edits_status_in_place(self):
        calls = []
        bot = TelegramBot("tok", ["7"], None)

        async def answer_fn(text, meta, progress):
            return {"text": "Quick *plain* answer"}

        bot.answer_fn = answer_fn
        err = io.StringIO()
        os.environ.pop("JAVIS_TG_EDIT_IN_PLACE", None)
        async with _make_mock_client(calls, md_fails=True) as client:
            with contextlib.redirect_stderr(err):
                await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 1})

        sends = [p for m, p in calls if m == "sendMessage"]
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertEqual(len(sends), 1)
        self.assertGreaterEqual(len(edits), 1)
        self.assertIn("Quick *plain* answer", edits[-1]["text"])
        timing = [ln for ln in err.getvalue().splitlines() if ln.startswith("[tg timing]")][-1]
        fields = dict(re.findall(r"(\w+)=(\S+)", timing))
        self.assertEqual(fields["fmt_fallback"], "True")
        self.assertTrue(fields["edit_ms"].isdigit())
        self.assertTrue(fields["reply_ms"].isdigit())

    async def test_env_toggle_disables_edit_in_place(self):
        calls = []
        bot = TelegramBot("tok", ["7"], None)

        async def answer_fn(text, meta, progress):
            return {"text": "Separate bubble answer"}

        bot.answer_fn = answer_fn
        os.environ["JAVIS_TG_EDIT_IN_PLACE"] = "0"
        try:
            async with _make_mock_client(calls) as client:
                await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 2})
        finally:
            os.environ.pop("JAVIS_TG_EDIT_IN_PLACE", None)

        sends = [p for m, p in calls if m == "sendMessage"]
        self.assertEqual(len(sends), 2)
        self.assertIn("Separate bubble answer", sends[-1]["text"])

    async def test_tool_turn_stays_two_messages_and_logs_slow_tool(self):
        calls = []
        bot = TelegramBot("tok", ["7"], None)

        async def answer_fn(text, meta, progress):
            await progress("⚙ Calling: Read")
            await asyncio.sleep(0.03)
            await progress("✓ Done")
            return {"text": "Done reading"}

        bot.answer_fn = answer_fn
        err = io.StringIO()
        async with _make_mock_client(calls) as client:
            with contextlib.redirect_stderr(err):
                await bot._handle_turn(client, "7", "check file", {"chat_id": "7", "message_id": 3})

        sends = [p for m, p in calls if m == "sendMessage"]
        self.assertEqual(len(sends), 2)
        self.assertIn("Done reading", sends[-1]["text"])
        timing = [ln for ln in err.getvalue().splitlines() if ln.startswith("[tg timing]")][-1]
        self.assertIn("tools=1", timing)
        self.assertIn("slow_tool=Read:", timing)
        self.assertRegex(timing, r"tools_ms=\d+")

    async def test_reply_markup_blocks_edit_in_place(self):
        calls = []
        bot = TelegramBot("tok", ["7"], None)

        async def answer_fn(text, meta, progress):
            return {"text": "Choose one", "reply_markup": {"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]}}

        bot.answer_fn = answer_fn
        async with _make_mock_client(calls) as client:
            await bot._handle_turn(client, "7", "menu", {"chat_id": "7", "message_id": 4})

        sends = [p for m, p in calls if m == "sendMessage"]
        self.assertEqual(len(sends), 2)
        self.assertIn("reply_markup", sends[-1])

    async def test_failed_edit_falls_back_to_send_message(self):
        calls = []
        bot = TelegramBot("tok", ["7"], None)

        async def answer_fn(text, meta, progress):
            return {"text": "Fallback final text"}

        bot.answer_fn = answer_fn
        with patch.object(telegram_bot.asyncio, "sleep", return_value=None):
            async with _make_mock_client(calls, fail_edit=True) as client:
                await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 5})

        sends = [p for m, p in calls if m == "sendMessage"]
        self.assertEqual(len(sends), 2)
        self.assertIn("Fallback", sends[-1]["text"])


if __name__ == "__main__":
    unittest.main()
