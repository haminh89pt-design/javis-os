"""Stage F2 and F3 verification: rich Telegram message types, album batching, and inline ASK/CARD buttons."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-f23-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
BRAIN_DIR = TEMP_ROOT / "brains" / "BrainF"
STATE_DIR = TEMP_ROOT / "state"
HOME_DIR = TEMP_ROOT / "home"
for d in (BRAIN_DIR, STATE_DIR, HOME_DIR):
    d.mkdir(parents=True, exist_ok=True)

os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)
os.environ["HOME"] = str(HOME_DIR)
os.environ["USERPROFILE"] = str(HOME_DIR)
(STATE_DIR / "mcp_servers.json").write_text(
    json.dumps({"version": 2, "connections": []}),
    encoding="utf-8",
)

sys.path.insert(0, str(ROOT / "server"))

import channel_context  # noqa: E402
import main  # noqa: E402
import telegram_bot  # noqa: E402


class _FakeHttpClient:
    def __init__(self, file_bytes: bytes = b"PDF-DATA"):
        self.calls = []
        self.file_bytes = file_bytes

    async def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))

        class _GetResp:
            def __init__(self, content: bytes):
                self.status_code = 200
                self.content = content

            def json(self):
                return {"ok": True, "result": {"file_path": "files/sample.bin"}}

            def raise_for_status(self):
                return None

        return _GetResp(self.file_bytes)

    async def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        method = url.rsplit("/", 1)[-1]

        class _PostResp:
            def __init__(self, m: str):
                self.status_code = 200
                self.m = m

            def json(self):
                if self.m == "sendMessage":
                    return {"ok": True, "result": {"message_id": 77}}
                return {"ok": True, "result": True}

        return _PostResp(method)


class TelegramMediaAndCardsTest(unittest.TestCase):
    def test_f2_forward_origin_and_special_message_types(self):
        dispatched = []

        async def _answer(text, meta=None, progress=None):
            dispatched.append((text, meta))
            return {"text": "ok", "files": []}

        bot = telegram_bot.TelegramBot(
            "123:TEST",
            "100",
            _answer,
            download_dir=str(TEMP_ROOT / "inbox"),
        )
        bot.trace_mode = "off"
        client = _FakeHttpClient()

        async def _run():
            # Forwarded text message (Bot API 7 forward_origin user).
            await bot._handle_update(
                client,
                {
                    "update_id": 1,
                    "message": {
                        "message_id": 10,
                        "chat": {"id": 100, "type": "private"},
                        "from": {"id": 100, "first_name": "An"},
                        "forward_origin": {
                            "type": "user",
                            "sender_user": {"first_name": "Binh", "last_name": "Tran"},
                        },
                        "text": "Check this supplier quote",
                    },
                },
            )
            # Wait briefly for spawned background tasks from _chay_luot.
            await asyncio.sleep(0.05)

            # Location message.
            await bot._handle_update(
                client,
                {
                    "update_id": 2,
                    "message": {
                        "message_id": 11,
                        "chat": {"id": 100, "type": "private"},
                        "from": {"id": 100},
                        "location": {"latitude": 21.0285, "longitude": 105.8542},
                    },
                },
            )
            await asyncio.sleep(0.05)

            # Contact, poll, sticker, animation messages.
            for idx, extra in enumerate([
                {"contact": {"first_name": "Hoa", "phone_number": "0909123456"}},
                {"poll": {"question": "Lunch?", "type": "regular", "options": [{"text": "Pho"}, {"text": "Com"}]}},
                {"sticker": {"emoji": "🔥", "set_name": "HotPack"}},
                {"animation": {"file_id": "gif1", "file_name": "wave.gif", "duration": 2}, "caption": "Check GIF"},
            ], start=12):
                m = {"message_id": idx, "chat": {"id": 100, "type": "private"}, "from": {"id": 100}, **extra}
                await bot._handle_update(client, {"update_id": idx, "message": m})
                await asyncio.sleep(0.05)

        asyncio.run(_run())
        texts = [t for t, _ in dispatched]
        self.assertEqual(len(texts), 6)
        self.assertIn("[Chuyển tiếp từ Binh Tran]", texts[0])
        self.assertIn("21.0285, 105.8542", texts[1])
        self.assertIn("0909123456", texts[2])
        self.assertIn("Pho", texts[3])
        self.assertIn("sticker", texts[4].lower())
        self.assertIn("GIF", texts[5])

        # Forwarded & reply_to metadata rendered into channel context prompt.
        blk = channel_context.build_channel_block(
            "telegram",
            {"chat_id": "100", "forwarded_from": "Binh Tran", "reply_to_text": "Original quote"},
            brain_root=str(BRAIN_DIR),
        )
        self.assertIn("Binh Tran", blk)
        self.assertIn("Original quote", blk)

    def test_f2_reply_to_non_image_document_and_album_batching(self):
        dispatched = []

        async def _answer(text, meta=None, progress=None):
            dispatched.append((text, meta))
            return {"text": "done", "files": []}

        bot = telegram_bot.TelegramBot(
            "123:TEST",
            "100",
            _answer,
            download_dir=str(TEMP_ROOT / "album_inbox"),
        )
        bot.trace_mode = "off"
        bot.album_wait_s = 0.04
        client = _FakeHttpClient(file_bytes=b"FAKE-BYTES")

        async def _run():
            # 1) Album with 3 rapid photos sharing media_group_id -> must merge into 1 turn.
            for mid, cap in ((20, "Compare these 3 receipts"), (21, ""), (22, "")):
                await bot._handle_update(
                    client,
                    {
                        "update_id": mid,
                        "message": {
                            "message_id": mid,
                            "chat": {"id": 100, "type": "private"},
                            "from": {"id": 100},
                            "media_group_id": "alb-777",
                            "photo": [{"file_id": f"ph-{mid}", "file_size": 120}],
                            **({"caption": cap} if cap else {}),
                        },
                    },
                )
            await asyncio.sleep(0.15)
            self.assertEqual(len(dispatched), 1, f"expected 1 merged album turn, got {dispatched}")
            alb_text, alb_meta = dispatched[0]
            self.assertIn("Album 3", alb_text)
            self.assertIn("Compare these 3 receipts", alb_text)
            self.assertEqual(alb_meta.get("media_group_count"), 3)

            # 2) Replying to a non-image document (.pdf) downloads it while _anh_cua_tin_duoc_tra_loi stays None.
            msg_rep_pdf = {
                "message_id": 30,
                "chat": {"id": 100, "type": "private"},
                "from": {"id": 100},
                "text": "Summarize this PDF",
                "reply_to_message": {
                    "message_id": 29,
                    "document": {"file_id": "pdf-1", "file_name": "report.pdf", "mime_type": "application/pdf", "file_size": 50},
                },
            }
            self.assertIsNone(bot._anh_cua_tin_duoc_tra_loi(msg_rep_pdf))
            await bot._handle_update(client, {"update_id": 30, "message": msg_rep_pdf})
            await asyncio.sleep(0.08)
            self.assertEqual(len(dispatched), 2)
            self.assertIn("Summarize this PDF", dispatched[1][0])
            self.assertIn("report", dispatched[1][0])

        asyncio.run(_run())

    def test_f3_ask_and_card_buttons_rendered_and_clickable(self):
        raw_ask = (
            'Before choosing:\n'
            '<!-- JAVIS_ASK: {"question":"Choose branch?","options":[{"label":"Ho Chi Minh"},{"label":"Ha Noi"}]} -->'
        )
        raw_card_btn = (
            'Ready:\n'
            '<!-- JAVIS_CARD: {"type":"buttons","title":"Confirm action","buttons":[{"label":"Approve"},{"label":"Skip"}]} -->'
        )
        clean_a, btns_a = channel_context.extract_telegram_controls(raw_ask)
        self.assertNotIn("JAVIS_ASK", clean_a)
        self.assertIn("Choose branch?", clean_a)
        self.assertEqual([b["label"] for b in btns_a], ["Ho Chi Minh", "Ha Noi"])

        clean_c, btns_c = channel_context.extract_telegram_controls(raw_card_btn)
        self.assertNotIn("JAVIS_CARD", clean_c)
        self.assertEqual([b["label"] for b in btns_c], ["Approve", "Skip"])

        # _tg_finish_turn returns reply_markup for owner and strips markup for customer bots.
        main._TG_ASK_MAP.clear()
        sess = {"key": "100", "sent": set()}
        res_owner = main._tg_finish_turn(
            raw_ask, brain=str(BRAIN_DIR), written=[], t0=1e12, sess=sess, loi=[], bot_full=False
        )
        self.assertIsInstance(res_owner, dict)
        self.assertIn("reply_markup", res_owner)
        kb = res_owner["reply_markup"]["inline_keyboard"]
        self.assertEqual(kb[0][0]["text"], "Ho Chi Minh")
        cb_data = kb[0][0]["callback_data"]
        self.assertTrue(cb_data.startswith("ask:"))

        res_cust = main._tg_finish_turn(
            raw_ask, brain=str(BRAIN_DIR), written=[], t0=1e12, sess=sess, loi=[], bot_full=True
        )
        self.assertNotIn("reply_markup", res_cust)

        # Clicking the ask button dispatches the selected answer through TelegramBot._handle_callback.
        dispatched = []

        async def _answer(text, meta=None, progress=None):
            dispatched.append(text)
            return {"text": "Got your choice", "files": []}

        bot = telegram_bot.TelegramBot(
            "123:TEST",
            "100",
            _answer,
            callback_fn=main._tg_callback,
            owner_user_ids="100",
        )
        bot.trace_mode = "off"
        client = _FakeHttpClient()

        async def _click():
            await bot._handle_callback(
                client,
                {
                    "id": "cq-ask-1",
                    "from": {"id": 100},
                    "message": {"message_id": 50, "chat": {"id": 100, "type": "private"}},
                    "data": cb_data,
                },
            )
            await asyncio.sleep(0.05)

        asyncio.run(_click())
        self.assertEqual(dispatched, ["Ho Chi Minh"])


if __name__ == "__main__":
    unittest.main()
