"""Stage A4: edited_message routing rules."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import json
import unittest

import httpx

import steer_inbox
from telegram_bot import TelegramBot


class EditedMessageTests(unittest.IsolatedAsyncioTestCase):
    def _client(self, sent):
        def handler(request):
            method = request.url.path.rsplit("/", 1)[-1]
            payload = json.loads(request.content.decode("utf-8")) if request.content else {}
            sent.append((method, payload))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sent) + 1}})

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def test_edit_running_owner_turn_steers(self):
        started = asyncio.Event()
        release = asyncio.Event()
        seen_steer = []
        turns = []

        async def answer_fn(text, meta, progress):
            turns.append(text)
            started.set()
            await asyncio.wait_for(release.wait(), timeout=5.0)
            seen_steer.extend(
                [i["text"] for i in steer_inbox.INBOX.take(steer_inbox.current_sid())]
            )
            return {"text": "ok"}

        bot = TelegramBot("tok", ["7"], answer_fn, giau_trang_thai=False)
        sent = []
        async with self._client(sent) as client:
            await bot._handle_update(client, {
                "update_id": 1,
                "message": {"message_id": 50, "date": 1000, "chat": {"id": 7, "type": "private"}, "text": "orig"},
            })
            await asyncio.wait_for(started.wait(), timeout=1.0)
            await bot._handle_update(client, {
                "update_id": 2,
                "edited_message": {
                    "message_id": 50, "date": 1000, "edit_date": 1010,
                    "chat": {"id": 7, "type": "private"}, "text": "corrected question",
                },
            })
            release.set()
            if "7" in bot._current:
                await bot._current["7"]

        self.assertEqual(turns, ["orig"])
        self.assertTrue(any("[Người dùng sửa lại câu hỏi]: corrected question" in s for s in seen_steer))

    async def test_edit_after_answered_is_ignored(self):
        turns = []

        async def answer_fn(text, meta, progress):
            turns.append(text)
            return {"text": "ok"}

        bot = TelegramBot("tok", ["7"], answer_fn)
        sent = []
        async with self._client(sent) as client:
            await bot._handle_update(client, {
                "update_id": 1,
                "message": {"message_id": 51, "date": 1000, "chat": {"id": 7, "type": "private"}, "text": "first"},
            })
            if "7" in bot._current:
                await bot._current["7"]
            await bot._handle_update(client, {
                "update_id": 2,
                "edited_message": {
                    "message_id": 51, "date": 1000, "edit_date": 1005,
                    "chat": {"id": 7, "type": "private"}, "text": "edited too late",
                },
            })
            if "7" in bot._current:
                await bot._current["7"]
        self.assertEqual(turns, ["first"])

    async def test_unanswered_edit_within_window_runs_and_expired_ignored(self):
        turns = []

        async def answer_fn(text, meta, progress):
            turns.append(text)
            return {"text": "ok"}

        bot = TelegramBot("tok", ["7"], answer_fn)
        sent = []
        async with self._client(sent) as client:
            await bot._handle_update(client, {
                "update_id": 1,
                "edited_message": {
                    "message_id": 52, "date": 1000, "edit_date": 1025,
                    "chat": {"id": 7, "type": "private"}, "text": "fresh edit",
                },
            })
            if "7" in bot._current:
                await bot._current["7"]
            await bot._handle_update(client, {
                "update_id": 2,
                "edited_message": {
                    "message_id": 53, "date": 1000, "edit_date": 1060,
                    "chat": {"id": 7, "type": "private"}, "text": "stale edit",
                },
            })
            if "7" in bot._current:
                await bot._current["7"]
        self.assertEqual(turns, ["fresh edit"])

    async def test_customer_bot_ignores_edit_while_running(self):
        started = asyncio.Event()
        release = asyncio.Event()
        turns = []

        async def answer_fn(text, meta, progress):
            turns.append(text)
            started.set()
            await asyncio.wait_for(release.wait(), timeout=5.0)
            return {"text": "ok"}

        bot = TelegramBot("tok", ["7"], answer_fn, giau_trang_thai=True)
        sent = []
        async with self._client(sent) as client:
            await bot._handle_update(client, {
                "update_id": 1,
                "message": {"message_id": 54, "date": 1000, "chat": {"id": 7, "type": "private"}, "text": "hi"},
            })
            await asyncio.wait_for(started.wait(), timeout=1.0)
            await bot._handle_update(client, {
                "update_id": 2,
                "edited_message": {
                    "message_id": 54, "date": 1000, "edit_date": 1005,
                    "chat": {"id": 7, "type": "private"}, "text": "hi again",
                },
            })
            release.set()
            if "7" in bot._current:
                await bot._current["7"]
        self.assertEqual(turns, ["hi"])
        self.assertFalse(any("sửa lại" in str(p) for _, p in sent))


if __name__ == "__main__":
    unittest.main()
