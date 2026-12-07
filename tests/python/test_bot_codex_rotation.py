"""Chatbot Codex threads rotate once they grow (11/11/2026, Sunny tuition bot).

    python tests/run.py bot_codex_rotation

The bot's Codex thread lives in RAM until the server restarts and never went through the
dashboard's rotation. One thread ran all day: Codex reported up to 7.45 million input tokens and
each turn slowed from 22-55 s to 80-183 s while the tools took about 1 s.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import unittest

import compaction


class BotRotationTests(unittest.TestCase):
    def test_rotates_only_past_threshold_and_after_enough_turns(self):
        limit = compaction.BOT_CODEX_THREAD_MAX_TOKENS
        self.assertFalse(compaction.nen_mach_bot(limit, 10))
        self.assertTrue(compaction.nen_mach_bot(limit + 1, compaction.BOT_ROTATE_MIN_TURNS))
        self.assertFalse(compaction.nen_mach_bot(limit + 1, compaction.BOT_ROTATE_MIN_TURNS - 1))
        self.assertTrue(compaction.nen_mach_bot(7_450_000, 30))

    def test_junk_never_rotates(self):
        for tokens, turns in ((None, 5), ("x", 5), (-1, 5), (3_000_000, None), (3_000_000, "x")):
            self.assertFalse(compaction.nen_mach_bot(tokens, turns), (tokens, turns))

    def test_bot_bootstrap_is_small(self):
        raw = [{"role": "user", "content": "x" * 5000}, {"role": "assistant", "content": "y" * 5000}] * 40
        prompt = compaction.bootstrap_prompt(raw, "câu hiện tại", max_chars=compaction.BOT_BOOTSTRAP_MAX_CHARS)
        self.assertLess(len(prompt), compaction.BOT_BOOTSTRAP_MAX_CHARS + 2000)
        self.assertIn("câu hiện tại", prompt)

    def test_bot_path_is_wired(self):
        src = (SERVER / "main.py").read_text(encoding="utf-8")
        self.assertIn("compaction.nen_mach_bot(", src)
        self.assertIn("ccli._bot_last_in = int(ev.get(\"tokens_in\") or 0)", src)
        self.assertIn("max_chars=_fresh_max", src)


if __name__ == "__main__":
    unittest.main()
