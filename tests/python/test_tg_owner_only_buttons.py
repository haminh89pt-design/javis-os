"""Stage E5 verification: owner-only guard for Telegram group buttons and control commands."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-e5-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(TEMP_ROOT / "state")
os.environ["HOME"] = str(TEMP_ROOT / "home")
os.environ["USERPROFILE"] = str(TEMP_ROOT / "home")
(TEMP_ROOT / "brains" / "BrainE5").mkdir(parents=True, exist_ok=True)
(TEMP_ROOT / "state").mkdir(parents=True, exist_ok=True)
(TEMP_ROOT / "home").mkdir(parents=True, exist_ok=True)
(TEMP_ROOT / "state" / "mcp_servers.json").write_text(
    json.dumps({"connections": [], "servers": []}),
    encoding="utf-8",
)

sys.path.insert(0, str(ROOT / "server"))

import main  # noqa: E402
import telegram_bot  # noqa: E402


class _FakeClient:
    def __init__(self):
        self.calls = []

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))

        class _Resp:
            status_code = 200

            def json(self):
                return {"ok": True, "result": {}}

        return _Resp()


class OwnerOnlyButtonsTest(unittest.TestCase):
    def test_group_stranger_and_missing_from_denied_with_audit(self):
        audit_path = TEMP_ROOT / "state" / "tg_control_audit.jsonl"
        if audit_path.exists():
            audit_path.unlink()

        called = []

        async def _cb(data, chat=None):
            called.append((data, chat))
            return {"text": "ok", "alert": "done"}

        bot = telegram_bot.TelegramBot(
            "123:TEST",
            "-100123,999,888",
            lambda *a, **k: None,
            callback_fn=_cb,
            owner_user_ids="999",
        )
        bot.state_dir = TEMP_ROOT / "state"
        client = _FakeClient()

        blocked_actions = [
            "tk:approve:t1",
            "tk:cancel:t1",
            "lp:toggle:daily",
            "wf:report",
            "cn:c:github",
            "pl:t:web-search",
            "sg:trace",
            "cf:ok:deadbeef",
        ]

        async def _run():
            for act in blocked_actions:
                await bot._handle_callback(
                    client,
                    {
                        "id": f"cq-{act}",
                        "from": {"id": 888},
                        "message": {"message_id": 10, "chat": {"id": -100123, "type": "supergroup"}},
                        "data": act,
                    },
                )
            # Missing 'from' in group must also be denied.
            await bot._handle_callback(
                client,
                {
                    "id": "cq-nofrom",
                    "message": {"message_id": 11, "chat": {"id": -100123, "type": "group"}},
                    "data": "tk:approve:t1",
                },
            )
            # Non-owner allowed in DM chat list must still be blocked when explicit owner_user_ids is set.
            await bot._handle_callback(
                client,
                {
                    "id": "cq-dm-stranger",
                    "from": {"id": 888},
                    "message": {"message_id": 12, "chat": {"id": 888, "type": "private"}},
                    "data": "pl:t:web-search",
                },
            )
            # Real owner in group is allowed.
            await bot._handle_callback(
                client,
                {
                    "id": "cq-owner",
                    "from": {"id": 999},
                    "message": {"message_id": 13, "chat": {"id": -100123, "type": "supergroup"}},
                    "data": "pl:t:web-search",
                },
            )

        asyncio.run(_run())
        self.assertEqual(called, [("pl:t:web-search", "-100123")])
        self.assertTrue(audit_path.is_file(), "denied callbacks should be audited")
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(records), len(blocked_actions) + 2)
        self.assertTrue(all(r.get("result") == "denied" for r in records))

    def test_group_stranger_control_command_denied(self):
        async def _run():
            res_stranger = await main._tg_command(
                "restart",
                "",
                chat="-100123",
                meta={"platform": "telegram", "chat_type": "supergroup", "user_id": "888"},
            )
            self.assertIn("reply", res_stranger)
            self.assertNotIn("reply_markup", res_stranger)

        orig_ids = main._TG_BOT
        main._TG_BOT = telegram_bot.TelegramBot("123:TEST", "-100123,999", lambda *a: None, owner_user_ids="999")
        try:
            asyncio.run(_run())
        finally:
            main._TG_BOT = orig_ids


if __name__ == "__main__":
    unittest.main()
