"""Test: a brain's own plugin stays reachable on the Claude SDK engine, on the right brain.

    python tests/run.py claude_vault_plugins

Incident 2026-11-28: a Zalo group bot at "full" ran on Claude Code (the owner's engine path). Two gaps met:
- The in-process `javis-plugins` server never loads a brain's own plugins (scope_vault=False), and it tells the
  hub `X-Javis-No-Plugins: 1`, so the hub dropped them too: `sunny_intake_real` was on no route at all.
- `_apply_mcp` writes one hub config per mode with no brain, so the hub fell back to "the brain of the chat
  touched last" (another brain), while the engine itself knew its brain.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401  - puts server/ on sys.path (see tests/python/_paths.py)
import asyncio
import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-cvp-"))
os.environ["JAVIS_ENABLE_USER_PLUGINS"] = "true"

import plugins_host       # noqa: E402
import mcp_hub            # noqa: E402
from claude_sdk_engine import ClaudeSDK  # noqa: E402

_fails = []


def check(name, cond):
    print(("ok  " if cond else "FAIL ") + name)
    if not cond:
        _fails.append(name)


# A brain with one enabled plugin of its own. Vietnamese name on purpose: headers must stay ASCII.
_BRAIN = Path(tempfile.mkdtemp(prefix="javis-cvp-brain-")) / "Học phí Thử"
_PDIR = _BRAIN / "plugins" / "thu-vault"
_PDIR.mkdir(parents=True)
(_PDIR / "plugin.yaml").write_text(
    "name: Thử vault\nslug: thu-vault\nversion: 1.0.0\ndescription: plugin riêng của brain\n"
    "enabled: true\nmin_mode: readonly\ntools:\n- thu_vault_tool\nhooks: []\n", encoding="utf-8")
(_PDIR / "plugin.py").write_text(
    "def register(ctx):\n"
    "    async def h(args):\n        return 'ok'\n"
    "    ctx.register_tool(name='thu_vault_tool', description='tool riêng', handler=h, min_mode='readonly',\n"
    "                      schema={'type': 'object', 'properties': {}})\n", encoding="utf-8")
VAULT = str(_BRAIN.resolve())

# ---- 1. plugins_host: only_source picks the brain's own plugins, nothing else ----
own, _ = plugins_host.plugin_tools("full", VAULT, only_source="vault")
own_fns = {t["fn"] for t in own}
check("only_source=vault: has the brain's own tool", "thu_vault_tool" in own_fns)
everything, _ = plugins_host.plugin_tools("full", VAULT)
bundled_fns = {t["fn"] for t in everything} - own_fns
check("there is at least one bundled plugin tool to tell apart", bool(bundled_fns))
check("only_source=vault: no bundled tool", not (own_fns & bundled_fns))
inproc, _ = plugins_host.plugin_tools("full", VAULT, scope_vault=False)
check("premise: the in-process set (scope_vault=False) lacks the brain's tool",
      "thu_vault_tool" not in {t["fn"] for t in inproc})


# ---- 2. Hub under X-Javis-No-Plugins still serves the brain's own plugin ----
# Every tool listed straight (no lazy tier), and no connection of the machine running the test.
import mcp_store  # noqa: E402
mcp_store.resolved = lambda **kw: []
_lazy_cfg = mcp_hub._lazy_config
mcp_hub._lazy_config = lambda: ("off",) + tuple(_lazy_cfg()[1:])


async def _hub(include_plugins):
    tools, route = await mcp_hub.discover_all("full", vault_root=VAULT, include_plugins=include_plugins,
                                              force_refresh=True)
    return {t["fn"] for t in tools} | set(route)

no_plug = asyncio.run(_hub(False))
check("hub include_plugins=False: brain's own tool still on a route", "thu_vault_tool" in no_plug)
check("hub include_plugins=False: bundled plugin tools stay out (no duplicates with in-process)",
      not (bundled_fns & no_plug))
with_plug = asyncio.run(_hub(True))
check("hub include_plugins=True: brain's own tool listed", "thu_vault_tool" in with_plug)
check("hub include_plugins=True: bundled tools listed as before", bundled_fns <= with_plug)

# ---- 3. Claude SDK engine names its brain on the hub entry ----
cfg = Path(tempfile.mkdtemp(prefix="javis-cvp-cfg-")) / "hub.json"
cfg.write_text(json.dumps({"mcpServers": {"javis": {
    "type": "http", "url": "http://127.0.0.1:7777/hub/mcp",
    "headers": {"Authorization": "Bearer t", "X-Javis-Mode": "full"}}}}), encoding="utf-8")

e = ClaudeSDK(tag="chat"); e.mcp_config = str(cfg); e.javis_mode = "full"; e.javis_vault = VAULT
servers, _ = e._mcp_servers()
hv = servers["javis"]["headers"].get("X-Javis-Vault")
check("engine: hub entry gets X-Javis-Vault", bool(hv))
check("engine: header is ASCII (non-ASCII brain name percent-encoded)", bool(hv) and hv.isascii())
check("engine: hub resolves the header to this brain",
      mcp_hub.resolve_vault(hv)[:2] == (VAULT, "header"))
check("engine: shared config file is not edited", "X-Javis-Vault" not in cfg.read_text(encoding="utf-8"))

cfg_bot = cfg.with_name("hub_bot.json")
cfg_bot.write_text(json.dumps({"mcpServers": {"javis": {
    "type": "http", "url": "http://127.0.0.1:7777/hub/mcp",
    "headers": {"Authorization": "Bearer t", "X-Javis-Vault": "/da/co"}}}}), encoding="utf-8")
b = ClaudeSDK(tag="bot", allowed_tools=["mcp__javis"]); b.mcp_config = str(cfg_bot); b.javis_vault = VAULT
bs, _ = b._mcp_servers()
check("engine: a header already in the config is left alone",
      bs["javis"]["headers"].get("X-Javis-Vault") == "/da/co")

n = ClaudeSDK(tag="chat"); n.mcp_config = str(cfg); n.javis_mode = "full"
ns, _ = n._mcp_servers()
check("engine: no brain set means no header (hub keeps its own fallback)",
      "X-Javis-Vault" not in ns["javis"]["headers"])

if _fails:
    raise SystemExit(f"{len(_fails)} FAIL")
print("all ok")
