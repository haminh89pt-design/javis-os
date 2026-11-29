"""Regression tests for the 2026-11-21 holistic Telegram bot review fixes.

    python tests/run.py tg_review_fixes
"""
from __future__ import annotations

from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = tempfile.TemporaryDirectory(prefix="javis-tg-review-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
BRAINS_ROOT = TEMP_ROOT / "brains"
BRAIN_A = BRAINS_ROOT / "BrainAlpha"
BRAIN_B = BRAINS_ROOT / "BrainBeta"
STATE_DIR = TEMP_ROOT / "state"
for _d in (BRAIN_A, BRAIN_B, STATE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

os.environ["BRAINS_DIR"] = str(BRAINS_ROOT)
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)

import main  # noqa: E402
import model_routing  # noqa: E402
import telegram_bot as tb  # noqa: E402


class _FakeResp:
    def __init__(self, body, code=200):
        self._b, self.status_code, self.content, self.text = body, code, b"{}", str(body)

    def json(self):
        return self._b


class _FakeClient:
    def __init__(self):
        self.calls = []

    async def post(self, url, json=None, data=None, files=None, **_):
        method = url.rsplit("/", 1)[-1]
        self.calls.append((method, json if json is not None else data))
        return _FakeResp({"ok": True, "result": {"message_id": len(self.calls) + 10}})


class TelegramReviewFixesTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_video_and_album_flush_propagate_video_path(self):
        bot = tb.TelegramBot("tok", "", None)
        dispatched = []

        async def fake_ingest(client, msg):
            msg["_video_path"] = str(BRAIN_A / "inbox" / "clip.mp4")
            return "[video downloaded]"

        async def fake_dispatch(client, chat, text, meta=None):
            if meta and meta.get("_ingest_fn"):
                text = await meta["_ingest_fn"]()
            dispatched.append((text, meta))

        bot._ingest_attachment = fake_ingest
        bot._dispatch = fake_dispatch

        msg = {
            "message_id": 10,
            "chat": {"id": 77, "type": "private"},
            "from": {"id": 77},
            "video": {"file_id": "v1", "duration": 4},
            "caption": "xem clip nay",
        }
        await bot._handle_update(_FakeClient(), {"message": msg})
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(dispatched[0][1].get("video_path"), str(BRAIN_A / "inbox" / "clip.mp4"))

        # Legacy _album_flush path also propagates _video_path into cap_msg -> meta.
        dispatched.clear()
        old_wait = tb.ALBUM_WAIT
        tb.ALBUM_WAIT = 0.02
        try:
            bot._album_add(
                _FakeClient(),
                "77",
                {
                    "message_id": 11,
                    "chat": {"id": 77, "type": "private"},
                    "from": {"id": 77},
                    "media_group_id": "mg-vid",
                    "video": {"file_id": "v2"},
                    "caption": "album video",
                },
            )
            await asyncio.sleep(0.1)
        finally:
            tb.ALBUM_WAIT = old_wait
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(dispatched[0][1].get("video_path"), str(BRAIN_A / "inbox" / "clip.mp4"))

    async def test_selecting_same_brain_preserves_conversation(self):
        chat = "9901"
        main._TG_SESS.pop(chat, None)
        main._TG_BRAIN_MAP.pop(chat, None)

        changed1 = main._tg_set_brain(chat, str(BRAIN_A))
        self.assertTrue(changed1)

        sess = main._tg_session(chat)
        sess["sid"] = "sid-keep-me"
        sess["or"] = [{"role": "user", "content": "nho nhe"}]
        sess["last"] = "nho nhe"

        class _Eng:
            def __init__(self):
                self.session_id = "eng-keep"

        sess["codex"] = _Eng()

        # Re-selecting the exact same brain keeps session, history, and engine thread intact.
        changed_same = main._tg_set_brain(chat, str(BRAIN_A))
        self.assertFalse(changed_same)
        self.assertEqual(sess["sid"], "sid-keep-me")
        self.assertEqual(sess["or"], [{"role": "user", "content": "nho nhe"}])
        self.assertEqual(sess["codex"].session_id, "eng-keep")

        # Both /brain <same> and bs:<idx> report unchanged and keep conversation.
        fake_brains = {
            "brains": [
                {"name": "BrainAlpha", "label": "BrainAlpha", "path": str(BRAIN_A)},
                {"name": "BrainBeta", "label": "BrainBeta", "path": str(BRAIN_B)},
            ]
        }
        with mock.patch.object(main, "_list_brains_sync", return_value=fake_brains), \
             mock.patch.object(main, "_tg_owner_cmd_allowed", return_value=True):
            cmd_same = await main._tg_command("brain", "BrainAlpha", chat=chat)
            self.assertIn("giữ nguyên hội thoại", cmd_same["reply"])
            self.assertEqual(sess["sid"], "sid-keep-me")

            cb_same = await main._tg_callback("bs:0", chat=chat)
            self.assertIn("Giữ nguyên hội thoại", cb_same["text"])
            self.assertEqual(sess["sid"], "sid-keep-me")

            # Switching to a different brain DOES reset cleanly.
            cb_diff = await main._tg_callback("bs:1", chat=chat)
            self.assertIn("Đã chuyển sang brain", cb_diff["text"])
            self.assertIsNone(sess["sid"])
            self.assertIsNone(sess["or"])
            self.assertIsNone(sess["codex"].session_id)

    async def test_provider_cho_model_prefers_telegram_chat_pin(self):
        fake_lists = {
            "anthropic-cli": ["claude-sonnet-5-5"],
            "antigravity-cli": ["claude-sonnet-5-5", "gemini-4-hydrogen-high"],
        }
        settings = {
            "model": {
                "main": {"provider": "antigravity-cli", "model": "gemini-4-hydrogen-high"},
                "telegram_chats": {
                    "881": {"provider": "anthropic-cli", "model": "claude-sonnet-5-5"}
                },
            }
        }
        main._TG_MODEL_LISTS.clear()
        main._TG_MODEL_LISTS.update(fake_lists)
        with mock.patch.object(main.cfgmod, "read_settings", lambda: settings), \
             mock.patch.object(main, "_tg_prov_ready", lambda pid, m: pid in fake_lists):
            pid_chat, cands = await main._tg_provider_cho_model("claude-sonnet-5-5", settings["model"], chat_key="881")
            self.assertEqual(pid_chat, "anthropic-cli")
            self.assertEqual(set(cands), {"anthropic-cli", "antigravity-cli"})

            pid_main, _ = await main._tg_provider_cho_model("claude-sonnet-5-5", settings["model"])
            self.assertEqual(pid_main, "antigravity-cli")

    async def test_hydrogen_kb_and_callback_support_xhigh_when_in_catalog(self):
        cat_with_xhigh = [
            "gemini-4-hydrogen-low",
            "gemini-4-hydrogen-medium",
            "gemini-4-hydrogen-high",
            "gemini-4-hydrogen-xhigh",
        ]
        kb = main._model_hydrogen_kb("gemini-4-hydrogen-xhigh", ids=cat_with_xhigh)
        cbs = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        self.assertIn("mv:hydrogen:xhigh", cbs)
        # 4 level buttons split 2x2 on mobile.
        self.assertEqual(len(kb["inline_keyboard"][0]), 2)
        self.assertEqual(len(kb["inline_keyboard"][1]), 2)
        xhigh_btn = next(b for row in kb["inline_keyboard"] for b in row if b["callback_data"] == "mv:hydrogen:xhigh")
        self.assertTrue(xhigh_btn["text"].startswith("✓ "))

        # Without xhigh in catalog, only 3 buttons appear.
        kb3 = main._model_hydrogen_kb("gemini-4-hydrogen-high", ids=cat_with_xhigh[:3])
        cbs3 = [b["callback_data"] for row in kb3["inline_keyboard"] for b in row]
        self.assertNotIn("mv:hydrogen:xhigh", cbs3)

        # Callback mh:xhigh pins gemini-4-hydrogen-xhigh when present in catalog.
        s = {"model": {"main": {"provider": "anthropic-cli", "model": "opus"}}}
        main._TG_MODEL_LISTS["antigravity-cli"] = cat_with_xhigh
        with mock.patch.object(main.cfgmod, "read_settings", lambda: s), \
             mock.patch.object(main.cfgmod, "write_settings", lambda _: None), \
             mock.patch.object(main, "_tg_prov_ready", lambda pid, m: True):
            res = await main._tg_callback("mh:xhigh", chat="777")
            self.assertEqual(
                model_routing.telegram_pin(s["model"], "777"),
                {"provider": "antigravity-cli", "model": "gemini-4-hydrogen-xhigh"},
            )
            self.assertIn("gemini-4-hydrogen-xhigh", res.get("text") or "")

    async def test_codex_self_heal_updates_telegram_pin_not_web_main(self):
        settings = {
            "model": {
                "main": {"provider": "antigravity-cli", "model": "gemini-4-hydrogen-xhigh"},
                "telegram_chats": {"777": {"provider": "openai-oauth", "model": "bad-codex-model"}},
            }
        }
        writes = []

        def fake_write(s):
            writes.append(json.loads(json.dumps(s)))

        class _FakeCodex:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.extra_config = []
                self.session_id = None
                self.images = []
                self.warm_key = ""
                self.steer = True

            def is_available(self):
                return True

            async def query(self, prompt):
                yield {"type": "final", "content": "ok"}

        sess = {"codex": _FakeCodex(), "or": None, "sent": set()}
        with mock.patch.object(main.cfgmod, "read_settings", lambda: settings), \
             mock.patch.object(main.cfgmod, "write_settings", side_effect=fake_write), \
             mock.patch.object(main, "_codex_safe_model", return_value="gpt-6.1-terra"), \
             mock.patch.object(main.openai_oauth, "write_codex_auth", lambda: None), \
             mock.patch.object(main, "_apply_codex_hub", lambda *a, **kw: None), \
             mock.patch.object(main, "_plan_account_apply", lambda *a, **kw: None):
            res = await main._tg_answer_engine(
                "kiểm tra giúp anh", {}, None, chat_id="777", sess=sess, brain=str(BRAIN_A),
                mcfg=settings["model"], prov="openai-oauth", kind="oauth", api_key="",
                api_model="bad-codex-model", channel="telegram",
            )
        self.assertTrue(writes)
        # Web main model MUST stay untouched.
        self.assertEqual(settings["model"]["main"], {"provider": "antigravity-cli", "model": "gemini-4-hydrogen-xhigh"})
        # Telegram chat pin updated to safe model.
        self.assertEqual(
            model_routing.telegram_pin(settings["model"], "777"),
            {"provider": "openai-oauth", "model": "gpt-6.1-terra"},
        )
        self.assertIn("ghim Telegram", res["text"])

    async def test_fast_path_stream_error_logs_sanitized_reason_and_agy_downgrade(self):
        recorded = []

        class _FakeRuntime:
            def record_runtime_event(self, trace, name, payload):
                recorded.append((name, payload))

            def set_route(self, *a, **kw):
                pass

            def consume_quota(self, *a, **kw):
                pass

        class _FakePlan:
            capsule_hash = "h1"
            estimated_input_tokens = 100
            reserved_input_tokens = 120
            reserved_output_tokens = 200
            policy_version = "v1"
            reservation_id = "r1"
            messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]

        async def fake_stream(*a, **kw):
            yield {"type": "error", "content": "failed Bearer SuperSecret12345 timeout"}

        with mock.patch.object(main, "_CONTEXT_RUNTIME", _FakeRuntime()), \
             mock.patch.object(main, "_api_stream", side_effect=fake_stream):
            txt, mdl, _ = await main._fast_path_core(
                _FakePlan(), "antigravity-cli", "", "gemini-4-hydrogen-low", "off",
                None, "hi", im_lang_khi_loi=True, channel="telegram",
            )
        self.assertEqual(txt, "")
        err_ev = next(p for n, p in recorded if n == "fast_path.stream_error")
        self.assertIn("error", err_ev)
        self.assertNotIn("SuperSecret12345", err_ev["error"])
        self.assertIn("timeout", err_ev["error"])

        # Verify source downgrades antigravity-cli model in fast path too.
        src = (SERVER / "main.py").read_text(encoding="utf-8")
        self.assertIn('_fp_agy = _tg_agy_model_theo_muc(_fp_model, "low", _fp_agy_cat)', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
