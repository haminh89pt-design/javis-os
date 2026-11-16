"""Stage C verification: cross-engine Telegram turn parity, owner images, normalization, and steer acks."""
from __future__ import annotations

import asyncio
import base64
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = tempfile.TemporaryDirectory(prefix="javis-tg-c-", ignore_cleanup_errors=True)
ROOT = Path(TMP.name)
BRAINS_DIR = ROOT / "brains"
STATE_DIR = ROOT / "state"
BRAIN = BRAINS_DIR / "BrainTest"
(BRAIN / "Inbox").mkdir(parents=True, exist_ok=True)
(BRAIN / "MEMORY.md").write_text("# Memory\n", encoding="utf-8")
(BRAIN / "CLAUDE.md").write_text("# Brain\n", encoding="utf-8")
STATE_DIR.mkdir(parents=True, exist_ok=True)

os.environ["BRAINS_DIR"] = str(BRAINS_DIR)
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)
os.environ.setdefault("JAVIS_TG_EDIT_IN_PLACE", "1")

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import bot_gateway  # noqa: E402
import channel_context  # noqa: E402
import main  # noqa: E402
import steer_inbox  # noqa: E402
import usage_store  # noqa: E402


# Valid 1x1 PNG bytes so Pillow and vision_input accept the image cleanly.
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def _seed_model(provider: str, model: str) -> None:
    cfg = main.cfgmod.read_settings()
    cfg["main"] = {"provider": provider, "model": model, "reasoning": "medium"}
    if provider == "gemini":
        cfg.setdefault("api_keys", {})["gemini"] = "AIza-fake-test-key"
    elif provider == "openai":
        cfg.setdefault("api_keys", {})["openai"] = "sk-fake-test-key"
    elif provider == "grok-cli":
        cfg.setdefault("model", {})["grok_model"] = model
    elif provider == "antigravity-cli":
        cfg.setdefault("model", {})["antigravity_model"] = model
    main.cfgmod.write_settings(cfg)


class _DummyStore:
    def __init__(self):
        self.messages = {}

    def get_session(self, sid):
        return {"id": sid, "project_id": ""}

    def get_messages(self, sid):
        return list(self.messages.get(sid) or [])


async def _noop_progress(_msg):
    return None


async def _call_tg_engine(prompt, chat_id, prov, model, meta, store):
    cfg = main.cfgmod.read_settings()
    mcfg = dict(cfg.get("model") or cfg.get("main") or {})
    if prov == "openai-oauth":
        kind, api_key = "oauth", ""
    elif prov in ("grok-cli", "antigravity-cli", "anthropic-cli"):
        kind, api_key = "cli", ""
    else:
        kind, api_key = "api", str((cfg.get("api_keys") or {}).get(prov) or "")
    return await main._tg_answer_engine(
        prompt,
        meta,
        _noop_progress,
        chat_id=str(chat_id),
        sess=main._tg_session(str(chat_id)),
        brain=str(BRAIN),
        mcfg=mcfg,
        prov=prov,
        kind=kind,
        api_key=api_key,
        api_model=model,
        store=store,
        conv_sid=f"sid-{chat_id}",
    )


class TelegramEngineParityTests(unittest.TestCase):
    def setUp(self):
        main._TG_SESS.clear()
        sys.stdout.flush()
        os.environ.pop("JAVIS_TG_FIRST_OUTPUT_TIMEOUT_S", None)
        os.environ.pop("JAVIS_TG_CODEX_FIRST_OUTPUT_S", None)

    def test_normalize_reply_converts_tables_preserves_fences_and_removes_em_dash(self):
        raw = (
            "Summary \u2014 today:\n\n\n\n"
            "| Engine | Median | P95 |\n"
            "| --- | ---: | ---: |\n"
            "| Codex | 2.1s | 4.5s |\n"
            "| Gemini | 1.8s | 3.2s |\n\n"
            "```markdown\n"
            "| Stay | Inside | Fence |\n"
            "| --- | --- | --- |\n"
            "| A | B | C |\n"
            "```"
        )
        norm = main._tg_normalize_reply(raw)
        self.assertNotIn("\u2014", norm)
        self.assertIn("- **Codex**: Median: 2.1s · P95: 4.5s", norm)
        self.assertIn("- **Gemini**: Median: 1.8s · P95: 3.2s", norm)
        self.assertNotIn("\n\n\n", norm)
        self.assertIn("| Stay | Inside | Fence |", norm)
        self.assertIn("| A | B | C |", norm)

    def test_five_engines_finish_turn_with_files_errors_usage_and_timing(self):
        store = _DummyStore()
        out_file = BRAIN / "Inbox" / "parity-report.txt"
        usage_calls = []
        orig_record = usage_store.record
        orig_grok_cli = main.grok_cli.GrokCLI
        orig_agy_cli = main.antigravity_cli.AntigravityCLI
        orig_codex_cli = main.CodexCLI
        orig_claude_fn = main.claude_engine
        orig_claude_query = main.claude_warm.query
        orig_api_mcp = main._api_stream_mcp
        orig_apply_grok = main._apply_grok_hub
        orig_apply_agy = main._apply_antigravity_hub
        orig_apply_codex = main._apply_codex_hub
        orig_apply_mcp = main._apply_mcp
        orig_plan = main._plan_account_apply
        orig_oauth = main.openai_oauth.write_codex_auth

        def _fake_record(prov, model, tin, tout, cost=None, **kw):
            usage_calls.append((prov, model, tin, tout))

        usage_store.record = _fake_record
        main._apply_grok_hub = lambda *a, **kw: None
        main._apply_antigravity_hub = lambda *a, **kw: None
        main._apply_codex_hub = lambda *a, **kw: None
        main._apply_mcp = lambda *a, **kw: None
        main._plan_account_apply = lambda *a, **kw: None
        main.openai_oauth.write_codex_auth = lambda: None

        def _write_report():
            out_file.write_text("report body", encoding="utf-8")
            os.utime(out_file, None)

        class _FakeGrok:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.mode = "full"
                self.effort = None
                self.session_id = "grok-1"

            def is_available(self):
                return True

            async def query(self, prompt):
                _write_report()
                yield {"type": "tool_call", "name": "Write", "input": {"file_path": str(out_file)}}
                yield {"type": "usage", "input_tokens": 11, "output_tokens": 5}
                yield {"type": "error", "content": "minor warning"}
                yield {"type": "final", "content": f"Done \u2014 see `{out_file}`"}

        class _FakeAgy:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.mode = "full"
                self.effort = None
                self.session_id = "agy-1"

            def is_available(self):
                return True

            async def query(self, prompt):
                _write_report()
                yield {"type": "tool_call", "name": "Write", "input": {"file_path": str(out_file)}}
                yield {"type": "usage", "input_tokens": 22, "output_tokens": 7}
                yield {"type": "error", "content": "minor warning"}
                yield {"type": "final", "content": f"Done \u2014 see `{out_file}`"}

        class _FakeCodex:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.extra_config = []
                self.images = []
                self.session_id = "codex-1"

            def is_available(self):
                return True

            async def query(self, prompt):
                _write_report()
                yield {"type": "session", "warm": True}
                yield {"type": "tool_call", "name": "Write", "item": {"file_path": str(out_file)}}
                yield {"type": "final", "content": f"Done \u2014 see `{out_file}`", "tokens_in": 33, "tokens_out": 9}
                yield {"type": "error", "content": "minor warning"}

        class _FakeClaude:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.system_prompt = kw.get("system_prompt")
                self.model = "claude-sonnet-4-6"
                self.mode = "full"
                self.session_id = "claude-1"
                self.tag = kw.get("tag", "")

        async def _fake_claude_query(cli, prompt, key):
            _write_report()
            yield {"type": "warm", "warm": True}
            yield {"type": "tool_call", "name": "Write", "input": {"file_path": str(out_file)}}
            yield {"type": "error", "content": "minor warning"}
            yield {"type": "final", "content": f"Done \u2014 see `{out_file}`", "tokens_in": 44, "tokens_out": 11}

        async def _fake_api_stream_mcp(prov, key, model, messages, reasoning="off", **kw):
            async def _gen():
                _write_report()
                yield {"type": "meta", "model": model}
                yield {"type": "tool_call", "name": "javis_write_file", "input": {"path": str(out_file)}}
                yield {"type": "usage", "input": 55, "output": 13}
                yield {"type": "error", "content": "minor warning"}
                yield {"type": "text", "content": f"Done \u2014 see `{out_file}`"}
            return _gen()

        main.grok_cli.GrokCLI = _FakeGrok
        main.antigravity_cli.AntigravityCLI = _FakeAgy
        main.CodexCLI = _FakeCodex
        main.claude_engine = _FakeClaude
        main.claude_warm.query = _fake_claude_query
        main._api_stream_mcp = _fake_api_stream_mcp

        async def _run_all():
            cases = [
                ("grok-cli", "grok-4.6", "grok", 901),
                ("antigravity-cli", "gemini-3.5-flash", "antigravity", 902),
                ("openai-oauth", "gpt-5.3-codex", "codex", 903),
                ("gemini", "gemini-2.5-flash", "gemini", 904),
                ("anthropic-cli", "claude-sonnet-4-6", "claude", 905),
            ]
            for prov, model, expected_eng, cid in cases:
                _seed_model(prov, model)
                meta = {}
                res = await _call_tg_engine(
                    f"Run report check for {prov} with full analysis",
                    cid, prov, model, meta, store,
                )
                self.assertIsInstance(res, dict, f"{prov} must return dict: {res!r}")
                self.assertIn("files", res)
                self.assertTrue(any(Path(p).name == "parity-report.txt" for p in res["files"]),
                                f"{prov} missing attached file: {res}")
                self.assertIn("minor warning", res["text"], f"{prov} missing mid-turn error note: {res['text']}")
                self.assertNotIn("\u2014", res["text"], f"{prov} leaked em dash")
                timing = meta.get("_timing") or {}
                self.assertEqual(timing.get("engine"), expected_eng)

        try:
            asyncio.run(_run_all())
        finally:
            usage_store.record = orig_record
            main.grok_cli.GrokCLI = orig_grok_cli
            main.antigravity_cli.AntigravityCLI = orig_agy_cli
            main.CodexCLI = orig_codex_cli
            main.claude_engine = orig_claude_fn
            main.claude_warm.query = orig_claude_query
            main._api_stream_mcp = orig_api_mcp
            main._apply_grok_hub = orig_apply_grok
            main._apply_antigravity_hub = orig_apply_agy
            main._apply_codex_hub = orig_apply_codex
            main._apply_mcp = orig_apply_mcp
            main._plan_account_apply = orig_plan
            main.openai_oauth.write_codex_auth = orig_oauth

        recorded_provs = {p for p, _m, _in, _out in usage_calls}
        self.assertEqual(recorded_provs, {"grok-cli", "antigravity-cli", "codex", "gemini", "cli"})

    def test_owner_images_route_to_codex_api_and_borrowed_eyes(self):
        img = ROOT / "owner_photo.png"
        img.write_bytes(_PNG_1X1)
        prompt_with_photo = f"[Người dùng gửi ảnh qua Telegram, gateway đã tải về: {img}]\nRead the receipt"
        store = _DummyStore()

        # 1. Codex receives image directly on turn 1 via ccli.images
        _seed_model("openai-oauth", "gpt-5.3-codex")
        captured_codex_images = []
        orig_codex = main.CodexCLI
        orig_codex_hub = main._apply_codex_hub
        orig_plan = main._plan_account_apply
        orig_oauth = main.openai_oauth.write_codex_auth

        class _CodexProbe:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.extra_config = []
                self.images = []
                self.session_id = "cx-img"

            def is_available(self):
                return True

            async def query(self, prompt):
                captured_codex_images.append(list(self.images))
                yield {"type": "final", "content": "Saw receipt"}

        main.CodexCLI = _CodexProbe
        main._apply_codex_hub = lambda *a, **kw: None
        main._plan_account_apply = lambda *a, **kw: None
        main.openai_oauth.write_codex_auth = lambda: None
        try:
            res = asyncio.run(_call_tg_engine(
                prompt_with_photo, "811", "openai-oauth", "gpt-5.3-codex", {"has_attachments": True}, store,
            ))
            self.assertEqual(res.get("text"), "Saw receipt")
            self.assertEqual(captured_codex_images, [[str(img.resolve())]])
        finally:
            main.CodexCLI = orig_codex
            main._apply_codex_hub = orig_codex_hub
            main._plan_account_apply = orig_plan
            main.openai_oauth.write_codex_auth = orig_oauth

        # 2. Gemini API receives native image parts in outgoing message while sess["or"] stays plain text
        _seed_model("gemini", "gemini-2.5-flash")
        captured_api_msgs = []
        orig_api_mcp = main._api_stream_mcp

        async def _api_probe(prov, key, model, messages, reasoning="off", **kw):
            captured_api_msgs.append(list(messages))
            async def _gen():
                yield {"type": "text", "content": "Receipt total 100k"}
            return _gen()

        main._api_stream_mcp = _api_probe
        try:
            res = asyncio.run(_call_tg_engine(
                prompt_with_photo, "812", "gemini", "gemini-2.5-flash", {"has_attachments": True}, store,
            ))
            self.assertEqual(res.get("text"), "Receipt total 100k")
            last_sent = captured_api_msgs[-1][-1]["content"]
            self.assertIsInstance(last_sent, list)
            self.assertTrue(any(p.get("type") == "image_url" for p in last_sent))
            stored_user = main._TG_SESS["812"]["or"][-2]["content"]
            self.assertIsInstance(stored_user, str)
        finally:
            main._api_stream_mcp = orig_api_mcp

        # 3. Grok CLI without image channel invokes borrowed eyes and injects description
        _seed_model("grok-cli", "grok-4.6")
        captured_grok_prompts = []
        orig_grok = main.grok_cli.GrokCLI
        orig_grok_hub = main._apply_grok_hub
        orig_xem_ho = main._bot_xem_ho

        class _GrokProbe:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.mode = "full"
                self.effort = None
                self.session_id = "gk-img"

            def is_available(self):
                return True

            async def query(self, prompt):
                captured_grok_prompts.append(prompt)
                yield {"type": "final", "content": "Grok got borrowed view"}

        async def _fake_xem_ho(images, txt, prov, model, chat_id=""):
            return "Total: 55000 VND", "gpt-5", ""

        main.grok_cli.GrokCLI = _GrokProbe
        main._apply_grok_hub = lambda *a, **kw: None
        main._bot_xem_ho = _fake_xem_ho
        try:
            res = asyncio.run(_call_tg_engine(
                prompt_with_photo, "813", "grok-cli", "grok-4.6", {"has_attachments": True}, store,
            ))
            self.assertEqual(res.get("text"), "Grok got borrowed view")
            self.assertIn("Total: 55000 VND", captured_grok_prompts[-1])
        finally:
            main.grok_cli.GrokCLI = orig_grok
            main._apply_grok_hub = orig_grok_hub
            main._bot_xem_ho = orig_xem_ho

    def test_per_engine_timeouts_and_one_shot_steer_ack(self):
        api_first, _ = main._tg_stream_timeouts("openai")
        codex_first, _ = main._tg_stream_timeouts("openai-oauth")
        grok_first, _ = main._tg_stream_timeouts("grok-cli")
        self.assertLess(api_first, codex_first)
        self.assertEqual(grok_first, 60.0)

        # Verify steer inbox marks one-shot CLI (antigravity-cli) live=False before running
        _seed_model("antigravity-cli", "gemini-3.5-flash")
        store = _DummyStore()
        orig_agy = main.antigravity_cli.AntigravityCLI
        orig_agy_hub = main._apply_antigravity_hub
        orig_plan = main._plan_account_apply
        live_during_query = []

        steer_hook = []

        class _AgySteerProbe:
            def __init__(self, **kw):
                self.cwd = kw.get("cwd")
                self.model = kw.get("model")
                self.instructions = kw.get("instructions")
                self.mode = "full"
                self.effort = None
                self.session_id = "agy-s"

            def is_available(self):
                return True

            async def query(self, prompt):
                live_during_query.append(steer_inbox.INBOX.live(steer_inbox.current_sid()))
                for fn in list(steer_hook):
                    await fn()
                yield {"type": "final", "content": "Done"}

        main.antigravity_cli.AntigravityCLI = _AgySteerProbe
        main._apply_antigravity_hub = lambda *a, **kw: None
        main._plan_account_apply = lambda *a, **kw: None

        async def _run_steer():
            sent = []

            class _FakeBot(bot_gateway.HangLuot):
                def __init__(self):
                    self.chat_ids = ["55"]
                    self.giau_trang_thai = False
                    self._current = {}
                    self._cho = {}
                    self._stop = False

                async def _send(self, client, chat, text, **kw):
                    sent.append(text)
                    return {"ok": True}

                async def _handle_turn(self, client, chat, text, meta=None):
                    return await _call_tg_engine(
                        text, chat, "antigravity-cli", "gemini-3.5-flash", meta or {}, store,
                    )

            bot = _FakeBot()
            sid = bot._steer_sid("55")
            tok = steer_inbox.INBOX.open(sid)

            async def _push_mid_turn():
                await bot._steer(None, "55", "mid-turn steer message", {})

            steer_hook.append(_push_mid_turn)
            try:
                await bot._handle_turn(None, "55", "First turn", {})
                live_now = steer_inbox.INBOX.live(sid)
            finally:
                steer_inbox.INBOX.close(sid, token=tok)
            self.assertEqual(live_during_query, [False])
            self.assertFalse(live_now)
            self.assertTrue(any("\U0001f4e5" in msg for msg in sent), f"Expected non-live steer ack in {sent!r}")

        try:
            asyncio.run(_run_steer())
        finally:
            main.antigravity_cli.AntigravityCLI = orig_agy
            main._apply_antigravity_hub = orig_agy_hub
            main._plan_account_apply = orig_plan


if __name__ == "__main__":
    unittest.main(verbosity=2)
