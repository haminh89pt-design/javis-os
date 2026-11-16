"""Verification for streamlined Telegram Control Panel (/menu), pruned commands, and unified views."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-menu-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
BRAIN_DIR = TEMP_ROOT / "brains" / "BrainMenu"
OTHER_BRAIN = TEMP_ROOT / "brains" / "BrainOther"
STATE_DIR = TEMP_ROOT / "state"
HOME_DIR = TEMP_ROOT / "home"
for d in (BRAIN_DIR, OTHER_BRAIN, STATE_DIR, HOME_DIR):
    d.mkdir(parents=True, exist_ok=True)
(BRAIN_DIR / "agents").mkdir(exist_ok=True)
(BRAIN_DIR / "agents" / "writer.md").write_text("---\nname: Người Viết\n---\nViết bài.\n", encoding="utf-8")

os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)
os.environ["HOME"] = str(HOME_DIR)
os.environ["USERPROFILE"] = str(HOME_DIR)
(STATE_DIR / "mcp_servers.json").write_text(json.dumps({"connections": [], "servers": []}), encoding="utf-8")

sys.path.insert(0, str(ROOT / "server"))

import main  # noqa: E402
import telegram_bot  # noqa: E402
import telegram_control  # noqa: E402
import telegram_menu  # noqa: E402


def _all_buttons(markup: dict | None) -> list[dict]:
    return [btn for row in (markup or {}).get("inline_keyboard", []) for btn in row]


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


class TelegramMenuPanelTest(unittest.TestCase):
    def setUp(self):
        main._TG_SESS["100"] = {"brain": str(BRAIN_DIR), "last": None}
        main._TG_SESS["200"] = {"brain": str(BRAIN_DIR), "last": None}
        main._TG_PENDING_CONFIRM.clear()
        main._TG_AGENT_MAP.clear()
        telegram_control.set_pin("100", str(BRAIN_DIR))
        telegram_menu._REFS.clear()

    def test_command_menu_and_help_streamlined(self):
        cmds = {c["command"] for c in telegram_bot.BOT_COMMANDS}
        self.assertEqual(
            cmds,
            {"menu", "tabs", "work", "tasks", "model", "brain", "stop", "reset", "restart"},
        )
        for moved_to_menu in ("loops", "agent", "files", "status", "cli", "or", "agents", "reminders", "doctor", "latency", "logs", "inbox", "plugins", "projects"):
            self.assertNotIn(moved_to_menu, cmds)
        for item in telegram_bot.BOT_COMMANDS:
            self.assertRegex(item["command"], r"^[a-z0-9_]{1,32}$")

        async def _run():
            help_txt = await main._tg_help_text(str(BRAIN_DIR))
            for expected in ("/menu", "/tabs", "/work", "/tasks", "/loops", "/model", "/agent", "/restart"):
                self.assertIn(expected, help_txt)
            self.assertNotIn("/cli", help_txt)
            self.assertNotIn("/or ", help_txt)
            self.assertLessEqual(len(help_txt.splitlines()), 16)

            res_help = await main._tg_owner_command("help", "", chat="100")
            self.assertIn("/agent", res_help["reply"])
            self.assertEqual(
                res_help["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
                "mn:home",
            )

            res_menu = await main._tg_owner_command("menu", "", chat="100")
            self.assertIn("Bảng điều khiển Javis", res_menu["reply"])
            cbs = {b["callback_data"] for b in _all_buttons(res_menu["reply_markup"])}
            self.assertTrue({
                "mn:go:main:tabs", "mn:go:main:work", "mn:go:main:tasks", "mn:go:main:loops",
                "mn:go:main:model", "mn:go:main:brain", "mn:go:main:agent", "mn:go:main:files",
                "mn:go:main:status", "mn:cat:sys", "mn:close",
            }.issubset(cbs))
            self.assertFalse({"mn:cat:chat", "mn:cat:work", "mn:cat:files"} & cbs)

            res_start = await main._tg_command("start", "", chat="100")
            self.assertEqual(
                {b["callback_data"] for b in _all_buttons(res_start["reply_markup"])},
                cbs,
            )

            res_alias = await main._tg_command("menu", "he-thong", chat="100")
            self.assertIn("Hệ thống", res_alias["reply"])

        asyncio.run(_run())

    def test_navigation_and_64_byte_limit_and_unified_views(self):
        async def _run():
            sys_page = await main._tg_callback("mn:cat:sys", chat="100")
            self.assertIn("Hệ thống", sys_page["text"])
            sys_btns = _all_buttons(sys_page["reply_markup"])
            sys_cbs = {b["callback_data"] for b in sys_btns}
            self.assertTrue({
                "mn:go:sys:connections", "mn:go:sys:settings", "mn:go:sys:stop",
                "mn:go:sys:reset_ask", "mn:go:sys:restart", "mn:home", "mn:close",
            }.issubset(sys_cbs))
            self.assertFalse({"mn:go:sys:latency", "mn:go:sys:logs", "mn:go:sys:inbox", "mn:go:sys:plugins"} & sys_cbs)
            for b in sys_btns:
                self.assertLessEqual(len(b["callback_data"].encode("utf-8")), 64)

            for cb, expected_nav in (
                ("mn:go:main:tabs", ["mn:home"]),
                ("mn:go:main:tasks", ["mn:home"]),
                ("mn:go:main:loops", ["mn:home"]),
                ("mn:go:main:files", ["mn:home"]),
                ("mn:go:main:status", ["mn:home"]),
                ("mn:go:sys:settings", ["mn:cat:sys", "mn:home"]),
                ("mn:go:sys:connections", ["mn:cat:sys", "mn:home"]),
            ):
                out = await main._tg_callback(cb, chat="100")
                self.assertIn("text", out)
                last_row = out["reply_markup"]["inline_keyboard"][-1]
                self.assertEqual([b["callback_data"] for b in last_row], expected_nav)

            # /tasks supports 1-tap toggle between current brain and all brains.
            t_cur = await main._tg_command("tasks", "", chat="100")
            self.assertTrue(any(b["callback_data"] == "tk:all" for b in _all_buttons(t_cur["reply_markup"])))
            t_all = await main._tg_callback("tk:all", chat="100")
            self.assertIn("toàn bộ các brain", t_all["text"])
            self.assertTrue(any(b["callback_data"] == "tk:cur" for b in _all_buttons(t_all["reply_markup"])))

            # /loops unifies reminders with pause/run/cancel controls.
            sample_rem = {"id": "rem-uni", "label": "Báo cáo sáng", "status": "pending", "due_human": "08:00"}
            with mock.patch.object(main.reminders_feature, "live_views", return_value=[sample_rem]), \
                 mock.patch.object(main.reminders_feature, "cancel", return_value=True) as m_cancel:
                loops_res = await main._tg_command("loops", "", chat="100")
                loop_cbs = {b["callback_data"] for b in _all_buttons(loops_res["reply_markup"])}
                self.assertTrue({"rm:pause:rem-uni", "rm:run:rem-uni", "rm:cancel:rem-uni"}.issubset(loop_cbs))
                await main._tg_callback("rm:cancel:rem-uni", chat="100")
                m_cancel.assert_called_once_with(str(BRAIN_DIR), "rem-uni")

            # Legacy /cli and /or no longer hijack model routing as control commands.
            self.assertNotIn("cli", main._TG_CONTROL_CMDS)
            self.assertNotIn("or", main._TG_CONTROL_CMDS)

            closed = await main._tg_callback("mn:close", chat="100")
            self.assertEqual(closed["reply_markup"], {"inline_keyboard": []})

        asyncio.run(_run())

    def test_agent_picker_scoped_and_reset_confirm(self):
        async def _run():
            with mock.patch.object(main.cfgmod, "read_settings", return_value={"telegram": {"chat_id": "100"}}):
                ag_page = await main._tg_callback("mn:go:main:agent", chat="100")
                ag_btns = [b for b in _all_buttons(ag_page["reply_markup"]) if b["callback_data"].startswith("mn:ag:") and b["callback_data"] != "mn:ag:off"]
                self.assertEqual(len(ag_btns), 1)
                tok_cb = ag_btns[0]["callback_data"]

                # /agent and /agents return the unified list + inline buttons.
                res_agents = await main._tg_owner_command("agents", "", chat="100")
                self.assertIn("Người Viết", res_agents["reply"])
                self.assertTrue(any(b["callback_data"].startswith("mn:ag:") for b in _all_buttons(res_agents.get("reply_markup"))))

                # Another chat cannot hijack the scoped agent token.
                other = await main._tg_callback(tok_cb, chat="200")
                self.assertTrue(other.get("alert"))
                self.assertNotIn("100", main._TG_AGENT_MAP)

                # Different brain in same chat cannot reuse the token.
                main._TG_SESS["100"]["brain"] = str(OTHER_BRAIN)
                wrong_brain = await main._tg_callback(tok_cb, chat="100")
                self.assertTrue(wrong_brain.get("alert"))
                main._TG_SESS["100"]["brain"] = str(BRAIN_DIR)

                # Valid owner click sets agent and updates view.
                picked = await main._tg_callback(tok_cb, chat="100")
                self.assertEqual(main._TG_AGENT_MAP.get("100", {}).get("slug"), "writer")
                self.assertIn("Người Viết", picked["text"])

                # Return to Javis.
                off = await main._tg_callback("mn:ag:off", chat="100")
                self.assertNotIn("100", main._TG_AGENT_MAP)
                self.assertIn("Javis", off["text"])

            # Reset requires 2-step confirmation and clears linked agent sessions too.
            main._TG_SESS["100"]["last"] = "Kiểm tra doanh thu hôm nay"
            main._TG_SESS["100@writer"] = {"brain": str(BRAIN_DIR), "last": "draft", "sid": "s1"}
            ask_reset = await main._tg_callback("mn:go:sys:reset_ask", chat="100")
            ok_cb = next(
                b["callback_data"] for b in _all_buttons(ask_reset["reply_markup"]) if b["callback_data"].startswith("cf:ok:")
            )
            self.assertEqual(main._TG_SESS["100"]["last"], "Kiểm tra doanh thu hôm nay")
            done_reset = await main._tg_callback(ok_cb, chat="100")
            self.assertIn("hội thoại mới", done_reset["text"])
            self.assertIsNone(main._TG_SESS["100"]["last"])
            self.assertIsNone(main._TG_SESS["100@writer"]["last"])

        asyncio.run(_run())

    def test_stale_pin_safe_and_nonblocking_and_owner_guard(self):
        async def _run():
            with mock.patch.object(telegram_control, "pin", return_value={"id": "missing-tab", "brain": str(BRAIN_DIR)}), \
                 mock.patch.object(telegram_control, "_target", side_effect=ValueError("gone")):
                res = await main._tg_command("menu", "", chat="100")
                self.assertIn("không còn hợp lệ", res["reply"])

            ticks = []

            def _slow_board(_brain):
                time.sleep(0.08)
                return {"columns": {}}

            async def _ticker():
                for i in range(4):
                    await asyncio.sleep(0.01)
                    ticks.append(i)

            with mock.patch.object(main.tasks_feature, "board_view", side_effect=_slow_board):
                await asyncio.gather(main._tg_command("menu", "", chat="100"), _ticker())
            self.assertEqual(len(ticks), 4)

            meta_stranger = {"platform": "telegram", "chat_type": "supergroup", "user_id": "888"}
            with mock.patch.object(main, "_TG_BOT", None), \
                 mock.patch.object(main.cfgmod, "read_settings", return_value={"telegram": {"owner_user_ids": ["999"]}}):
                denied = await main._tg_command("menu", "", chat="-100123", meta=meta_stranger)
                self.assertIn("Chỉ chủ", denied["reply"])
                self.assertNotIn("reply_markup", denied)

            called = []

            async def _cb(data, chat=None):
                called.append((data, chat))
                return {"text": "ok"}

            bot = telegram_bot.TelegramBot(
                "123:TEST", "-100123,999,888", lambda *a: None, callback_fn=_cb, owner_user_ids="999"
            )
            bot.state_dir = STATE_DIR
            client = _FakeClient()
            for cb in ("mn:home", "mn:go:sys:restart"):
                await bot._handle_callback(
                    client,
                    {"id": f"cq-{cb}", "from": {"id": 888},
                     "message": {"message_id": 1, "chat": {"id": -100123, "type": "supergroup"}}, "data": cb},
                )
            self.assertEqual(called, [])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
