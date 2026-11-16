"""Stage E2 verification: all engines see control tools in full mode and block writes in suggest mode."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.TemporaryDirectory(prefix="javis-tg-e2-", ignore_cleanup_errors=True)
TEMP_ROOT = Path(TMP.name)
os.environ["BRAINS_DIR"] = str(TEMP_ROOT / "brains")
os.environ["JAVIS_STATE_DIR"] = str(TEMP_ROOT / "state")
os.environ["HOME"] = str(TEMP_ROOT / "home")
os.environ["USERPROFILE"] = str(TEMP_ROOT / "home")
BRAIN_DIR = TEMP_ROOT / "brains" / "BrainE2"
BRAIN_DIR.mkdir(parents=True, exist_ok=True)
(TEMP_ROOT / "state").mkdir(parents=True, exist_ok=True)
(TEMP_ROOT / "home").mkdir(parents=True, exist_ok=True)
# Isolate mcp_store from the live server's external connectors.
(TEMP_ROOT / "state" / "mcp_servers.json").write_text(
    json.dumps({"connections": [], "servers": []}),
    encoding="utf-8",
)

sys.path.insert(0, str(ROOT / "server"))

import lenh_he_thong  # noqa: E402
import main  # noqa: E402
import mcp_client  # noqa: E402
import mcp_hub  # noqa: E402


CONTROL_TOOLS = (
    "javis_task",
    "javis_mytask",
    "javis_job",
    "javis_schedule",
    "javis_workflow",
    "javis_team",
    "javis_use_skill",
    "javis_plugin",
    "javis_connections",
    "javis_add_mcp",
    "javis_project",
    "javis_memory",
    "javis_read_file",
    "javis_list_dir",
    "javis_write_file",
    "javis_edit_file",
    "javis_reply_policy",
    "javis_notify",
    "javis_app_list",
    "javis_app_open",
    "javis_ui",
)


class _DummyCli:
    def __init__(self, cwd):
        self.cwd = str(cwd)
        self.extra_config = []
        self.mcp_config = None
        self.hub_auth = None
        self.hub_url = None
        self.javis_mode = ""
        self.javis_vault = ""
        self.for_bot = False
        self.hub_turn = False
        self.profile = None


class TelegramFullToolsParityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mcp_hub.invalidate_cache()

    async def test_turn_mode_mapping_for_owner_and_plan(self):
        self.assertEqual(main._muc_quyen_luot_chat(None, "kiem tra don hang"), "full")
        plan_msg = lenh_he_thong.khoi_ke_hoach() + "xoa het file cu"
        self.assertEqual(main._muc_quyen_luot_chat(None, plan_msg), "suggest")

    async def test_all_engines_expose_control_tools_in_full_and_lazy_search(self):
        grok_cli = main._apply_grok_hub(_DummyCli(BRAIN_DIR), str(BRAIN_DIR), mode="full")
        self.assertIsNotNone(grok_cli)
        agy_cli = main._apply_antigravity_hub(_DummyCli(BRAIN_DIR), str(BRAIN_DIR), mode="full", bot=False)
        self.assertEqual(agy_cli.javis_mode, "full")
        codex_cli = main._apply_codex_hub(_DummyCli(BRAIN_DIR), str(BRAIN_DIR), mode="full")
        self.assertEqual(codex_cli.javis_mode, "full")

        engine_profiles = [
            ("api", {"include_plugins": True, "include_ambient": False, "force_lazy": False}),
            ("claude", {"include_plugins": True, "include_ambient": True, "force_lazy": False}),
            ("codex", {"include_plugins": True, "include_ambient": False, "force_lazy": False}),
            ("grok", {"include_plugins": True, "include_ambient": False, "force_lazy": False}),
            ("antigravity", {"include_plugins": True, "include_ambient": False, "force_lazy": True}),
        ]

        for eng_name, kw in engine_profiles:
            with self.subTest(engine=eng_name):
                specs, route = await mcp_hub.discover_all(
                    mode="full",
                    vault_root=str(BRAIN_DIR),
                    force_refresh=True,
                    for_bot=False,
                    staging=True,
                    **kw,
                )
                route_names = set(route.keys())
                # Every control tool must be exposed directly or resolvable via javis_search_tools.
                has_lazy = "javis_search_tools" in route_names and "javis_run_tool" in route_names
                for tool_name in CONTROL_TOOLS:
                    if tool_name in route_names:
                        continue
                    self.assertTrue(has_lazy, f"{eng_name} missing direct route and lazy search for {tool_name}")
                    raw = await mcp_client.call_route(route, "javis_search_tools", {"query": tool_name, "top_k": 5})
                    self.assertIn(
                        tool_name,
                        str(raw),
                        f"{eng_name} could not discover {tool_name} via javis_search_tools: {str(raw)[:200]}",
                    )

                # JSON-RPC tools/list responds cleanly for CLI engines too.
                rpc_list = await mcp_hub._handle_one(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    mode="full",
                    include_plugins=kw["include_plugins"],
                    include_ambient=kw["include_ambient"],
                    vault_root=str(BRAIN_DIR),
                    for_bot=False,
                )
                rpc_names = {t["name"] for t in rpc_list["result"]["tools"]}
                self.assertGreater(len(rpc_names), 0, f"{eng_name} returned empty JSON-RPC tools/list")
                self.assertIn("javis_read_file", rpc_names)

                # Readonly control call works via direct route or javis_run_tool in full mode.
                if "javis_connections" in route_names:
                    conn_out = await mcp_client.call_route(route, "javis_connections", {})
                else:
                    conn_out = await mcp_client.call_route(
                        route, "javis_run_tool", {"name": "javis_connections", "args": {}},
                    )
                self.assertNotIn("ERROR:", str(conn_out)[:40])

    async def test_suggest_mode_blocks_mutating_control_tools(self):
        specs_s, route_s = await mcp_hub.discover_all(
            mode="suggest",
            vault_root=str(BRAIN_DIR),
            force_refresh=True,
            for_bot=False,
            staging=True,
        )
        blocked_calls = [
            ("javis_write_file", {"path": "blocked.md", "content": "nope"}),
            ("javis_edit_file", {"path": "blocked.md", "old_string": "a", "new_string": "b"}),
            ("javis_task", {"op": "add", "title": "test"}),
            ("javis_schedule", {"op": "create", "title": "test", "delay_min": 5}),
            ("javis_plugin", {"op": "write", "slug": "demo", "code": "x=1"}),
            ("javis_add_mcp", {"op": "add", "name": "x", "url": "http://127.0.0.1:9/mcp"}),
            ("javis_app_open", {"app": "notepad"}),
        ]
        for tool_name, args in blocked_calls:
            with self.subTest(tool=tool_name):
                # Test both direct JSON-RPC call and lazy javis_run_tool proxy call.
                res = await mcp_hub._handle_one(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": tool_name, "arguments": args}},
                    mode="suggest",
                    include_plugins=True,
                    vault_root=str(BRAIN_DIR),
                    for_bot=False,
                )
                body = json.dumps(res, ensure_ascii=False)
                self.assertTrue(
                    res["result"].get("isError") or "ERROR:" in body,
                    f"suggest mode unexpectedly allowed direct {tool_name}: {body}",
                )
                if "javis_run_tool" in route_s:
                    res2 = await mcp_client.call_route(
                        route_s, "javis_run_tool", {"name": tool_name, "args": args},
                    )
                    self.assertIn("ERROR:", str(res2), f"suggest mode unexpectedly allowed javis_run_tool {tool_name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
