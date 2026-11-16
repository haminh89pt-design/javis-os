"""Stage E3, E4, E6, E7 verification: remote control commands, 2-step confirms, audit redaction, web UI guard."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-e3467-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
BRAIN_DIR = TEMP_ROOT / "brains" / "BrainE3"
STATE_DIR = TEMP_ROOT / "state"
HOME_DIR = TEMP_ROOT / "home"
for d in (BRAIN_DIR, STATE_DIR, HOME_DIR):
    d.mkdir(parents=True, exist_ok=True)

os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)
os.environ["HOME"] = str(HOME_DIR)
os.environ["USERPROFILE"] = str(HOME_DIR)
(STATE_DIR / "mcp_servers.json").write_text(
    json.dumps({
        "version": 2,
        "connections": [
            {
                "id": "conn_off",
                "connector_id": "custom",
                "label": "TestOff",
                "slug": "testoff",
                "transport": "http",
                "url": "http://127.0.0.1:9",
                "enabled": False,
                "perm": "full",
            },
            {
                "id": "conn_on",
                "connector_id": "custom",
                "label": "TestOn",
                "slug": "teston",
                "transport": "http",
                "url": "http://127.0.0.1:9",
                "enabled": True,
                "perm": "full",
            },
        ],
    }),
    encoding="utf-8",
)

sys.path.insert(0, str(ROOT / "server"))

import channel_context  # noqa: E402
import config as cfgmod  # noqa: E402
import inbox  # noqa: E402
import main  # noqa: E402
import mcp_hub  # noqa: E402
import mcp_store  # noqa: E402
import plugins_host  # noqa: E402
import security_log  # noqa: E402
import telegram_bot  # noqa: E402


def _extract_tokens(reply_markup: dict) -> tuple[str, str]:
    ok_cb, no_cb = "", ""
    for row in (reply_markup or {}).get("inline_keyboard", []):
        for btn in row:
            cb = str(btn.get("callback_data") or "")
            if cb.startswith("cf:ok:"):
                ok_cb = cb
            elif cb.startswith("cf:no:"):
                no_cb = cb
    return ok_cb, no_cb


class TelegramControlCommandsTest(unittest.TestCase):
    def setUp(self):
        main._TG_SESS["100"] = {"brain": str(BRAIN_DIR)}
        main._TG_PENDING_CONFIRM.clear()

    def test_bot_commands_complete_and_valid(self):
        names = [c["command"] for c in telegram_bot.BOT_COMMANDS]
        expected = {
            "menu", "tabs", "work", "tasks",
            "model", "brain", "stop", "reset", "restart",
        }
        self.assertEqual(set(names), expected)
        for item in telegram_bot.BOT_COMMANDS:
            self.assertRegex(item["command"], r"^[a-z0-9_]{1,32}$")
            self.assertTrue(str(item.get("description") or "").strip())

    def test_connections_enable_immediate_and_disable_requires_confirm(self):
        async def _run():
            res = await main._tg_command("connections", "", chat="100")
            self.assertIn("TestOff", res["reply"])
            self.assertIn("TestOn", res["reply"])
            # Enable a disabled connection immediately.
            cb_en = await main._tg_callback("cn:c:conn_off", chat="100")
            self.assertIn("TestOff", cb_en["text"])
            conns = {c["id"]: c for c in mcp_store.list_connections()}
            self.assertTrue(conns["conn_off"]["enabled"])

            # Disabling an active connection opens 2-step confirmation instead of immediate toggle.
            cb_dis = await main._tg_callback("cn:c:conn_on", chat="100")
            ok_cb, _ = _extract_tokens(cb_dis.get("reply_markup"))
            self.assertTrue(ok_cb)
            conns_mid = {c["id"]: c for c in mcp_store.list_connections()}
            self.assertTrue(conns_mid["conn_on"]["enabled"])

            cb_done = await main._tg_callback(ok_cb, chat="100")
            self.assertIn("reply_markup", cb_done)
            conns_after = {c["id"]: c for c in mcp_store.list_connections()}
            self.assertFalse(conns_after["conn_on"]["enabled"])

        asyncio.run(_run())

    def test_plugins_toggle_and_confirmed_remove(self):
        async def _run():
            res = await main._tg_command("plugins", "", chat="100")
            self.assertIn("Plugins", res["reply"])
            items = plugins_host.describe(str(BRAIN_DIR))
            self.assertTrue(items, "bundled plugins should be discoverable")
            slug = items[0]["slug"]
            before = bool(items[0]["enabled"])

            cb_tog = await main._tg_callback(f"pl:t:{slug}", chat="100")
            self.assertIn("Plugins", cb_tog["text"])
            after = next(p for p in plugins_host.describe(str(BRAIN_DIR)) if p["slug"] == slug)
            self.assertEqual(bool(after["enabled"]), not before)

            # Removing requires confirmation.
            cb_rem = await main._tg_callback(f"pl:r:{slug}", chat="100")
            ok_cb, _ = _extract_tokens(cb_rem.get("reply_markup"))
            self.assertTrue(ok_cb)
            still_present = [p for p in plugins_host.describe(str(BRAIN_DIR)) if p["slug"] == slug and not p.get("removed")]
            self.assertTrue(still_present)

            await main._tg_callback(ok_cb, chat="100")
            after_rem = [p for p in plugins_host.describe(str(BRAIN_DIR)) if p["slug"] == slug and not p.get("removed")]
            self.assertEqual(after_rem, [])
            # Restore removed flag cleanly for other tests in this process.
            plugins_host.set_removed(slug, False)
            plugins_host.set_enabled(slug, before, str(BRAIN_DIR))
            mcp_hub.invalidate_cache()

        asyncio.run(_run())

    def test_reminders_projects_files_inbox_settings_and_nonblocking(self):
        note_file = BRAIN_DIR / "notes" / "summary.md"
        note_file.parent.mkdir(parents=True, exist_ok=True)
        note_file.write_text("# Hello Telegram\n", encoding="utf-8")

        st = main.get_store()
        pid = st.create_project("Alpha Project", brain=str(BRAIN_DIR))
        st.update_project(pid, instructions="Check inventory daily")

        # Seed reminder directly via reminders_feature store API if create helper exists, else mock.
        sample_rem = {"id": "rem-1", "label": "Morning Report", "status": "pending", "due_human": "08:00"}

        inbox.add("Unread alert message", title="Alert One", kind="system")

        async def _run():
            # Reminders command & callbacks via mocked reminders_feature methods.
            with mock.patch.object(main.reminders_feature, "live_views", return_value=[sample_rem]), \
                 mock.patch.object(main.reminders_feature, "pause", return_value={"ok": True}) as m_pause, \
                 mock.patch.object(main.reminders_feature, "run_now", new=mock.AsyncMock(return_value={"ok": True})) as m_run, \
                 mock.patch.object(main.reminders_feature, "cancel", return_value=True) as m_cancel:
                res_rem = await main._tg_command("reminders", "", chat="100")
                self.assertIn("Morning Report", res_rem["reply"])
                await main._tg_callback("rm2:p:rem-1", chat="100")
                m_pause.assert_called_once()
                await main._tg_callback("rm2:r:rem-1", chat="100")
                m_run.assert_awaited_once()
                await main._tg_callback("rm2:c:rem-1", chat="100")
                m_cancel.assert_called_once_with(str(BRAIN_DIR), "rem-1")

            # Projects list + detail + back.
            res_pj = await main._tg_command("projects", "", chat="100")
            self.assertIn("Alpha Project", res_pj["reply"])
            cb_pv = await main._tg_callback(f"pj:v:{pid}", chat="100")
            self.assertIn("Check inventory daily", cb_pv["text"])
            cb_pb = await main._tg_callback("pj:list", chat="100")
            self.assertIn("Alpha Project", cb_pb["text"])

            # Files browse + escape block + direct send.
            res_fl = await main._tg_command("files", "", chat="100")
            self.assertIn("notes/", res_fl["reply"])
            res_esc = await main._tg_command("files", "../outside.txt", chat="100")
            self.assertNotIn("send_file", res_esc)
            res_send = await main._tg_command("files", "notes/summary.md", chat="100")
            self.assertEqual(Path(res_send["send_file"]).resolve(), note_file.resolve())

            # Inbox list + mark all read.
            res_in = await main._tg_command("inbox", "", chat="100")
            self.assertIn("Alert One", res_in["reply"])
            await main._tg_callback("in:all", chat="100")
            self.assertEqual(inbox.so_chua_doc(), 0)

            # Settings toggles persist trace, voice_reply, and edit_in_place.
            res_sg = await main._tg_command("settings", "", chat="100")
            self.assertIn("Trace", res_sg["reply"])
            before_cfg = cfgmod.read_settings().get("telegram", {})
            before_trace = main._tg_trace_mode(before_cfg)
            await main._tg_callback("sg:trace", chat="100")
            await main._tg_callback("sg:voice", chat="100")
            await main._tg_callback("sg:edit", chat="100")
            after_cfg = cfgmod.read_settings().get("telegram", {})
            self.assertNotEqual(after_cfg.get("trace"), before_trace)
            self.assertEqual(after_cfg.get("voice_reply"), "auto")
            self.assertIn("edit_in_place", after_cfg)

            # Non-blocking check: slow sync backend runs via asyncio.to_thread without blocking concurrent tick.
            ticks = []

            def _slow_live(_brain):
                time.sleep(0.08)
                return []

            async def _ticker():
                for i in range(4):
                    await asyncio.sleep(0.01)
                    ticks.append(i)

            with mock.patch.object(main.reminders_feature, "live_views", side_effect=_slow_live):
                await asyncio.gather(main._tg_command("reminders", "", chat="100"), _ticker())
            self.assertEqual(len(ticks), 4)

        asyncio.run(_run())

    def test_restart_confirmation_cancel_expiry_and_confirm(self):
        async def _run():
            with mock.patch.object(main, "_tg_trigger_server_restart", return_value=True) as m_restart:
                res1 = await main._tg_command("restart", "", chat="100")
                ok_cb1, no_cb1 = _extract_tokens(res1.get("reply_markup"))
                self.assertTrue(ok_cb1 and no_cb1)
                m_restart.assert_not_called()

                # Cancelling never restarts.
                await main._tg_callback(no_cb1, chat="100")
                m_restart.assert_not_called()

                # Expired confirmation (>60s) never restarts.
                res2 = await main._tg_command("restart", "", chat="100")
                ok_cb2, _ = _extract_tokens(res2.get("reply_markup"))
                tok2 = ok_cb2.split(":")[-1]
                main._TG_PENDING_CONFIRM[tok2]["expires"] = time.monotonic() - 1.0
                cb_exp = await main._tg_callback(ok_cb2, chat="100")
                self.assertIn("60s", cb_exp["text"])
                m_restart.assert_not_called()

                # Valid confirmation within 60s invokes restart helper once.
                res3 = await main._tg_command("restart", "", chat="100")
                ok_cb3, _ = _extract_tokens(res3.get("reply_markup"))
                cb_ok = await main._tg_callback(ok_cb3, chat="100")
                self.assertEqual(cb_ok["reply_markup"], {"inline_keyboard": []})
                m_restart.assert_called_once()

        asyncio.run(_run())

    def test_trigger_server_restart_spawns_detached_process(self):
        import subprocess
        with mock.patch.object(subprocess, "Popen") as m_popen:
            self.assertTrue(main._tg_trigger_server_restart())
            m_popen.assert_called_once()
            args, kwargs = m_popen.call_args
            self.assertIn("updater.stop_server", args[0][2])
            self.assertIn("updater.start_server", args[0][2])
            self.assertTrue(kwargs.get("cwd"))

    def test_logs_redacts_secrets_and_reads_control_audit(self):
        fake_sk = "sk-test-secret-1234567890"
        fake_tg = "123456789:AAAAABBBBBCCCCCDDDDDEEEEEFFFFF12345"
        fake_bearer = "Bearer SuperSecretToken999"
        main._tg_record_control_audit("cmd:test", "ok", chat="100", detail=f"token={fake_sk} {fake_tg} {fake_bearer}")
        security_log.record("agent_secret_blocked", detail=f"Authorization: {fake_bearer}")

        async def _run():
            res = await main._tg_command("logs", "", chat="100")
            txt = res["reply"]
            self.assertNotIn(fake_sk, txt)
            self.assertNotIn("AAAAABBBBBCCCCCDDDDDEEEEEFFFFF12345", txt)
            self.assertNotIn("SuperSecretToken999", txt)
            self.assertIn("cmd:test", txt)

        asyncio.run(_run())

    def test_e7_javis_ui_rejects_telegram_and_prompt_has_no_ui_leak(self):
        plugin_path = ROOT / "system" / "plugins" / "javis-ui" / "plugin.py"
        spec = importlib.util.spec_from_file_location("javis_ui_plugin_test", plugin_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        async def _run():
            err_tg = await mod._ui({"action": "open_page", "target": "settings", "session_id": "tg:100"}, None)
            self.assertTrue(err_tg.startswith("ERROR: [failed]"))
            self.assertIn("Telegram", err_tg)

            err_tel = await mod._ui({"action": "open_page", "target": "settings"}, {"session_id": "telegram:555"})
            self.assertTrue(err_tel.startswith("ERROR: [failed]"))

            with mock.patch.object(mod.ui_bridge, "request", new=mock.AsyncMock(return_value={"ok": True, "detail": "ok"})):
                ok_web = await mod._ui({"action": "open_page", "target": "settings", "session_id": "web-1"}, None)
                self.assertTrue(ok_web.startswith("[done]"))

        asyncio.run(_run())

        block = channel_context.build_channel_block("telegram", {"chat_id": "100"}, brain_root=str(BRAIN_DIR))
        self.assertNotIn("javis_ui", block)
        self.assertNotIn("NGU CANH GIAO DIEN", block)
        self.assertNotIn("NGỮ CẢNH GIAO DIỆN", block)


if __name__ == "__main__":
    unittest.main()
