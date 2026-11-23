"""Stage A1: slow commands and inline callbacks must not block other chats or /stop."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgcmdnb-"))

import httpx

import main
from telegram_bot import TelegramBot


class _Resp:
    def __init__(self, data):
        self._d = data
        self.status_code = 200
        self.content = b"{}"

    def json(self):
        return self._d


class _FakeClient:
    def __init__(self):
        self.sent = []

    async def post(self, url, json=None, data=None, files=None):
        method = url.rsplit("/", 1)[-1]
        self.sent.append((method, json or data or {}))
        return _Resp({"ok": True, "result": {"message_id": len(self.sent)}})


class NonBlockingCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_command_does_not_block_other_chats_or_stop(self):
        order = []
        release_slow = asyncio.Event()

        async def command_fn(cmd, arg, chat, meta=None):
            order.append(f"{chat}:{cmd}:start")
            if cmd == "usage" and chat == "100":
                await asyncio.wait_for(release_slow.wait(), timeout=5.0)
                order.append(f"{chat}:{cmd}:end")
                return {"reply": "usage ready"}
            order.append(f"{chat}:{cmd}:end")
            if cmd == "help":
                return {"reply": "help ready"}
            return None

        bot = TelegramBot("tok", ["100", "200"], lambda *a: None, command_fn=command_fn)
        client = _FakeClient()

        t0 = time.monotonic()
        await bot._handle_update(client, {
            "update_id": 1,
            "message": {"message_id": 10, "chat": {"id": 100, "type": "private"}, "text": "/usage"},
        })
        await asyncio.sleep(0.02)
        await bot._handle_update(client, {
            "update_id": 2,
            "message": {"message_id": 11, "chat": {"id": 200, "type": "private"}, "text": "/stop"},
        })
        await bot._handle_update(client, {
            "update_id": 3,
            "message": {"message_id": 12, "chat": {"id": 200, "type": "private"}, "text": "/help"},
        })
        # Wait only for chat 200's lane, while chat 100's /usage is still blocked.
        if "200" in bot._lanes:
            await asyncio.wait_for(bot._lanes["200"], timeout=1.0)
        elapsed_b = time.monotonic() - t0
        self.assertLess(elapsed_b, 0.5)
        self.assertIn("200:stop:end", order)
        self.assertIn("200:help:end", order)
        self.assertNotIn("100:usage:end", order)

        release_slow.set()
        if bot._lane_tasks:
            await asyncio.gather(*list(bot._lane_tasks))
        self.assertIn("100:usage:end", order)

    async def test_commands_in_same_chat_stay_ordered(self):
        order = []

        async def command_fn(cmd, arg, chat, meta=None):
            order.append(f"{cmd}:start")
            if cmd == "slow":
                await asyncio.sleep(0.15)
            order.append(f"{cmd}:end")
            return {"reply": cmd}

        bot = TelegramBot("tok", ["100"], lambda *a: None, command_fn=command_fn)
        client = _FakeClient()
        await bot._handle_update(client, {
            "update_id": 1,
            "message": {"message_id": 1, "chat": {"id": 100, "type": "private"}, "text": "/slow"},
        })
        await bot._handle_update(client, {
            "update_id": 2,
            "message": {"message_id": 2, "chat": {"id": 100, "type": "private"}, "text": "/status"},
        })
        if bot._lane_tasks:
            await asyncio.gather(*list(bot._lane_tasks))
        self.assertEqual(order, ["slow:start", "slow:end", "status:start", "status:end"])

    async def test_slow_callback_does_not_block_dispatch(self):
        release_cb = asyncio.Event()

        async def callback_fn(data, chat):
            await asyncio.wait_for(release_cb.wait(), timeout=5.0)
            return {"alert": "done"}

        async def command_fn(cmd, arg, chat, meta=None):
            return {"reply": f"cmd:{cmd}"}

        bot = TelegramBot("tok", ["100", "200"], lambda *a: None,
                          command_fn=command_fn, callback_fn=callback_fn)
        client = _FakeClient()
        t0 = time.monotonic()
        await bot._handle_update(client, {
            "update_id": 1,
            "callback_query": {
                "id": "cb1",
                "data": "mp:test",
                "message": {"message_id": 5, "chat": {"id": 100, "type": "private"}},
            },
        })
        await bot._handle_update(client, {
            "update_id": 2,
            "message": {"message_id": 6, "chat": {"id": 200, "type": "private"}, "text": "/stop"},
        })
        self.assertLess(time.monotonic() - t0, 0.5)
        release_cb.set()
        if bot._lane_tasks:
            await asyncio.gather(*list(bot._lane_tasks))

    async def test_usage_command_has_timeout_guard(self):
        async def slow_credits(*a, **kw):
            await asyncio.sleep(10.0)
            return {"remaining": 1}

        t0 = time.monotonic()
        with patch.object(main, "_openrouter_credits", side_effect=slow_credits):
            res = await main._tg_command("usage", "", chat="100")
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 4.0)
        self.assertIsInstance(res, dict)
        self.assertIn("reply", res)


if __name__ == "__main__":
    unittest.main()
