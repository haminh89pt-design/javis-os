"""Polling health reflects transport failures and recovers without leaking bot URLs.

Run with python tests/run.py telegram_polling_status. All HTTP traffic is mocked.
"""
from _paths import ROOT, SERVER  # noqa: F401
import asyncio
import contextlib
import io
import json
import time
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

    async def test_get_updates_sends_allowed_updates_and_tracks_last_update_at(self):
        bot = telegram_bot.TelegramBot("test-secret", "123", None)
        seen_allowed = []
        seen_answers = []

        async def answer(text, meta, progress):
            seen_answers.append(text)
            return {"text": "ok"}

        bot.answer_fn = answer

        def respond(request):
            method = request.url.path.rsplit("/", 1)[-1]
            if method == "getMe":
                return httpx.Response(200, json={"ok": True, "result": {"id": 42}})
            if method == "getUpdates":
                seen_allowed.append(request.url.params.get("allowed_updates"))
                if request.url.params.get("timeout") == "0":
                    return httpx.Response(200, json={"ok": True, "result": []})
                bot._stop = True
                return httpx.Response(200, json={"ok": True, "result": [
                    {"update_id": 1, "message": {"message_id": 9, "date": int(time.time()),
                                                 "chat": {"id": 123, "type": "private"}, "text": "hi"}}
                ]})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 10}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch.object(telegram_bot.httpx, "AsyncClient", return_value=client):
            await bot._loop()
        for t in list(bot._current.values()):
            await t
        self.assertTrue(all(x == json.dumps(telegram_bot.ALLOWED_UPDATES) for x in seen_allowed))
        self.assertGreater(bot.last_update_at, 0.0)
        self.assertEqual(seen_answers, ["hi"])

    async def test_errors_last_hour_prunes_old_entries(self):
        bot = telegram_bot.TelegramBot("test-secret", "123", None)
        now = time.time()
        bot._poll_errors.extend([now - 7200, now - 3605, now - 100, now - 10])
        self.assertEqual(bot.errors_last_hour(), 2)

    async def test_rebuilds_client_after_sustained_errors(self):
        bot = telegram_bot.TelegramBot("test-secret", "123", None)
        clients = []
        poll_count = 0
        real_client_cls = httpx.AsyncClient
        real_sleep = asyncio.sleep

        def respond(request):
            nonlocal poll_count
            method = request.url.path.rsplit("/", 1)[-1]
            if method == "getMe":
                return httpx.Response(200, json={"ok": True, "result": {"id": 42}})
            if method != "getUpdates" or request.url.params.get("timeout") == "0":
                return httpx.Response(200, json={"ok": True, "result": []})
            poll_count += 1
            if poll_count <= 2:
                raise httpx.ReadTimeout("private")
            bot._stop = True
            return httpx.Response(200, json={"ok": True, "result": []})

        def make_client(**kw):
            c = real_client_cls(transport=httpx.MockTransport(respond))
            clients.append(c)
            return c

        async def tick_sleep(sec):
            await real_sleep(0.03)

        stderr = io.StringIO()
        with (patch.object(telegram_bot, "ERROR_REBUILD_S", 0.01),
              patch.object(telegram_bot.httpx, "AsyncClient", side_effect=make_client),
              patch.object(telegram_bot.asyncio, "sleep", side_effect=tick_sleep),
              contextlib.redirect_stderr(stderr)):
            await bot._loop()

        self.assertGreaterEqual(len(clients), 2)
        self.assertTrue(all(c.is_closed for c in clients))
        self.assertGreaterEqual(bot.errors_last_hour(), 2)

    async def test_run_supervised_restarts_on_crash_and_notifies(self):
        notices = []
        bot = telegram_bot.TelegramBot("test-secret", "123", None)
        bot.notify_fn = lambda txt, dedup="": notices.append((txt, dedup))
        attempts = 0

        async def flaky_loop():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("boom")
            bot._stop = True

        stderr = io.StringIO()
        with (patch.object(bot, "_loop", side_effect=flaky_loop),
              patch.object(telegram_bot.asyncio, "sleep", return_value=None),
              contextlib.redirect_stderr(stderr)):
            await bot._run_supervised()

        self.assertEqual(attempts, 2)
        self.assertEqual(bot.loop_restarts, 1)
        self.assertEqual(len(notices), 1)
        self.assertNotIn("test-secret", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
