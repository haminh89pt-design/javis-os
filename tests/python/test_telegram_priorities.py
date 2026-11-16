"""Real control/transfer code with isolated state, fake engines and no Telegram traffic."""
from _paths import ROOT, SERVER
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

TMP = tempfile.TemporaryDirectory(prefix="tg-priorities-", ignore_cleanup_errors=True)
os.environ["JAVIS_STATE_DIR"] = str(Path(TMP.name) / "state")
os.environ["BRAINS_DIR"] = str(Path(TMP.name) / "brains")
os.environ["JAVIS_API_STREAM_TOOLS"] = "0"
Path(os.environ["JAVIS_STATE_DIR"]).mkdir()
Path(os.environ["BRAINS_DIR"]).mkdir()

import main
import chat_transfer as CT
import chat_bridge as CB
import telegram_control as TC
import turn_context
from chat_runtime import ChatRuntime


class Controls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Path(tempfile.mkdtemp(dir=TMP.name))
        self.source, self.target = self.base / "Source", self.base / "Target"
        self.source.mkdir(); self.target.mkdir()
        self.brain = str(self.source)
        self.chat = "100"
        self.store = main.get_store()
        self.sid = self.store.create_session(brain=str(self.target), title="Same title", channel="web")
        self.runtime = ChatRuntime()
        self.reports = []
        self.dispatches = []
        self.block = asyncio.Event()
        self.model_get = lambda sid: {"route": {"provider": "test", "model": "test-model", "reasoning": "medium"}}
        self.patches = [patch.object(CT, "FILE", self.base / "transfers.json"),
                        patch.object(TC, "PIN_FILE", self.base / "pins.json"),
                        patch.object(CB, "_store", lambda: self.store),
                        patch.object(CB, "_rt", lambda: self.runtime),
                        patch.object(CB, "gui", self.gui),
                        patch.object(main, "_CHAT_RUNTIME", self.runtime),
                        patch.object(main, "cancel_all", lambda tag: None)]
        for p in self.patches: p.start()
        CT.gan(lambda: self.base, lambda b: [b], self.notify, model_get=self.model_get,
               cancel_job=main._transfer_cancel_job)
        TC._REFS.clear(); TC._TIMINGS.clear()
        TC.set_pin(self.chat, self.brain, {"id": self.sid, "brain": str(self.target)})
        self.meta = {"message_id": 1, "chat_id": self.chat, "user_id": self.chat, "platform": "telegram", "chat_type": "private"}

    async def asyncTearDown(self):
        tasks = list(CT._TASKS.values()) + [j.task for j in self.runtime._jobs.values()] + list(TC._CARDS.values())
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        CT._TASKS.clear(); CT._JOBS.clear(); TC._CARDS.clear()
        for p in reversed(self.patches): p.stop()

    async def notify(self, chat, text, **kw):
        self.reports.append((chat, text))
        return True, ""

    async def gui(self, sid, text, source, *, idle_only=False):
        self.assertTrue(idle_only)
        self.assertFalse(self.runtime.get_job(sid))
        self.dispatches.append(text)
        after = self.store.append_message(sid, "user", text)
        async def run():
            await self.block.wait()
            self.store.append_message(sid, "assistant", "answer:" + text)
        task = asyncio.create_task(run())
        self.runtime.register_job(sid, task, "test:" + text)
        return {"ok": True, "after_id": after, "job": self.runtime.get_job(sid)}

    async def finish(self):
        self.block.set()
        for _ in range(30):
            if not CT._TASKS: return
            await asyncio.sleep(0.1)
        self.fail("watchers did not finish")

    async def test_pin_button_scope_and_duplicate_names(self):
        other = self.store.create_session(brain=str(self.target), title="Same title", channel="web")
        menu = await TC.tabs(self.chat, self.brain, str(self.target))
        buttons = [r[0] for r in menu["reply_markup"]["inline_keyboard"] if r[0]["text"] == "Same title"]
        self.assertEqual(len(buttons), 2)
        self.assertNotEqual(buttons[0]["callback_data"], buttons[1]["callback_data"])
        data = buttons[0]["callback_data"]
        self.assertTrue((await TC.callback(data, "999", self.brain))["alert"])
        self.assertTrue((await TC.callback(data, self.chat, str(self.target)))["alert"])
        out = await TC.callback(data, self.chat, self.brain)
        self.assertIn("test-model", out["text"])
        self.assertIn(TC.pin(self.chat, self.brain)["id"], (self.sid, other))

    async def test_deleted_pin_never_falls_back_to_ai(self):
        with patch.object(self.store, "get_session", return_value=None), patch.object(main, "_tg_brain", return_value=self.brain), patch.object(main, "_tg_answer", new_callable=AsyncMock) as ai:
            out = await main._tg_owner_answer("do something", self.meta)
            self.assertIn("không còn hợp lệ", out["text"])
            ai.assert_not_called()

    async def test_group_nonowner_cannot_route_or_use_commands(self):
        meta = {**self.meta, "chat_type": "group", "user_id": "999"}
        with patch.object(main, "_tg_brain", return_value=self.brain), patch.object(main, "_TG_BOT", None), patch.object(main.cfgmod, "read_settings", return_value={"telegram": {"owner_user_ids": ["100"]}}):
            out = await main._tg_owner_answer("do it", meta)
            self.assertIn("Chỉ chủ", out["text"])
            for cmd in ("tabs", "work", "latency", "send"):
                self.assertIn("Chỉ chủ", (await main._tg_command(cmd, "", self.chat, meta))["reply"])
            self.assertFalse(self.dispatches)

    async def test_retry_is_idempotent_and_context_resets(self):
        before = turn_context.current()
        await TC.send(self.chat, self.brain, "one", self.meta)
        await TC.send(self.chat, self.brain, "one", self.meta)
        self.assertEqual(self.dispatches, ["one"])
        self.assertEqual(turn_context.current(), before)
        await self.finish()
        self.assertEqual(len(self.reports), 1)
        self.assertEqual(self.reports[0][0], self.chat)

    async def test_queued_requests_get_separate_answers(self):
        await TC.send(self.chat, self.brain, "one", self.meta)
        await TC.send(self.chat, self.brain, "two", {**self.meta, "message_id": 2})
        self.assertEqual([x["status"] for x in CT._load().values()], ["running", "queued"])
        await self.finish()
        results = list(CT._load().values())
        self.assertEqual([x["result"]["answer"] for x in results], ["answer:one", "answer:two"])

    async def test_cancel_queued_does_not_cancel_running(self):
        await TC.send(self.chat, self.brain, "one", self.meta)
        await TC.send(self.chat, self.brain, "two", {**self.meta, "message_id": 2})
        rid = list(CT._load())[1]
        out = await TC.callback("tc:stop:" + rid, self.chat, self.brain)
        self.assertIn("Đã dừng", out["text"])
        self.assertFalse(self.runtime.get_job(self.sid).task.cancelling())
        await self.finish()
        self.assertEqual(self.dispatches, ["one"])

    async def test_web_correction_in_same_job_keeps_answer(self):
        await TC.send(self.chat, self.brain, "one", self.meta)
        self.store.append_message(self.sid, "user", "a correction from the laptop")
        await self.finish()
        self.assertEqual(next(iter(CT._load().values()))["result"]["answer"], "answer:one")

    async def test_stale_stop_cannot_cancel_replacement_job(self):
        await TC.send(self.chat, self.brain, "one", self.meta)
        rid = next(iter(CT._load()))
        old = self.runtime.get_job(self.sid)
        old.task.cancel()
        await asyncio.gather(old.task, return_exceptions=True)
        replacement = asyncio.create_task(asyncio.sleep(10))
        self.runtime.register_job(self.sid, replacement, "new")
        out = CT.cancel(rid, self.brain, self.chat)
        self.assertIn("cancel_error", out)
        self.assertFalse(replacement.cancelling())
        with self.assertRaises(ValueError): CT.cancel(rid, self.brain, "999")

    async def test_running_stop_and_result_owner(self):
        await TC.send(self.chat, self.brain, "one", self.meta)
        rid = next(iter(CT._load()))
        CT.cancel(rid, self.brain, self.chat)
        await self.finish()
        self.assertEqual(CT._load()[rid]["status"], "cancelled")
        self.assertTrue((await TC.callback("tc:result:" + rid, "999", self.brain))["alert"])

    async def test_restart_interrupts_queue_without_resend(self):
        CT._save({"r": {"request_id": "r", "id": self.sid, "status": "queued", "reply_to": "", "source_chat": self.chat, "source_brain": self.brain}})
        await CT.resume()
        self.assertEqual(CT._load()["r"]["status"], "interrupted")
        self.assertFalse(self.dispatches)

    async def test_unknown_model_does_not_change_settings(self):
        TC.set_pin(self.chat, self.brain)
        with patch.object(main, "_tg_brain", return_value=self.brain), patch.object(main.cfgmod, "read_settings", return_value={"model": {}}), patch.object(main.cfgmod, "write_settings") as write, patch.object(main, "_tg_provider_cho_model", new=AsyncMock(return_value=(None, []))), patch.object(main, "_model_provider_kb", new=AsyncMock(return_value={"inline_keyboard": []})):
            out = await main._tg_command("model", "not-real", self.chat)
            self.assertIn("Cấu hình chưa đổi", out["reply"])
            write.assert_not_called()

    async def test_cancel_during_dispatch_is_not_stuck_sending(self):
        entered = asyncio.Event()
        async def suspended(*args, **kwargs):
            entered.set()
            await asyncio.sleep(30)
        with patch.object(CB, "gui", suspended):
            task = asyncio.create_task(TC.send(self.chat, self.brain, "one", self.meta))
            await entered.wait()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(next(iter(CT._load().values()))["status"], "uncertain")
        await self.finish()

    async def test_long_request_ids_fit_callback_limit(self):
        rid = "việc" * 30
        CT._save({rid: {"request_id": rid, "id": self.sid, "title": "Long", "status": "done", "created": 1,
                       "source_chat": self.chat, "source_brain": self.brain, "brain": str(self.target)}})
        for view in (TC.work(self.chat, self.brain), TC.receipt(self.chat, self.brain, rid)):
            for row in view["reply_markup"]["inline_keyboard"]:
                for button in row:
                    self.assertLessEqual(len(button["callback_data"].encode()), 64)
                    result = await TC.callback(button["callback_data"], self.chat, self.brain)
                    self.assertIn("Long", result["text"])

    async def test_work_menu_is_not_overwritten_by_card_watcher(self):
        await TC.send(self.chat, self.brain, "one", self.meta)
        menu = TC.work(self.chat, self.brain)
        TC.attach_card(None, None, self.chat, 123, menu["reply_markup"])
        self.assertNotIn((self.chat, 123), TC._CARDS)
        await self.finish()

    async def test_latency_scopes_chat_and_distinguishes_ack(self):
        TC.timing(self.chat, "turn", total_ms=250, tools_ms=50)
        TC.timing("999", "turn", total_ms=999999)
        TC.timing(self.chat, "transfer", total_ms=10)
        out = TC.latency(self.chat)["reply"]
        self.assertIn("250", out)
        self.assertNotIn("999999", out)
        self.assertIn("chưa gồm chạy tab", out)
        self.assertIn("Gọi công cụ", out)


if __name__ == "__main__":
    unittest.main()
