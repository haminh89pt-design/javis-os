"""Menu taps survive a half-blocked line to api.telegram.org (owner report 20/11/2026).

The ISP drops 25-50% of new connections to Telegram. A dropped connect used to hang up to the full 20 s send
deadline and was never retried, so a tap on /model or /brain spun forever. Rules checked here:
- every send carries a short CONNECT deadline (the read deadline stays long);
- a connect-phase failure (request never left the machine) is retried for menu/command calls;
- a failure after the request may have arrived (ReadError) is NOT retried for a non-important call;
- status bubbles, typing and reactions keep one attempt (they run inside the engine's progress callback);
- the shared client keeps idle sockets warm so most taps never open a new connection.

Run with python tests/run.py telegram_connect_retry. All HTTP traffic is mocked.
"""
from _paths import ROOT, SERVER  # noqa: F401
import asyncio
import contextlib
import io
import unittest
from unittest.mock import patch

import httpx
import telegram_bot


def make_bot():
    return telegram_bot.TelegramBot("test-secret", "123", None)


class Flaky:
    """MockTransport handler: raise `errors` in order for `method`, then answer ok."""

    def __init__(self, method, errors):
        self.method = method
        self.errors = list(errors)
        self.calls = []
        self.timeouts = []

    def __call__(self, request):
        method = request.url.path.rsplit("/", 1)[-1]
        self.calls.append(method)
        self.timeouts.append(request.extensions.get("timeout"))
        if method == self.method and self.errors:
            raise self.errors.pop(0)(f"https://api.telegram.org/bottest-secret/{method}")
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})


async def no_sleep(_s):
    return None


class ConnectRetryTests(unittest.IsolatedAsyncioTestCase):
    async def run_call(self, handler, coro_fn):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        stderr = io.StringIO()
        try:
            with patch.object(telegram_bot.asyncio, "sleep", side_effect=no_sleep), contextlib.redirect_stderr(stderr):
                return await coro_fn(client), stderr.getvalue()
        finally:
            await client.aclose()

    async def test_callback_answer_retries_connect_failures(self):
        bot = make_bot()
        h = Flaky("answerCallbackQuery", [httpx.ConnectError, httpx.ConnectTimeout])
        d, log = await self.run_call(h, lambda c: bot._tg_call(
            c, "answerCallbackQuery", {"callback_query_id": "1"}, retry_connect=True))
        self.assertTrue(d.get("ok"))
        self.assertEqual(h.calls.count("answerCallbackQuery"), 3)
        self.assertNotIn("test-secret", log)

    async def test_read_error_is_not_retried_for_plain_call(self):
        bot = make_bot()
        h = Flaky("sendMessage", [httpx.ReadError])
        d, _ = await self.run_call(h, lambda c: bot._tg_call(
            c, "sendMessage", {"chat_id": "1", "text": "x"}, retry_connect=True))
        self.assertFalse(d.get("ok"))
        self.assertTrue(d.get("_network"))
        self.assertEqual(h.calls.count("sendMessage"), 1)

    async def test_status_edit_keeps_single_attempt(self):
        bot = make_bot()
        h = Flaky("editMessageText", [httpx.ConnectError, httpx.ConnectError])
        await self.run_call(h, lambda c: bot._edit_status(c, "1", 5, "⏳"))
        self.assertEqual(h.calls.count("editMessageText"), 1)

    async def test_typing_keeps_single_attempt(self):
        bot = make_bot()
        h = Flaky("sendChatAction", [httpx.ConnectError])
        await self.run_call(h, lambda c: bot._typing(c, "1"))
        self.assertEqual(h.calls.count("sendChatAction"), 1)

    async def test_connect_retries_stay_bounded(self):
        bot = make_bot()
        h = Flaky("answerCallbackQuery", [httpx.ConnectError] * 10)
        d, _ = await self.run_call(h, lambda c: bot._tg_call(
            c, "answerCallbackQuery", {"callback_query_id": "1"}, retry_connect=True))
        self.assertFalse(d.get("ok"))
        self.assertEqual(h.calls.count("answerCallbackQuery"), telegram_bot.CONNECT_RETRIES + 1)

    async def test_send_carries_short_connect_deadline(self):
        bot = make_bot()
        h = Flaky("sendMessage", [])
        await self.run_call(h, lambda c: bot._tg_call(c, "sendMessage", {"chat_id": "1", "text": "x"}))
        t = h.timeouts[-1]
        self.assertEqual(t["connect"], telegram_bot.CONNECT_TIMEOUT_S)
        self.assertEqual(t["read"], telegram_bot.SEND_TIMEOUT_S)
        # Three tries must fit inside Telegram's ~15 s answerCallbackQuery window.
        self.assertLessEqual(telegram_bot.CONNECT_TIMEOUT_S * (telegram_bot.CONNECT_RETRIES + 1), 10)

    async def test_command_reply_retries_connect_failure(self):
        bot = make_bot()
        h = Flaky("sendMessage", [httpx.ConnectError])
        await self.run_call(h, lambda c: bot._send(c, "1", "Chọn model:",
                                                     {"inline_keyboard": [[{"text": "a", "callback_data": "b"}]]}))
        self.assertEqual(h.calls.count("sendMessage"), 2)

    async def test_menu_edit_from_callback_retries_connect_failure(self):
        bot = make_bot()
        h = Flaky("editMessageText", [httpx.ConnectError])

        async def cb(data, chat):
            return {"text": "Model", "alert": ""}

        bot.callback_fn = cb
        cq = {"id": "9", "data": "mn:home", "from": {"id": 123},
              "message": {"message_id": 5, "chat": {"id": 123, "type": "private"}}}
        await self.run_call(h, lambda c: bot._handle_callback(c, cq))
        self.assertEqual(h.calls.count("editMessageText"), 2)
        self.assertEqual(h.calls.count("answerCallbackQuery"), 1)

    def test_poll_client_keeps_sockets_warm(self):
        c = telegram_bot._poll_client()
        try:
            pool = c._transport._pool
            self.assertGreaterEqual(pool._keepalive_expiry, 30)
            self.assertEqual(c.timeout.connect, telegram_bot.CONNECT_TIMEOUT_S)
        finally:
            asyncio.run(c.aclose())


if __name__ == "__main__":
    unittest.main()
