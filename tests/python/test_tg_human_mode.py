"""Stage D1, D2, D5, D6, D7, D8 verification: natural owner UX without touching customer human mode."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-d-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(TEMP_ROOT / "state")
(TEMP_ROOT / "brains" / "BrainTest").mkdir(parents=True, exist_ok=True)
(TEMP_ROOT / "state").mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT / "server"))

import bot_gateway  # noqa: E402
import channel_context  # noqa: E402
import config as cfgmod  # noqa: E402
import httpx  # noqa: E402
import main  # noqa: E402
import telegram_bot  # noqa: E402
from telegram_bot import TelegramBot  # noqa: E402


def _mock_client(calls, *, fail_reaction=False):
    mid = 500

    def handler(request):
        nonlocal mid
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "sendVoice":
            calls.append((method, {"multipart": True, "len": len(request.content)}))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 999}})
        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        calls.append((method, payload))
        if method == "setMessageReaction" and fail_reaction:
            return httpx.Response(400, json={"ok": False, "description": "REACTIONS_DISABLED"})
        if method == "sendMessage":
            mid += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": mid}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class HumanModeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for k in ("JAVIS_TG_TRACE", "JAVIS_TG_TRACE_DELAY_S", "JAVIS_TG_REACTION", "JAVIS_TG_PARSE"):
            os.environ.pop(k, None)

    def test_defaults_and_static_tone_prompt_lines(self):
        self.assertEqual(cfgmod._DEFAULT["telegram"]["trace"], "tools")
        self.assertEqual(cfgmod._DEFAULT["telegram"]["voice_reply"], "off")
        self.assertEqual(main._tg_trace_mode({}), "tools")
        self.assertEqual(main._tg_voice_reply_mode({}), "off")
        self.assertEqual(main._tg_status_delay_s(), 3.0)

        # Human tool labels in nhan_ngan(human=True) while keeping canonical names when human=False.
        self.assertEqual(bot_gateway.nhan_ngan("mcp__pancake-pos__pos_order"), "pos_order")
        self.assertIn("đơn hàng", bot_gateway.nhan_ngan("mcp__pancake-pos__pos_order", human=True).lower())

        # D7: static tone guidelines stay identical across turns (preserving prompt cache).
        blk1 = channel_context.build_channel_block("telegram", {"chat_id": "10", "user_name": "Boss"})
        blk2 = channel_context.build_channel_block("telegram", {"chat_id": "10", "user_name": "Boss"})
        self.assertEqual(blk1, blk2)
        self.assertIn("MEMORY.md", blk1)
        self.assertIn("In summary", blk1)

    async def test_d1_delayed_status_and_trace_modes(self):
        # 1. Fast <3s direct reply under trace="tools", status_delay_s=3.0: NO status bubble, NO trace.
        calls = []

        async def fast_ans(text, meta, progress):
            return {"text": "Xong ngay rồi."}

        bot = TelegramBot("tok", ["10"], fast_ans)
        bot.trace_mode = "tools"
        bot.status_delay_s = 3.0
        async with _mock_client(calls) as client:
            await bot._handle_turn(client, "10", "alo", {"chat_id": "10", "message_id": 11})

        sends = [p for m, p in calls if m == "sendMessage"]
        edits = [p for m, p in calls if m == "editMessageText"]
        self.assertEqual(len(sends), 1)
        self.assertEqual(edits, [])
        self.assertNotIn("đang xử lý", sends[0]["text"].lower())

        # 2. Slow (>delay) tool turn uses human labels mid-turn and keeps concise tool trace at end.
        calls2 = []

        async def tool_ans(text, meta, progress):
            await asyncio.sleep(0.06)
            await progress("⚙ Đang gọi: mcp__pancake-pos__pos_order")
            return {"text": "Đơn #102 đã giao."}

        bot2 = TelegramBot("tok", ["10"], tool_ans)
        bot2.trace_mode = "tools"
        bot2.status_delay_s = 0.02
        async with _mock_client(calls2) as client:
            await bot2._handle_turn(client, "10", "kiểm tra đơn", {"chat_id": "10", "message_id": 12})

        sends2 = [p for m, p in calls2 if m == "sendMessage"]
        edits2 = [p for m, p in calls2 if m == "editMessageText"]
        self.assertEqual(len(sends2), 2)
        self.assertTrue(any("⚙ pos_order" in e["text"] for e in edits2))

    async def test_d2_reactions_and_steer_fallback(self):
        # Live turn receives 👀; mid-turn steer reacts 👌 instead of text bubble.
        gate = asyncio.Event()
        calls = []

        async def slow_ans(text, meta, progress):
            await gate.wait()
            return {"text": "Done"}

        bot = TelegramBot("tok", ["10"], slow_ans)
        bot.trace_mode = "tools"
        bot.status_delay_s = 3.0
        async with _mock_client(calls) as client:
            await bot._dispatch(client, "10", "first msg", {"chat_id": "10", "message_id": 21})
            await asyncio.sleep(0.02)
            await bot._dispatch(client, "10", "second msg", {"chat_id": "10", "message_id": 22})
            gate.set()
            await asyncio.sleep(0.05)

        reactions = [p for m, p in calls if m == "setMessageReaction"]
        sends = [p for m, p in calls if m == "sendMessage"]
        emojis = [r["reaction"][0]["emoji"] for r in reactions]
        self.assertIn("👀", emojis)
        self.assertIn("👌", emojis)
        self.assertFalse(any(p["text"].startswith(("↪", "📥")) for p in sends))

        # When reaction API returns ok=False, mid-turn steer falls back to text bubble.
        gate2 = asyncio.Event()
        calls_fb = []

        async def slow_ans2(text, meta, progress):
            await gate2.wait()
            return {"text": "Done"}

        bot_fb = TelegramBot("tok", ["10"], slow_ans2)
        bot_fb.status_delay_s = 3.0
        async with _mock_client(calls_fb, fail_reaction=True) as client:
            await bot_fb._dispatch(client, "10", "one", {"chat_id": "10", "message_id": 31})
            await asyncio.sleep(0.02)
            await bot_fb._dispatch(client, "10", "two", {"chat_id": "10", "message_id": 32})
            gate2.set()
            await asyncio.sleep(0.05)
        sends_fb = [p for m, p in calls_fb if m == "sendMessage"]
        self.assertTrue(any(p["text"].startswith(("↪", "📥")) for p in sends_fb))

        # Customer bot (giau_trang_thai=True) NEVER sends reactions.
        cust_calls = []

        async def cust_ans(text, meta, progress):
            return {"text": "Dạ bên em còn ạ."}

        bot_cust = TelegramBot("tok", ["10"], cust_ans, giau_trang_thai=True)
        async with _mock_client(cust_calls) as client:
            await bot_cust._handle_turn(client, "10", "hỏi", {"chat_id": "10", "message_id": 41})
        self.assertFalse(any(m == "setMessageReaction" for m, _ in cust_calls))

    async def test_d5_reply_parameters_for_group_and_burst_not_single_dm(self):
        async def ok_ans(text, meta, progress):
            return {"text": "Ok anh."}

        bot = TelegramBot("tok", ["10", "-1009"], ok_ans)
        bot.status_delay_s = 3.0

        calls_dm = []
        async with _mock_client(calls_dm) as client:
            await bot._handle_turn(client, "10", "hi", {"chat_id": "10", "chat_type": "private", "message_id": 51})
        sends_dm = [p for m, p in calls_dm if m == "sendMessage"]
        self.assertNotIn("reply_parameters", sends_dm[-1])

        calls_grp = []
        async with _mock_client(calls_grp) as client:
            await bot._handle_turn(
                client, "-1009", "hi", {"chat_id": "-1009", "chat_type": "supergroup", "message_id": 52}
            )
        sends_grp = [p for m, p in calls_grp if m == "sendMessage"]
        self.assertEqual(sends_grp[-1].get("reply_parameters", {}).get("message_id"), 52)

        calls_burst = []
        async with _mock_client(calls_burst) as client:
            await bot._handle_turn(
                client, "10", "a\nb", {"chat_id": "10", "chat_type": "private", "message_id": 53, "_burst": True}
            )
        sends_burst = [p for m, p in calls_burst if m == "sendMessage"]
        self.assertEqual(sends_burst[-1].get("reply_parameters", {}).get("message_id"), 53)

    async def test_d6_human_error_copy_and_retry_button_executes_retry(self):
        async def quota_err(text, meta, progress):
            return "⚠ Codex HTTP 429 rate limit exceeded: Retry-After quota"

        cmd_calls = []

        async def fake_cmd(cmd, arg, chat, meta):
            cmd_calls.append((cmd, chat))
            if cmd == "retry":
                return {"ask": "re-sent question"}
            return None

        dispatched = []

        async def after_retry_ans(text, meta, progress):
            dispatched.append(text)
            return {"text": "Recovered answer"}

        bot = TelegramBot("tok", ["10"], quota_err, command_fn=fake_cmd)
        bot.status_delay_s = 3.0
        calls = []
        async with _mock_client(calls) as client:
            await bot._handle_turn(client, "10", "check quota", {"chat_id": "10", "message_id": 61})
            sends = [p for m, p in calls if m == "sendMessage"]
            err_msg = sends[-1]
            self.assertIn("hạn mức", err_msg["text"].lower())
            self.assertNotIn("429", err_msg["text"])
            cb_data = err_msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
            self.assertEqual(cb_data, telegram_bot.RETRY_CB)

            # Tap the Retry inline button
            bot.answer_fn = after_retry_ans
            await bot._handle_callback(client, {
                "id": "cq1",
                "from": {"id": 10},
                "data": telegram_bot.RETRY_CB,
                "message": {"message_id": 501, "chat": {"id": 10, "type": "private"}},
            })
            await asyncio.sleep(0.05)

        self.assertEqual(cmd_calls, [("retry", "10")])
        self.assertEqual(dispatched, ["re-sent question"])

    async def test_d8_voice_reply_auto_sends_voice_when_short_and_incoming_voice(self):
        synthesized = []

        async def fake_tts(text):
            synthesized.append(text)
            return b"FAKE-MP3-BYTES"

        async def short_ans(text, meta, progress):
            return {"text": "Sáng mai 8 giờ có lịch họp với team kỹ thuật."}

        bot = TelegramBot("tok", ["10"], short_ans)
        bot.status_delay_s = 3.0
        bot.tts_fn = fake_tts

        # Default voice_reply_mode="off": sends text only, no voice.
        calls_off = []
        async with _mock_client(calls_off) as client:
            await bot._handle_turn(client, "10", "lịch họp?", {"chat_id": "10", "is_voice": True, "message_id": 71})
        self.assertEqual([m for m, _ in calls_off if m == "sendVoice"], [])

        # voice_reply_mode="auto" + incoming voice + short reply: sends text + sendVoice.
        bot.voice_reply_mode = "auto"
        calls_on = []
        async with _mock_client(calls_on) as client:
            await bot._handle_turn(client, "10", "lịch họp?", {"chat_id": "10", "is_voice": True, "message_id": 72})
        self.assertEqual(len([m for m, _ in calls_on if m == "sendVoice"]), 1)
        self.assertEqual(len(synthesized), 1)

        # Reply >= 600 chars skips sendVoice.
        async def long_ans(text, meta, progress):
            return {"text": "Nội dung dài. " * 60}

        bot.answer_fn = long_ans
        calls_long = []
        async with _mock_client(calls_long) as client:
            await bot._handle_turn(client, "10", "báo cáo dài", {"chat_id": "10", "is_voice": True, "message_id": 73})
        self.assertEqual([m for m, _ in calls_long if m == "sendVoice"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
