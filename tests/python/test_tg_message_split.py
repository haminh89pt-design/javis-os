"""Stage D3 verification: smart Telegram message splitting and .md fallback past 4 bubbles."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import httpx  # noqa: E402
import telegram_bot  # noqa: E402
from telegram_bot import TelegramBot  # noqa: E402


class SmartSplitTests(unittest.TestCase):
    def test_long_code_fence_closes_and_reopens_cleanly(self):
        code_lines = [f"line_{i} = {i} * 2  # keep computation clear" for i in range(180)]
        msg = "Header overview:\n\n```python\n" + "\n".join(code_lines) + "\n```\n\nTrailing summary."
        chunks = telegram_bot.smart_split_message(msg, max_len=1200)
        self.assertGreaterEqual(len(chunks), 3)
        for idx, ch in enumerate(chunks):
            self.assertLessEqual(len(ch), 1200, f"chunk {idx} exceeded max_len")
            # Every chunk must have even (balanced) backtick fence count and valid HTML conversion.
            self.assertEqual(ch.count("```") % 2, 0, f"unclosed fence in chunk {idx}: {ch!r}")
            rendered = telegram_bot.md_to_tg_html(ch)
            self.assertTrue(telegram_bot._validate_tg_html(rendered))
        self.assertIn("```python", chunks[1])
        self.assertIn("Trailing summary.", chunks[-1])

    def test_long_bullet_list_splits_on_line_boundaries(self):
        items = [f"- Order #{1000 + i}: status verified for warehouse slot B{i}." for i in range(80)]
        msg = "\n".join(items)
        chunks = telegram_bot.smart_split_message(msg, max_len=900)
        self.assertGreaterEqual(len(chunks), 4)
        for ch in chunks[:-1]:
            # No line should be chopped mid-word or mid-sentence.
            self.assertTrue(ch.endswith("."), f"split broke inside line: {ch[-40:]!r}")
            self.assertLessEqual(len(ch), 900)

    def test_single_unpunctuated_paragraph_splits_at_word_spaces(self):
        words = [f"token{i}" for i in range(400)]
        msg = " ".join(words)
        chunks = telegram_bot.smart_split_message(msg, max_len=500)
        self.assertGreaterEqual(len(chunks), 4)
        reconstructed = " ".join(chunks)
        self.assertEqual(reconstructed.split(), words)
        for ch in chunks:
            self.assertLessEqual(len(ch), 500)


class OverFourChunksDocumentTests(unittest.IsolatedAsyncioTestCase):
    async def test_over_four_chunks_attaches_full_markdown_file(self):
        long_paragraphs = [f"Paragraph {i}: " + ("detail item text " * 25) for i in range(42)]
        full_reply = "\n\n".join(long_paragraphs)
        self.assertGreater(len(telegram_bot.smart_split_message(full_reply, 3500)), 4)

        calls = []

        def handler(request):
            method = request.url.path.rsplit("/", 1)[-1]
            if method == "sendMessage":
                payload = json.loads(request.content.decode("utf-8"))
                calls.append((method, payload))
                return httpx.Response(200, json={"ok": True, "result": {"message_id": len(calls)}})
            calls.append((method, {"multipart": True, "size": len(request.content)}))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(calls)}})

        bot = TelegramBot("tok", ["7"], None)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            fb = await bot._send(client, "7", full_reply, important=True)

        self.assertFalse(fb)
        sends = [p for m, p in calls if m == "sendMessage"]
        docs = [p for m, p in calls if m == "sendDocument"]
        self.assertEqual(len(sends), 1)
        self.assertEqual(len(docs), 1)
        self.assertIn(".md", sends[0]["text"])
        self.assertGreater(docs[0]["size"], len(full_reply))


if __name__ == "__main__":
    unittest.main(verbosity=2)
