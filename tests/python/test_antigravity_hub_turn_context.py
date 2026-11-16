"""End-to-end checks for Antigravity stdio MCP bridge, per-turn gateway context, and Sunny dual-engine compatibility.

    python tests/run.py antigravity_hub_turn_context

Verifies:
  1. `antigravity_hub_stdio.headers_from_env` preserves per-process `JAVIS_AGY_*` precedence over
     `JAVIS_AGY_DEFAULT_*` config defaults, defaults `X-Javis-Bot` to "0", and omits `X-Javis-Turn`
     when empty unless `require_turn=True`.
  2. Real stdio subprocess forwarding (`antigravity_hub_stdio.py` -> FastAPI `mcp_hub.handle_http`)
     delivers `X-Javis-Turn`, `X-Javis-Vault`, `X-Javis-Mode`, and `X-Javis-Bot: 1` for a bound
     Sunny customer bot turn while hiding owner-only tools and preventing shared config clobbering.
  3. `antigravity_cli.hub_entry(..., stdio=True)` and `trang_thai_mcp()` keep HTTP backward
     compatibility and report stdio bridge health cleanly without putting turn/bot keys in shared config.
  4. `AntigravityCLI` captures `turn_context.issue_key()` before the worker thread starts and clears
     any stale inherited `JAVIS_AGY_TURN_KEY` on turnless runs.
  5. `main._tg_answer` + `_tg_answer_engine` support switching cleanly between
     `antigravity-cli` / `gemini-4-hydrogen-medium` and `openai-oauth` / `gpt-6.1-terra`.
  6. `resonance_grants.engine_caps("antigravity-cli")` reports `turn_key=True`, `submit_tool=False`.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ["JAVIS_STATE_DIR"] = tempfile.mkdtemp(prefix="javis-agy-hub-state-")
os.environ["BRAINS_DIR"] = tempfile.mkdtemp(prefix="javis-agy-hub-brains-")

import antigravity_cli  # noqa: E402
import antigravity_hub_stdio  # noqa: E402
import aux_engine  # noqa: E402
import main  # noqa: E402
import mcp_hub  # noqa: E402
import resonance_grants  # noqa: E402
import turn_context  # noqa: E402


class AntigravityHubStdioTests(unittest.TestCase):
    def test_headers_from_env_precedence_and_defaults(self):
        env = {
            "JAVIS_AGY_DEFAULT_HUB_AUTH": "Bearer default-tok",
            "JAVIS_AGY_DEFAULT_MODE": "suggest",
            "JAVIS_AGY_DEFAULT_VAULT": "C:/default/vault",
            "JAVIS_AGY_HUB_AUTH": "Bearer proc-tok",
            "JAVIS_AGY_MODE": "full",
            "JAVIS_AGY_VAULT": "C:/proc/vault",
            "JAVIS_AGY_TURN_KEY": "turn-abc",
            "JAVIS_AGY_BOT": "1",
        }
        headers = antigravity_hub_stdio.headers_from_env(env)
        self.assertEqual(headers["Authorization"], "Bearer proc-tok")
        self.assertEqual(headers["X-Javis-Mode"], "full")
        self.assertEqual(headers["X-Javis-Vault"], "C:/proc/vault")
        self.assertEqual(headers["X-Javis-Turn"], "turn-abc")
        self.assertEqual(headers["X-Javis-Bot"], "1")

        # Turnless owner fallback omits X-Javis-Turn and defaults X-Javis-Bot to "0".
        fallback = antigravity_hub_stdio.headers_from_env({
            "JAVIS_AGY_DEFAULT_HUB_AUTH": "Bearer fallback-tok",
            "JAVIS_AGY_DEFAULT_MODE": "auto",
            "JAVIS_AGY_DEFAULT_VAULT": "C:/fallback/vault",
        })
        self.assertEqual(fallback["Authorization"], "Bearer fallback-tok")
        self.assertEqual(fallback["X-Javis-Mode"], "auto")
        self.assertEqual(fallback["X-Javis-Vault"], "C:/fallback/vault")
        self.assertEqual(fallback["X-Javis-Bot"], "0")
        self.assertNotIn("X-Javis-Turn", fallback)

        with self.assertRaises(PermissionError):
            antigravity_hub_stdio.headers_from_env(
                {"JAVIS_AGY_HUB_AUTH": "Bearer x", "JAVIS_AGY_VAULT": "C:/v"},
                require_turn=True,
            )
        with self.assertRaises(PermissionError):
            antigravity_hub_stdio.headers_from_env({"JAVIS_AGY_HUB_AUTH": "bad", "JAVIS_AGY_MODE": "full"})
        with self.assertRaises(PermissionError):
            antigravity_hub_stdio.headers_from_env({"JAVIS_AGY_HUB_AUTH": "Bearer x", "JAVIS_AGY_MODE": "bogus"})

    def test_non_ascii_vault_is_percent_encoded_and_resolves(self):
        # 2026-11-15: brain "Học phí Sunny" made every bridge request die with UnicodeEncodeError.
        brain = Path(tempfile.mkdtemp(prefix="javis-agy-")) / "Học phí Sunny"
        brain.mkdir()
        headers = antigravity_hub_stdio.headers_from_env({
            "JAVIS_AGY_HUB_AUTH": "Bearer x", "JAVIS_AGY_MODE": "full", "JAVIS_AGY_VAULT": str(brain)})
        value = headers["X-Javis-Vault"]
        value.encode("latin-1")
        self.assertTrue(value.isascii())
        with patch.object(mcp_hub, "vault_header_refused", return_value=False):
            root, nguon, hong = mcp_hub.resolve_vault(value)
        self.assertEqual((Path(root), nguon, hong), (brain.resolve(), "header", ""))

    def test_stdio_entry_and_health_check_and_bot_turn_context_roundtrip(self):
        brain = Path(tempfile.mkdtemp(prefix="javis-agy-brain-"))
        other_brain = Path(tempfile.mkdtemp(prefix="javis-agy-other-"))
        (brain / "note.md").write_text("ok", encoding="utf-8")

        stdio_entry = antigravity_cli.hub_entry(
            "http://127.0.0.1:7777/hub/mcp",
            {"Authorization": "Bearer secret-tok", "X-Javis-Mode": "full", "X-Javis-Vault": str(brain)},
            stdio=True,
        )
        self.assertEqual(stdio_entry["command"], sys.executable)
        self.assertTrue(any("antigravity_hub_stdio.py" in str(a) for a in stdio_entry["args"]))
        self.assertNotIn("JAVIS_AGY_VAULT", stdio_entry.get("env", {}))
        self.assertNotIn("JAVIS_AGY_BOT", stdio_entry.get("env", {}))
        self.assertNotIn("JAVIS_AGY_TURN_KEY", stdio_entry.get("env", {}))
        self.assertEqual(stdio_entry["env"]["JAVIS_AGY_DEFAULT_VAULT"], str(brain))

        fake_home = Path(tempfile.mkdtemp(prefix="javis-agy-home-"))
        with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False):
            os.environ.pop("JAVIS_AGY_MCP_HOME", None)
            os.environ.pop("JAVIS_AGY_MCP_CONFIG", None)
            antigravity_cli.ghi_mcp_settings(brain, stdio_entry)
            status = antigravity_cli.trang_thai_mcp(brain)
        self.assertTrue(status["ok"], status)
        self.assertTrue(any(f["url"] == "http://127.0.0.1:7777/hub/mcp" for f in status["files"]), status)

        # Real HTTP server delegating directly to mcp_hub.handle_http over FastAPI.
        seen_headers = []
        seen_turns = []

        async def _fake_sunny(args):
            seen_turns.append(turn_context.current())
            return json.dumps({"ok": True, "args": args, "turn": turn_context.current()})

        async def _fake_discover(mode, vault_root=None, include_plugins=True, include_ambient=False,
                                 for_bot=False, **kw):
            tools = [
                {"fn": "sunny_intake_real", "description": "fake sunny",
                 "schema": {"type": "object", "properties": {"op": {"type": "string"}}}},
                {"fn": "javis_team", "description": "owner only",
                 "schema": {"type": "object", "properties": {}}},
            ]
            if for_bot:
                tools = [t for t in tools if t["fn"] not in mcp_hub.OWNER_ONLY_TOOLS]
            route = {"sunny_intake_real": {"call": _fake_sunny}}
            if not for_bot:
                route["javis_team"] = {"call": _fake_sunny}
            return tools, route

        class _Req:
            def __init__(self, headers, body):
                self.headers = headers
                self._body = body

            async def body(self):
                return self._body

            async def json(self):
                return json.loads(self._body)

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                from starlette.datastructures import Headers
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length)
                hdrs = Headers({str(k).lower(): str(v) for k, v in self.headers.items()})
                seen_headers.append(dict(hdrs))
                resp = asyncio.run(mcp_hub.handle_http(_Req(hdrs, raw)))
                self.send_response(resp.status_code)
                for hk, hv in getattr(resp, "headers", {}).items():
                    if hk.lower() in ("content-type",):
                        self.send_header(hk, hv)
                body = getattr(resp, "body", b"") or b""
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def log_message(self, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/hub/mcp"
            bot_turn = turn_context.from_meta(
                "zalo_personal",
                {"chat_id": "3122818748642434792", "user_id": "2246039891660807234",
                 "chat_type": "group", "timestamp": 1794405600000},
                la_chu=False,
            )
            bot_turn["bot_id"] = "bot_9f56542792"
            tok = turn_context.bind(bot_turn)
            try:
                key = turn_context.issue_key()
                script = str(Path(SERVER) / "antigravity_hub_stdio.py")
                env = dict(
                    os.environ,
                    JAVIS_AGY_DEFAULT_VAULT=str(other_brain),
                    JAVIS_AGY_DEFAULT_BOT="0",
                    JAVIS_AGY_HUB_AUTH=f"Bearer {mcp_hub.hub_token()}",
                    JAVIS_AGY_MODE="full",
                    JAVIS_AGY_VAULT=str(brain),
                    JAVIS_AGY_BOT="1",
                    JAVIS_AGY_TURN_KEY=key,
                )
                payload = "\n".join([
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                    json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                "params": {"name": "sunny_intake_real", "arguments": {"op": "process"}}}),
                ]) + "\n"
                with patch.object(mcp_hub, "discover_all", side_effect=_fake_discover):
                    proc = subprocess.run(
                        [sys.executable, "-u", script, url],
                        input=payload,
                        text=True,
                        capture_output=True,
                        env=env,
                        timeout=15,
                    )
            finally:
                turn_context.reset(tok)
        finally:
            srv.shutdown()
            srv.server_close()

        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        by_id = {r["id"]: r for r in responses}
        self.assertIn("result", by_id[2], f"responses={responses}, stderr={proc.stderr}")
        tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
        self.assertIn("sunny_intake_real", tool_names)
        self.assertNotIn("javis_team", tool_names)
        call_payload = json.loads(by_id[3]["result"]["content"][0]["text"])
        self.assertTrue(call_payload["ok"])
        self.assertEqual(call_payload["turn"]["bot_id"], "bot_9f56542792")
        self.assertIs(call_payload["turn"]["la_chu"], False)
        self.assertEqual(call_payload["turn"]["kenh"], "zalo_personal")
        self.assertEqual(seen_headers[-1].get("x-javis-bot"), "1")
        self.assertEqual(seen_headers[-1].get("x-javis-vault"), str(brain))

    def test_antigravity_cli_captures_turn_key_and_clears_inherited_key(self):
        cli = antigravity_cli.AntigravityCLI(cwd=str(Path(os.environ["BRAINS_DIR"])), model="gemini-4-hydrogen-medium")
        cli.hub_auth = "Bearer h"
        cli.hub_url = "http://127.0.0.1:7777/hub/mcp"
        cli.javis_mode = "full"
        cli.javis_vault = "C:/vault"
        cli.for_bot = True
        cli.hub_turn = True

        captured_envs = []

        class _FakeProc:
            def __init__(self, args, env=None, **kw):
                captured_envs.append(dict(env or {}))
                self.stdin = open(os.devnull, "w", encoding="utf-8")
                self.stderr = _LineStream([])
                self.stdout = _LineStream([
                    json.dumps({"event": "result", "response": "ok"}) + "\n"
                ])
                self.pid = 99999
                self.returncode = 0

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        class _LineStream:
            def __init__(self, lines):
                self._lines = list(lines)

            def readline(self):
                return self._lines.pop(0) if self._lines else ""

            def close(self):
                return None

        tok = turn_context.bind(turn_context.make("zalo_personal", chat_id="G1", sender_id="U1", la_chu=False))
        try:
            async def _run():
                return [ev async for ev in cli.query("hello")]

            with patch.object(antigravity_cli, "co_co", return_value=False), \
                 patch.object(subprocess, "Popen", side_effect=_FakeProc), \
                 patch.dict(os.environ, {"JAVIS_AGY_TURN_KEY": "stale-parent-key"}):
                cli.cli_path = "agy"
                evs = asyncio.run(_run())
            self.assertTrue(any(ev.get("type") == "final" for ev in evs), evs)
            self.assertEqual(len(captured_envs), 1)
            resolved = turn_context.resolve_key(captured_envs[0]["JAVIS_AGY_TURN_KEY"])
            self.assertIsNotNone(resolved)
            self.assertEqual(resolved["sender_id"], "U1")
            self.assertEqual(captured_envs[0]["JAVIS_AGY_BOT"], "1")
        finally:
            turn_context.reset(tok)

        # Turnless run with hub_turn=True must clear any stale inherited JAVIS_AGY_TURN_KEY.
        captured_envs.clear()
        with patch.object(antigravity_cli, "co_co", return_value=False), \
             patch.object(subprocess, "Popen", side_effect=_FakeProc), \
             patch.dict(os.environ, {"JAVIS_AGY_TURN_KEY": "stale-parent-key"}):
            async def _run2():
                return [ev async for ev in cli.query("hello")]
            asyncio.run(_run2())
        self.assertEqual(captured_envs[0]["JAVIS_AGY_TURN_KEY"], "")

    def test_tg_answer_dual_model_compatibility_and_resonance_caps(self):
        self.assertTrue(resonance_grants.engine_caps("antigravity-cli")["turn_key"])
        self.assertFalse(resonance_grants.engine_caps("antigravity-cli")["submit_tool"])

        brain = Path(tempfile.mkdtemp(prefix="javis-sunny-brain-"))
        (brain / "agents").mkdir()
        (brain / "agents" / "sunny-tiep-nhan-hoc-phi.md").write_text(
            "---\nmodel: gemini-4-hydrogen-medium\nmodel_provider: antigravity-cli\nreasoning: medium\n---\nPrompt\n",
            encoding="utf-8",
        )
        img = brain / "8489286821819.jpg"
        img.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 32)
        bot = {
            "id": "bot_9f56542792",
            "slug": "sunny-tiep-nhan-hoc-phi",
            "name": "Sunny",
            "brain": str(brain),
            "agent": {"brain": str(brain), "slug": "sunny-tiep-nhan-hoc-phi"},
            "muc_quyen": "full",
            "_anh": [str(img)],
        }
        meta = {
            "chat_id": "3122818748642434792",
            "user_id": "2246039891660807234",
            "chat_type": "group",
            "user_name": "Mai",
            "timestamp": 1794405600000,
        }

        agy_seen = []
        codex_seen = []

        class _FakeAgy:
            def __init__(self, cwd=None, model=None, tag="", instructions=""):
                self.cwd = cwd
                self.model = model
                self.tag = tag
                self.instructions = instructions
                self.mode = "full"
                self.effort = None
                self.session_id = None
                self.hub_turn = False
                self.for_bot = False

            def is_available(self):
                return True

            async def query(self, prompt):
                agy_seen.append({
                    "prompt": prompt,
                    "model": self.model,
                    "for_bot": self.for_bot,
                    "hub_turn": self.hub_turn,
                    "effort": self.effort,
                    "turn": turn_context.current(),
                    "key": turn_context.issue_key(),
                })
                yield {"type": "final", "content": "Done agy"}

        class _FakeCodex:
            def __init__(self, cwd=None, model=None, tag="", instructions=""):
                self.cwd = cwd
                self.model = model
                self.tag = tag
                self.instructions = instructions
                self.extra_config = []
                self.profile = ""
                self.hub_turn = False
                self.session_id = None
                self.images = []
                self.steer = False
                self.warm_key = ""

            def is_available(self):
                return True

            async def query(self, prompt):
                codex_seen.append({
                    "prompt": prompt,
                    "model": self.model,
                    "images": list(self.images),
                    "hub_turn": self.hub_turn,
                    "extra_config": list(self.extra_config),
                    "turn": turn_context.current(),
                    "key": turn_context.issue_key(),
                })
                yield {"type": "final", "content": "Done codex"}

        fake_home = Path(tempfile.mkdtemp(prefix="javis-dual-home-"))
        with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False), \
             patch.object(main.antigravity_cli, "AntigravityCLI", _FakeAgy), \
             patch.object(main, "CodexCLI", _FakeCodex), \
             patch.object(main, "_write_codex_profile", return_value="javis-test"), \
             patch.object(main.openai_oauth, "write_codex_auth", lambda: None), \
             patch.object(main, "_bot_xem_ho", return_value=("500,000 VND Nguyen An", "claude", "")), \
             patch.object(main, "_chat_provider_bot",
                          return_value=("antigravity-cli", "cli", "", "gemini-4-hydrogen-medium")):
            res_agy = asyncio.run(main._tg_answer("Nop hoc phi", meta, channel="zalo_personal", bot=bot, ghi_kho=False))

        self.assertEqual(res_agy["text"], "Done agy")
        self.assertTrue(agy_seen[0]["for_bot"])
        self.assertTrue(agy_seen[0]["hub_turn"])
        self.assertEqual(agy_seen[0]["turn"]["bot_id"], "bot_9f56542792")
        self.assertIs(agy_seen[0]["turn"]["la_chu"], False)
        self.assertIn("500,000 VND Nguyen An", agy_seen[0]["prompt"])

        # Switch to gpt-6.1-terra / openai-oauth with identical bot turn input.
        with patch.object(main, "CodexCLI", _FakeCodex), \
             patch.object(main, "_write_codex_profile", return_value="javis-test"), \
             patch.object(main.openai_oauth, "write_codex_auth", lambda: None), \
             patch.object(main, "_chat_provider_bot",
                          return_value=("openai-oauth", "oauth", "", "gpt-6.1-terra")):
            res_codex = asyncio.run(main._tg_answer("Nop hoc phi", meta, channel="zalo_personal", bot=bot, ghi_kho=False))

        self.assertEqual(res_codex["text"], "Done codex")
        self.assertTrue(codex_seen[0]["hub_turn"])
        self.assertEqual(codex_seen[0]["images"], [str(img)])
        self.assertEqual(codex_seen[0]["turn"]["bot_id"], "bot_9f56542792")
        self.assertIs(codex_seen[0]["turn"]["la_chu"], False)

        # Background Resonance/reminder engine on Antigravity also wires hub_turn & non-bot flag.
        class _BaseAux:
            cwd = str(brain)
            tag = "reminder:r_agy"
            system_prompt = "bg"
            javis_vault = str(brain)
            javis_mode = "full"

        with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False), \
             patch.object(aux_engine.cfgmod, "read_settings", lambda: {"mcp": {"hub": True}}):
            aux_ac = aux_engine._build_antigravity({"provider": "antigravity-cli", "model": "gemini-4-hydrogen-medium"},
                                                   _BaseAux(), "full", _BaseAux.tag)
        self.assertTrue(aux_ac.hub_turn)
        self.assertFalse(aux_ac.for_bot)
        self.assertEqual(aux_ac.javis_vault, str(brain))


if __name__ == "__main__":
    unittest.main(verbosity=2)
