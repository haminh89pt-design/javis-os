"""Stage A2: durable polling offset and catchup window on startup."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import telegram_bot
from telegram_bot import TelegramBot


class NoLostMessagesTests(unittest.IsolatedAsyncioTestCase):
    async def run_startup(self, state_dir, updates, *, giau_trang_thai=False, seed_offset=None):
        answered = []
        offset_at_answer = []
        sent_messages = []

        async def answer_fn(text, meta, progress):
            answered.append((meta.get("chat_id"), text))
            offset_at_answer.append(bot._load_offset())
            return {"text": f"reply:{text}"}

        bot = TelegramBot(
            "secret-bot-token", ["7"], answer_fn, giau_trang_thai=giau_trang_thai
        )
        bot.state_dir = state_dir
        if seed_offset is not None:
            bot._save_offset(seed_offset)

        requested_offsets = []

        def respond(request):
            method = request.url.path.rsplit("/", 1)[-1]
            if method == "getMe":
                return httpx.Response(200, json={"ok": True, "result": {"id": 42, "username": "javis"}})
            if method == "getUpdates":
                off = request.url.params.get("offset")
                requested_offsets.append(off)
                if request.url.params.get("timeout") == "0":
                    return httpx.Response(200, json={"ok": True, "result": updates})
                bot._stop = True
                return httpx.Response(200, json={"ok": True, "result": []})
            if method == "sendMessage":
                payload = json.loads(request.content.decode("utf-8"))
                sent_messages.append(payload)
                return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sent_messages) + 10}})
            return httpx.Response(200, json={"ok": True, "result": {}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch.object(telegram_bot.httpx, "AsyncClient", return_value=client):
            await bot._loop()
        # Drain any background turn tasks started during startup catchup.
        for t in list(bot._current.values()):
            await t
        return bot, answered, offset_at_answer, sent_messages, requested_offsets

    async def test_catchup_persists_offset_first_and_summarizes_stale(self):
        now = time.time()
        updates = [
            {
                "update_id": 100,
                "message": {"message_id": 1, "date": int(now - 60), "chat": {"id": 7, "type": "private"},
                            "text": "fresh question"},
            },
            {
                "update_id": 101,
                "message": {"message_id": 2, "date": int(now - 3600), "chat": {"id": 7, "type": "private"},
                            "text": "old first"},
            },
            {
                "update_id": 102,
                "message": {"message_id": 3, "date": int(now - 3500), "chat": {"id": 7, "type": "private"},
                            "text": "old second"},
            },
            {
                "update_id": 103,
                "message": {"message_id": 4, "date": int(now - 3500), "chat": {"id": 999, "type": "private"},
                            "text": "unauthorized old"},
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["JAVIS_TG_CATCHUP_MIN"] = "15"
            try:
                bot, answered, off_at_ans, sent, reqs = await self.run_startup(tmp, updates, seed_offset=100)
                self.assertEqual(reqs[0], "100")
                self.assertEqual(off_at_ans, [104])
                self.assertEqual(answered, [("7", "fresh question")])

                # Offset file must be stored safely without exposing the bot token.
                off_file = bot._offset_path()
                self.assertIsNotNone(off_file)
                self.assertTrue(off_file.is_file())
                self.assertNotIn("secret-bot-token", off_file.read_text(encoding="utf-8"))
                self.assertNotIn("secret-bot-token", off_file.name)

                # Stale messages for allowed chat produce ONE summary; unauthorized chat receives nothing.
                to_7 = [m["text"] for m in sent if str(m["chat_id"]) == "7"]
                to_999 = [m for m in sent if str(m["chat_id"]) == "999"]
                self.assertEqual(to_999, [])
                summary_msgs = [t for t in to_7 if "offline" in t and "old first" in t and "old second" in t]
                self.assertEqual(len(summary_msgs), 1)
                self.assertNotIn("—", summary_msgs[0])

                # Second restart reads offset 104 and skips already-processed updates.
                bot2, answered2, _, sent2, reqs2 = await self.run_startup(tmp, [], seed_offset=None)
                self.assertEqual(reqs2[0], "104")
                self.assertEqual(answered2, [])
                self.assertEqual(sent2, [])
            finally:
                os.environ.pop("JAVIS_TG_CATCHUP_MIN", None)

    async def test_catchup_zero_skips_offline_backlog(self):
        now = time.time()
        updates = [{
            "update_id": 200,
            "message": {"message_id": 1, "date": int(now - 30), "chat": {"id": 7, "type": "private"},
                        "text": "missed message"},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["JAVIS_TG_CATCHUP_MIN"] = "0"
            try:
                bot, answered, _, sent, reqs = await self.run_startup(tmp, updates, seed_offset=200)
                self.assertEqual(reqs[0], "-1")
                self.assertEqual(answered, [])
                self.assertEqual(sent, [])
                self.assertEqual(bot._load_offset(), 201)
            finally:
                os.environ.pop("JAVIS_TG_CATCHUP_MIN", None)

    async def test_customer_bot_does_not_send_catchup_summary(self):
        now = time.time()
        updates = [{
            "update_id": 300,
            "message": {"message_id": 1, "date": int(now - 3600), "chat": {"id": 7, "type": "private"},
                        "text": "old customer ping"},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["JAVIS_TG_CATCHUP_MIN"] = "15"
            try:
                _, answered, _, sent, _ = await self.run_startup(tmp, updates, giau_trang_thai=True, seed_offset=300)
                self.assertEqual(answered, [])
                self.assertEqual(sent, [])
            finally:
                os.environ.pop("JAVIS_TG_CATCHUP_MIN", None)


if __name__ == "__main__":
    unittest.main()
