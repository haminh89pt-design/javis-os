"""Telegram human texting (2026-11-24): chatty answers go out as a few short bubbles with typing pauses,\npure small talk can be answered with a reaction, and every model gets the human texting style."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import telegram_bot
from telegram_bot import (
    TelegramBot,
    bubble_typing_delay,
    human_split_enabled,
    reaction_only_emoji,
    split_human_bubbles,
)


class SplitHumanBubblesTests(unittest.TestCase):
    def test_two_short_paragraphs_become_two_bubbles(self):
        self.assertEqual(split_human_bubbles("Chào anh.\n\nEm đây."), ["Chào anh.", "Em đây."])

    def test_extra_paragraphs_join_the_last_bubble(self):
        text = "Một.\n\nHai.\n\nBa.\n\nBốn.\n\nNăm."
        self.assertEqual(split_human_bubbles(text), ["Một.", "Hai.", "Ba.\n\nBốn.\n\nNăm."])

    def test_single_paragraph_stays_one(self):
        self.assertEqual(split_human_bubbles("Dạ em nghe."), ["Dạ em nghe."])

    def test_structured_answers_stay_one_message(self):
        cases = [
            "Doanh thu:\n\n- Hôm nay 2tr\n- Hôm qua 3tr",
            "Việc cần làm:\n\n1. Gọi khách\n2. Gửi báo giá",
            "### Báo cáo\n\nTuần này tăng 10%.",
            "Đây là code:\n\n```\nprint(1)\n\nprint(2)\n```",
            "Bảng:\n\n| a | b |\n|---|---|",
            "Đoạn một khá dài.\n\n" + "x" * 700,
        ]
        for text in cases:
            with self.subTest(text=text[:20]):
                self.assertEqual(split_human_bubbles(text), [text])

    def test_numbered_line_with_paren_stays_one(self):
        text = "Có hai ý.\n\n1) Gọi khách."
        self.assertEqual(split_human_bubbles(text), [text])


class TypingDelayTests(unittest.TestCase):
    def test_short_text_gets_the_floor(self):
        self.assertEqual(bubble_typing_delay("hi"), 0.8)

    def test_long_text_gets_the_ceiling(self):
        self.assertEqual(bubble_typing_delay("x" * 1000), 2.5)


class ReactionOnlyEmojiTests(unittest.TestCase):
    def test_heart_with_variation_selector_maps_to_reaction(self):
        self.assertEqual(reaction_only_emoji("❤️"), "❤")

    def test_plain_thumbs_up(self):
        self.assertEqual(reaction_only_emoji(" 👍 "), "👍")

    def test_emoji_with_words_is_not_reaction_only(self):
        self.assertIsNone(reaction_only_emoji("👍 ok"))

    def test_unsupported_emoji_is_not_reaction_only(self):
        self.assertIsNone(reaction_only_emoji("🦄"))


class SplitToggleTests(unittest.TestCase):
    def test_default_on(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("JAVIS_TG_HUMAN_SPLIT", None)
            self.assertTrue(human_split_enabled())

    def test_env_off(self):
        with patch.dict(os.environ, {"JAVIS_TG_HUMAN_SPLIT": "0"}):
            self.assertFalse(human_split_enabled())


def _mock_client(calls, *, reaction_ok=True):
    mid = 100

    def handler(request):
        nonlocal mid
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        calls.append((method, payload))
        if method == "sendMessage":
            mid += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": mid}})
        if method == "setMessageReaction" and not reaction_ok:
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: REACTION_INVALID"})
        return httpx.Response(200, json={"ok": True, "result": True})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _bot(answer, **kw):
    bot = TelegramBot("tok", ["7"], None, **kw)
    pauses = []

    async def answer_fn(text, meta, progress):
        return answer

    async def pause(secs):
        pauses.append(secs)

    bot.answer_fn = answer_fn
    bot._pause = pause
    return bot, pauses


def _texts(calls, method="sendMessage"):
    return [p.get("text", "") for m, p in calls if m == method]


CHATTY_OWNER = "Chào anh.\n\nEm đây."


class BubbleDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ.pop("JAVIS_TG_HUMAN_SPLIT", None)

    async def test_owner_chatty_answer_goes_out_as_bubbles_with_typing(self):
        calls = []
        bot, pauses = _bot({"text": CHATTY_OWNER})
        async with _mock_client(calls) as client:
            await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 1})
        sends = _texts(calls)
        self.assertTrue(any("Chào anh." in t for t in sends))
        self.assertTrue(any("Em đây." in t and "Chào anh." not in t for t in sends))
        self.assertFalse(any("Chào anh." in t for t in _texts(calls, "editMessageText")))
        i_first = next(i for i, (m, p) in enumerate(calls) if m == "sendMessage" and "Chào anh." in p.get("text", ""))
        i_second = next(i for i, (m, p) in enumerate(calls) if m == "sendMessage" and "Em đây." in p.get("text", ""))
        self.assertLess(i_first, i_second)
        self.assertIn("sendChatAction", [m for m, _ in calls[i_first + 1:i_second]])
        self.assertEqual(len(pauses), 1)
        self.assertLessEqual(sum(pauses), telegram_bot.BUBBLE_DELAY_TOTAL_S)

    async def test_buttons_ride_on_the_last_bubble(self):
        calls = []
        kb = {"inline_keyboard": [[{"text": "OK", "callback_data": "x"}]]}
        bot, _ = _bot({"text": "Một.\n\nHai.", "reply_markup": kb})
        async with _mock_client(calls) as client:
            await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 1})
        first = next(p for m, p in calls if m == "sendMessage" and p.get("text", "").startswith("Một"))
        last = next(p for m, p in calls if m == "sendMessage" and p.get("text", "").startswith("Hai"))
        self.assertNotIn("reply_markup", first)
        self.assertIn("reply_markup", last)

    async def test_group_quote_only_on_first_bubble_in_human_mode(self):
        calls = []
        bot, _ = _bot({"text": "Dạ có ạ.\n\nAnh chị ghé nhé."}, giau_trang_thai=True)
        meta = {"chat_id": "7", "message_id": 5, "chat_type": "group"}
        async with _mock_client(calls) as client:
            await bot._handle_turn(client, "7", "còn hàng không", meta)
        sends = [p for m, p in calls if m == "sendMessage"]
        self.assertEqual(len(sends), 2)
        self.assertIn("reply_parameters", sends[0])
        self.assertNotIn("reply_parameters", sends[1])

    async def test_env_off_sends_one_message(self):
        calls = []
        bot, pauses = _bot({"text": "Dạ có ạ.\n\nAnh chị ghé nhé."}, giau_trang_thai=True)
        with patch.dict(os.environ, {"JAVIS_TG_HUMAN_SPLIT": "off"}):
            async with _mock_client(calls) as client:
                await bot._handle_turn(client, "7", "hi", {"chat_id": "7", "message_id": 5})
        self.assertEqual(len(_texts(calls)), 1)
        self.assertEqual(pauses, [])

    async def test_list_answer_stays_one_message(self):
        calls = []
        bot, _ = _bot({"text": "Việc hôm nay:\n\n- Gọi khách\n- Gửi báo giá"}, giau_trang_thai=True)
        async with _mock_client(calls) as client:
            await bot._handle_turn(client, "7", "việc", {"chat_id": "7", "message_id": 5})
        self.assertEqual(len(_texts(calls)), 1)


class ReactionAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, answer, *, reaction_ok=True, message_id=9, **kw):
        calls = []
        bot, _ = _bot(answer, **kw)
        meta = {"chat_id": "7"}
        if message_id:
            meta["message_id"] = message_id
        async with _mock_client(calls, reaction_ok=reaction_ok) as client:
            await bot._handle_turn(client, "7", "cảm ơn em", meta)
        return calls

    def _hearts(self, calls):
        return [p for m, p in calls if m == "setMessageReaction"
                and p["reaction"][0]["emoji"] == "❤"]

    async def test_owner_heart_answer_becomes_a_reaction(self):
        calls = await self._run({"text": "❤️"})
        self.assertEqual(len(self._hearts(calls)), 1)
        self.assertFalse(any("❤" in t for t in _texts(calls) + _texts(calls, "editMessageText")))

    async def test_human_mode_heart_answer_becomes_a_reaction(self):
        calls = await self._run({"text": "❤️"}, giau_trang_thai=True)
        self.assertEqual(len(self._hearts(calls)), 1)
        self.assertEqual(_texts(calls), [])

    async def test_rejected_reaction_falls_back_to_text(self):
        calls = await self._run({"text": "❤️"}, reaction_ok=False, giau_trang_thai=True)
        self.assertTrue(any("❤" in t for t in _texts(calls)))

    async def test_no_message_id_sends_emoji_as_text(self):
        calls = await self._run({"text": "❤️"}, message_id=None, giau_trang_thai=True)
        self.assertTrue(any("❤" in t for t in _texts(calls)))


class HumanStylePromptTests(unittest.TestCase):
    def test_every_model_on_telegram_gets_the_style(self):
        import channel_context
        self.assertTrue(channel_context.wants_human_style("telegram"))
        self.assertFalse(channel_context.wants_human_style("dashboard"))

    def test_style_asks_for_short_paragraphs_and_allows_a_lone_emoji(self):
        import channel_context
        style = "\n".join(channel_context.HUMAN_TEXTING_STYLE)
        self.assertIn("own short paragraph", style)
        self.assertIn("single emoji", style)
        self.assertNotIn("—", style)

    def test_main_no_longer_gates_the_style_by_provider(self):
        src = (Path(SERVER) / "main.py").read_text(encoding="utf-8")
        self.assertFalse("_TG_HUMAN_STYLE_PROVIDERS" in src)


if __name__ == "__main__":
    unittest.main()
