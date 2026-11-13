"""Polling health reflects transport failures and recovers without leaking bot URLs.

Run with python tests/run.py telegram_polling_status. All HTTP traffic is mocked.
"""
from _paths import ROOT, SERVER  # noqa: F401
import asyncio
import contextlib
import io
import unittest
from unittest.mock import patch

import httpx
import telegram_bot


class PollingStatusTests(unittest.IsolatedAsyncioTestCase):
    async def run_poll(self, failure, *, recover=False, repeats=1):
        bot = telegram_bot.TelegramBot("test-secret", "123", None)
        snapshots = []
        calls = []
        poll_count = 0

        def respond(request):
            nonlocal poll_count
            method = request.url.path.rsplit("/", 1)[-1]
            calls.append(method)
            if method == "getMe":
                return httpx.Response(200, json={"ok": True, "result": {"id": 42}})
            if method != "getUpdates" or request.url.params.get("timeout") == "0":
                return httpx.Response(200, json={"ok": True, "result": []})
            poll_count += 1
            if poll_count <= repeats:
                if isinstance(failure, BaseException):
                    raise failure
                return httpx.Response(200, json=failure)
            bot._stop = True
            return httpx.Response(200, json={"ok": True, "result": []})

        async def backoff(seconds):
            snapshots.append((bot.status, bot.last_error, seconds))
            if not recover and len(snapshots) >= repeats:
                bot._stop = True

        stderr = io.StringIO()
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with (patch.object(telegram_bot.httpx, "AsyncClient", return_value=client),
              patch.object(telegram_bot.asyncio, "sleep", side_effect=backoff),
              contextlib.redirect_stderr(stderr)):
            try:
                await bot._loop()
            finally:
                self.assertTrue(client.is_closed)
        return bot, snapshots, stderr.getvalue(), calls

    async def test_transport_failures_are_visible_and_redacted(self):
        for error in (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.ReadError):
            with self.subTest(error=error.__name__):
                bot, snapshots, log, _ = await self.run_poll(
                    error("https://api.telegram.org/bottest-secret/getUpdates"))
                self.assertEqual(bot.status, "error")
                self.assertIn(error.__name__, bot.last_error)
                self.assertEqual(snapshots, [("error", bot.last_error, 1)])
                self.assertNotIn("test-secret", bot.last_error + log)
                self.assertNotIn("api.telegram.org", bot.last_error + log)

    async def test_poll_error_log_has_a_utc_timestamp(self):
        _, _, log, _ = await self.run_poll(httpx.ReadTimeout("private-url"))
        self.assertRegex(log, r"\[telegram loop\] \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z ReadTimeout")

    async def test_success_clears_each_transport_error(self):
        for error in (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.ReadError):
            with self.subTest(error=error.__name__):
                bot, snapshots, _, _ = await self.run_poll(error("private-url"), recover=True)
                self.assertEqual(snapshots[0][0], "error")
                self.assertIn(error.__name__, snapshots[0][1])
                self.assertEqual((bot.status, bot.last_error), ("polling", ""))

    async def test_repeated_failures_stay_visible_until_recovery(self):
        bot, snapshots, _, _ = await self.run_poll(httpx.ReadError("private-url"), recover=True, repeats=3)
        self.assertEqual(len(snapshots), 3)
        self.assertTrue(all(status == "error" and delay == 1 for status, _, delay in snapshots))
        self.assertEqual((bot.status, bot.last_error), ("polling", ""))

    async def test_conflict_keeps_its_status_and_backoff(self):
        bot, snapshots, _, _ = await self.run_poll(
            {"ok": False, "error_code": 409, "description": "Another poller is active"})
        self.assertEqual(snapshots, [("conflict", "Another poller is active", 20)])
        self.assertEqual(bot.status, "conflict")

    async def test_api_failure_keeps_its_description_and_backoff(self):
        bot, snapshots, _, _ = await self.run_poll(
            {"ok": False, "error_code": 429, "description": "Too many requests"})
        self.assertEqual(snapshots, [("error", "Too many requests", 10)])
        self.assertEqual(bot.last_error, "Too many requests")

    async def test_success_also_clears_conflict(self):
        bot, snapshots, _, _ = await self.run_poll(
            {"ok": False, "error_code": 409, "description": "Another poller is active"}, recover=True)
        self.assertEqual(snapshots[0][0], "conflict")
        self.assertEqual((bot.status, bot.last_error), ("polling", ""))

    async def test_cancellation_propagates_without_backoff(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_poll(asyncio.CancelledError())


if __name__ == "__main__":
    unittest.main()
