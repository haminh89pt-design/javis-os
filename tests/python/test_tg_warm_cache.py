"""Stage B2, B3, B5: stable Telegram system prompt cache, claude_warm eligibility, and fast-path guards."""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace

SCRATCH = tempfile.mkdtemp(prefix="javis-tg-warm-cache-")
for _k, _rel in {
    "JAVIS_STATE_DIR": "state",
    "BRAINS_DIR": "brains",
    "OBSIDIAN_VAULT_PATH": "vault",
    "BRAIN_PATH": "brain",
    "SOURCES_PATH": "sources",
    "JAVIS_SESSIONS_DB": "sessions.sqlite3",
}.items():
    os.environ[_k] = os.path.join(SCRATCH, _rel)

import claude_warm  # noqa: E402
import codex_steer  # noqa: E402
import context_compiler  # noqa: E402
import main  # noqa: E402
import usage_store  # noqa: E402
import warm_pool  # noqa: E402


class TelegramWarmAndCacheTests(unittest.IsolatedAsyncioTestCase):
    def test_claude_warm_allows_telegram_tag_only_beyond_chat(self):
        class FakeClaudeSDK:
            def __init__(self, tag):
                self.tag = tag
                self.trial_profile = None
                self.allowed_tools = None
                self.team_gate = None
                self.max_wall_s = 0

        FakeClaudeSDK.__name__ = "ClaudeSDK"
        orig_budget = main.warm_pool.budget_mb
        main.warm_pool.budget_mb = lambda: 512
        try:
            self.assertTrue(claude_warm.eligible(FakeClaudeSDK("chat:abc")))
            self.assertTrue(claude_warm.eligible(FakeClaudeSDK("telegram:12345")))
            self.assertFalse(claude_warm.eligible(FakeClaudeSDK("task:bg-1")))
            self.assertFalse(claude_warm.eligible(FakeClaudeSDK("workflow:nightly")))
        finally:
            main.warm_pool.budget_mb = orig_budget

    def test_global_summary_cache_and_invalidation(self):
        calls = 0
        orig_list = main._list_brains_sync
        orig_views = main.tasks_feature.all_board_views

        def fake_list():
            nonlocal calls
            calls += 1
            return {"brains": [{"name": "brain", "label": f"Brain-{calls}"}]}

        main._list_brains_sync = fake_list
        main.tasks_feature.all_board_views = lambda: []
        main.invalidate_tg_global_summary()
        try:
            s1 = main._tg_global_javis_summary("brain")
            s2 = main._tg_global_javis_summary("brain")
            self.assertEqual(s1, s2)
            self.assertEqual(calls, 1)

            main.invalidate_tg_global_summary("brain")
            s3 = main._tg_global_javis_summary("brain")
            self.assertNotEqual(s1, s3)
            self.assertEqual(calls, 2)
        finally:
            main._list_brains_sync = orig_list
            main.tasks_feature.all_board_views = orig_views
            main.invalidate_tg_global_summary()

    async def test_api_system_prompt_is_stable_and_fast_path_respects_guards(self):
        captured_prompts = []
        fp_calls = []

        orig_clock = context_compiler.dong_ho
        orig_run = main._dong_lan_chay_gan_nhat
        orig_usage = usage_store.summary
        orig_stream = main._api_stream_mcp
        orig_fp = main._FAST_PATH
        orig_glob = main._tg_global_javis_summary
        orig_p8 = main._get_adaptive_context

        state = {
            "clock": "clock 09:00",
            "run": "Latest workflow run: A",
            "usage": 100,
            "glob": "- Active brain: BrainA.\n- Background tasks: idle.",
        }
        context_compiler.dong_ho = lambda now=None, lang="": state["clock"]
        main._dong_lan_chay_gan_nhat = lambda brain: state["run"]
        usage_store.summary = lambda *a, **k: {"today": {"total": {"in": state["usage"], "out": 10, "turns": 1}}}
        main._tg_global_javis_summary = lambda b, use_cache=True: state["glob"]
        main._get_adaptive_context = lambda: SimpleNamespace(
            prepare=lambda *a, **k: SimpleNamespace(action="legacy", system_prompt="", turn_context="")
        )

        class RecorderFP:
            def prepare(self, *args, **kwargs):
                fp_calls.append(args[1])
                return SimpleNamespace(action="legacy", reason="test")

        async def fake_stream(prov, api_key, model, messages, reasoning, **kw):
            captured_prompts.append((messages[0]["content"], messages[-1]["content"]))
            use_tool = len(captured_prompts) == 1

            async def _gen():
                if use_tool:
                    yield {"type": "tool_call", "name": "Read", "input": {}}
                yield {"type": "text", "content": "ok"}

            return _gen()

        main._FAST_PATH = RecorderFP()
        main._api_stream_mcp = fake_stream
        try:
            sess = {"or": None, "sent": set()}
            await main._tg_answer_engine(
                "read log", {"chat_id": "7"}, None, chat_id="7", sess=sess, brain="brain", mcfg={},
                prov="openrouter", kind="api", api_key="k", api_model="m1",
            )
            self.assertTrue(sess.get("last_used_tools"))

            # Turn 2 changes clock, usage, and global map; system prompt must remain byte-identical,
            # while fast path must be skipped because prior turn used tools.
            state.update(
                clock="clock 23:59",
                run="Latest workflow run: B",
                usage=99999,
                glob="- Active brain: BrainA.\n- Background tasks: running 1.",
            )
            await main._tg_answer_engine(
                "hello again", {"chat_id": "7"}, None, chat_id="7", sess=sess, brain="brain", mcfg={},
                prov="openrouter", kind="api", api_key="k", api_model="m1",
            )
            self.assertFalse(sess.get("last_used_tools"))

            # Attachment and reply quote also bypass fast path even when prior turn had no tools.
            await main._tg_answer_engine(
                "what is in this photo", {"chat_id": "7", "has_attachments": True}, None,
                chat_id="7", sess=sess, brain="brain", mcfg={}, prov="openrouter", kind="api",
                api_key="k", api_model="m1",
            )
            await main._tg_answer_engine(
                "explain this line", {"chat_id": "7", "reply_to_message_id": 42}, None,
                chat_id="7", sess=sess, brain="brain", mcfg={}, prov="openrouter", kind="api",
                api_key="k", api_model="m1",
            )

            self.assertEqual(len(captured_prompts), 4)
            self.assertEqual(captured_prompts[0][0], captured_prompts[1][0])
            self.assertNotIn("clock 09:00", captured_prompts[0][0])
            self.assertNotIn("clock 23:59", captured_prompts[1][0])
            self.assertIn("[Giờ gửi tin này:", captured_prompts[0][1])
            self.assertIn("[Giờ gửi tin này:", captured_prompts[1][1])
            self.assertIn("running 1", captured_prompts[1][1])
            self.assertEqual(fp_calls, ["read log"])
        finally:
            context_compiler.dong_ho = orig_clock
            main._dong_lan_chay_gan_nhat = orig_run
            usage_store.summary = orig_usage
            main._api_stream_mcp = orig_stream
            main._FAST_PATH = orig_fp
            main._tg_global_javis_summary = orig_glob
            main._get_adaptive_context = orig_p8

    async def test_codex_cold_miss_peek_before_take_and_reasons(self):
        import io
        import sys
        from contextlib import redirect_stderr

        class FakeHandle(warm_pool.Handle):
            def __init__(self, kind="codex", alive=True):
                self.kind = kind
                self._alive = alive
                self.closed = False

            def alive(self):
                return self._alive and not self.closed

            async def close(self):
                self.closed = True

        loop = asyncio.get_running_loop()
        other_loop = asyncio.new_event_loop()
        try:
            self.assertEqual(codex_steer._cold_miss_reason(None, "codex", "fp1", loop), "no_slot")
            s_busy = warm_pool.Slot("k", "codex", "fp1", FakeHandle())
            self.assertEqual(codex_steer._cold_miss_reason(s_busy, "codex", "fp1", loop), "busy")

            s_kind = warm_pool.Slot("k", "claude", "fp1", FakeHandle("claude"))
            s_kind.busy = False
            self.assertEqual(codex_steer._cold_miss_reason(s_kind, "codex", "fp1", loop), "engine_changed")

            s_cfg = warm_pool.Slot("k", "codex", "fp_old", FakeHandle())
            s_cfg.busy = False
            self.assertEqual(codex_steer._cold_miss_reason(s_cfg, "codex", "fp_new", loop), "config_changed")

            s_loop = warm_pool.Slot("k", "codex", "fp1", FakeHandle())
            s_loop.busy = False
            s_loop.loop = other_loop
            self.assertEqual(codex_steer._cold_miss_reason(s_loop, "codex", "fp1", loop), "loop_changed")

            s_dead = warm_pool.Slot("k", "codex", "fp1", FakeHandle(alive=False))
            s_dead.busy = False
            self.assertEqual(codex_steer._cold_miss_reason(s_dead, "codex", "fp1", loop), "dead")
        finally:
            other_loop.close()

        orig_budget = os.environ.get("JAVIS_WARM_BUDGET_MB")
        orig_spawn = codex_steer._spawn
        os.environ["JAVIS_WARM_BUDGET_MB"] = "400"
        codex_steer._spawn = lambda *a, **k: (_ for _ in ()).throw(OSError("stop"))
        try:
            await warm_pool.POOL.close_all()
            h_old = FakeHandle("codex", alive=True)
            s_old = warm_pool.POOL.admit("tg-miss-key", "codex", "old-fp", h_old)
            warm_pool.POOL.release(s_old)

            cli = SimpleNamespace(
                cli_path=sys.executable,
                cwd=SCRATCH,
                tag="telegram:1",
                instructions="",
                profile=None,
                extra_config=[],
                sandbox="workspace-write",
                transport="ws",
                model="gpt-6-astra",
                session_id="th-1",
                warm_key="tg-miss-key",
                hub_turn=False,
            )
            err = io.StringIO()
            with redirect_stderr(err):
                with self.assertRaises(codex_steer.Fallback):
                    async for _ in codex_steer.run(cli, "hi"):
                        pass
            self.assertIn("cold_miss (config_changed)", err.getvalue())
            await asyncio.sleep(0)
            self.assertTrue(h_old.closed)
        finally:
            codex_steer._spawn = orig_spawn
            await warm_pool.POOL.close_all()
            if orig_budget is None:
                os.environ.pop("JAVIS_WARM_BUDGET_MB", None)
            else:
                os.environ["JAVIS_WARM_BUDGET_MB"] = orig_budget


if __name__ == "__main__":
    unittest.main()
