"""Stage A3: retries on 429/transient errors, outbox queuing/flushing, bell notifications, and token redaction."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import telegram_bot
from telegram_bot import TelegramBot


class ReliableSendTests(unittest.IsolatedAsyncioTestCase):
    async def test_important_send_retries_429_and_succeeds(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(429, json={"ok": False, "error_code": 429, "parameters": {"retry_after": 0.02}})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

        bot = TelegramBot("tok-secret", ["7"], None)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await bot._send(client, "7", "hello", important=True)
        self.assertEqual(calls, 2)
        self.assertEqual(bot._outbox, [])

    async def test_important_send_retries_transient_read_timeout(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise httpx.ReadTimeout("https://api.telegram.org/bottok-secret/sendMessage")
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 2}})

        bot = TelegramBot("tok-secret", ["7"], None)
        sleeps = []

        async def fast_sleep(sec):
            sleeps.append(sec)

        with patch.object(telegram_bot.asyncio, "sleep", side_effect=fast_sleep):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                await bot._send(client, "7", "recovered", important=True)
        self.assertEqual(calls, 3)
        self.assertEqual(bot._outbox, [])
        self.assertEqual(len(sleeps), 2)

    async def test_total_failure_queues_outbox_notifies_and_flushes(self):
        notices = []

        def notify(txt, dedup=""):
            notices.append((txt, dedup))

        def failing_handler(request):
            raise httpx.ReadTimeout("https://api.telegram.org/bottok-secret/sendMessage")

        bot = TelegramBot("tok-secret", ["7"], None)
        bot.notify_fn = notify

        stderr = io.StringIO()
        with (patch.object(telegram_bot.asyncio, "sleep", return_value=None),
              contextlib.redirect_stderr(stderr)):
            async with httpx.AsyncClient(transport=httpx.MockTransport(failing_handler)) as client:
                await bot._send(client, "7", "important final reply", important=True)

        self.assertEqual(len(bot._outbox), 1)
        self.assertEqual(bot._outbox[0]["text"], "important final reply")
        self.assertEqual(len(notices), 1)
        self.assertNotIn("tok-secret", stderr.getvalue())

        sent_texts = []

        def healthy_handler(request):
            payload = json.loads(request.content.decode("utf-8"))
            sent_texts.append(payload["text"])
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 10}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(healthy_handler)) as client:
            await bot._flush_outbox(client)

        self.assertEqual(bot._outbox, [])
        self.assertEqual(len(sent_texts), 1)
        self.assertIn("important final reply", sent_texts[0])

    async def test_status_edit_does_not_retry_on_429_or_timeout(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(429, json={"ok": False, "error_code": 429, "parameters": {"retry_after": 5}})

        bot = TelegramBot("tok-secret", ["7"], None)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await bot._edit_status(client, "7", 99, "working...")
        self.assertEqual(calls, 1)

    async def test_send_text_and_send_file_retry_without_leaking_token(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ReadTimeout("https://api.telegram.org/botvery-secret-tok/sendMessage")
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 5}})

        bot = TelegramBot("very-secret-tok", ["7"], None)
        stderr = io.StringIO()
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with (patch.object(telegram_bot.httpx, "AsyncClient", return_value=client),
              patch.object(telegram_bot.asyncio, "sleep", return_value=None),
              contextlib.redirect_stderr(stderr)):
            ok, err = await bot.send_text("7", "hello")
        self.assertTrue(ok)
        self.assertEqual(err, "")
        self.assertEqual(calls, 2)
        self.assertNotIn("very-secret-tok", stderr.getvalue())

        file_calls = 0

        def file_handler(request):
            nonlocal file_calls
            file_calls += 1
            if file_calls == 1:
                raise httpx.ReadTimeout("https://api.telegram.org/botvery-secret-tok/sendDocument")
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 6}})

        with tempfile.TemporaryDirectory() as tmp:
            fpath = Path(tmp) / "note.txt"
            fpath.write_text("abc", encoding="utf-8")
            client2 = httpx.AsyncClient(transport=httpx.MockTransport(file_handler))
            with (patch.object(telegram_bot.httpx, "AsyncClient", return_value=client2),
                  patch.object(telegram_bot.asyncio, "sleep", return_value=None)):
                ok, err = await bot.send_file(fpath, chat="7")
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertEqual(file_calls, 2)

    async def test_minimal_bot_new_instance_supports_handle_turn(self):
        bot = TelegramBot.__new__(TelegramBot)
        bot.token = "tok"
        bot.chat_ids = ["7"]
        bot.giau_trang_thai = False

        async def ans(text, meta, progress):
            return {"text": "done", "files": []}

        bot.answer_fn = ans
        sent = []

        def handler(request):
            method = request.url.path.rsplit("/", 1)[-1]
            sent.append(method)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sent) + 1}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 42})
        self.assertIn("sendMessage", sent)
        self.assertIn(42, bot._answered["7"])


if __name__ == "__main__":
    unittest.main()
