"""Telegram human texting (2026-11-24): chatty answers go out as a few short bubbles with typing pauses,
pure small talk can be answered with a reaction, and every model gets the human texting style."""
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


if __name__ == "__main__":
    unittest.main()
