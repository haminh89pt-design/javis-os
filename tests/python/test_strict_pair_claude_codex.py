import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "server"))

import config as cfgmod
import main

print("Testing Strict Pair logic...")
main._PIN_LIMITED.clear()

mcfg = {
    "order": ["anthropic-cli", "openai-oauth", "antigravity-cli"],
    "main": {"provider": "anthropic-cli", "model": "claude-opus-5-5"},
    "profiles": {
        "anthropic-cli": {"model": "claude-opus-5-5", "reasoning": "medium"},
        "openai-oauth": {"model": "gpt-6.1-terra", "reasoning": "xhigh"},
        "antigravity-cli": {"model": "gemini-3.8-flash-high", "reasoning": "off"},
    },
}

orig_conn = main._routing_connected_ids
main._routing_connected_ids = lambda _s: ["anthropic-cli", "openai-oauth", "antigravity-cli"]

try:
    # 1. Normal state: MAIN Claude runs
    r = main._chat_provider(mcfg)
    assert r[0] == "anthropic-cli", f"Expected anthropic-cli, got {r[0]}"
    print("OK 1: Normal state routes to Claude")

    # 2. Claude out of quota: fallback to Codex
    main._PIN_LIMITED["anthropic-cli"] = time.time() + 3600
    r = main._chat_provider(mcfg)
    assert r[0] == "openai-oauth" and r[3] == "gpt-6.1-terra", f"Expected openai-oauth, got {r}"
    print("OK 2: Claude limited -> falls back to Codex")

    # 3. Both Claude and Codex out of quota: stops at Claude, never goes to Antigravity
    main._PIN_LIMITED["openai-oauth"] = time.time() + 3600
    r = main._chat_provider(mcfg)
    assert r[0] == "anthropic-cli", f"Expected anthropic-cli, got {r[0]}"
    print("OK 3: Both limited -> stops at Claude (never touches Antigravity)")

    # 4. Codex as MAIN: normal state routes to Codex
    main._PIN_LIMITED.clear()
    mcfg_codex = dict(mcfg, main={"provider": "openai-oauth", "model": "gpt-6.1-terra"})
    r = main._chat_provider(mcfg_codex)
    assert r[0] == "openai-oauth", f"Expected openai-oauth, got {r[0]}"
    print("OK 4: Codex MAIN routes to Codex")

    # 5. Codex limited -> falls back to Claude
    main._PIN_LIMITED["openai-oauth"] = time.time() + 3600
    r = main._chat_provider(mcfg_codex)
    assert r[0] == "anthropic-cli" and r[3] == "claude-opus-5-5", f"Expected anthropic-cli, got {r}"
    print("OK 5: Codex limited -> falls back to Claude")

    # 6. Session pinned to Claude: limited -> falls back to Codex
    main._PIN_LIMITED.clear()
    main._PIN_LIMITED["anthropic-cli"] = time.time() + 3600
    r = main._chat_provider_for_session(mcfg, {"pinned_provider": "anthropic-cli", "pinned_model": "claude-opus-5-5"})
    assert r[0] == "openai-oauth" and r[3] == "gpt-6.1-terra", f"Expected openai-oauth, got {r}"
    print("OK 6: Session pin Claude limited -> falls back to Codex")

    # 7. Session pinned to Codex: limited -> falls back to Claude
    main._PIN_LIMITED.clear()
    main._PIN_LIMITED["openai-oauth"] = time.time() + 3600
    r = main._chat_provider_for_session(mcfg, {"pinned_provider": "openai-oauth", "pinned_model": "gpt-6.1-terra"})
    assert r[0] == "anthropic-cli" and r[3] == "claude-opus-5-5", f"Expected anthropic-cli, got {r}"
    print("OK 7: Session pin Codex limited -> falls back to Claude")

    # 8. Mid-turn reroute: Claude failed -> Codex
    main._PIN_LIMITED.clear()
    nxt = main._chat_next_route(mcfg, "anthropic-cli")
    assert nxt.get("route") and nxt["route"][0] == "openai-oauth", f"Expected openai-oauth, got {nxt}"
    print("OK 8: Mid-turn reroute: Claude failed -> routes to Codex")

    # 9. Mid-turn reroute: Codex failed -> Claude
    nxt = main._chat_next_route(mcfg, "openai-oauth")
    assert nxt.get("route") and nxt["route"][0] == "anthropic-cli", f"Expected anthropic-cli, got {nxt}"
    print("OK 9: Mid-turn reroute: Codex failed -> routes to Claude")

    # 10. Mid-turn reroute: Both failed (tried=['anthropic-cli']) -> empty dict (stop!)
    nxt = main._chat_next_route(mcfg, "openai-oauth", tried=["anthropic-cli"])
    assert nxt == {}, f"Expected empty dict, got {nxt}"
    print("OK 10: Both failed in turn -> returns empty dict (no hop 2, no Gemini)")

    # 11. Mid-turn reroute for 3rd party (antigravity-cli) -> empty dict (never falls back)
    nxt = main._chat_next_route(mcfg, "antigravity-cli")
    assert nxt == {}, f"Expected empty dict, got {nxt}"
    print("OK 11: 3rd party failure -> returns empty dict")

    # 12. REROUTE_MAX_HOPS is 1
    assert main.REROUTE_MAX_HOPS == 1, f"Expected 1, got {main.REROUTE_MAX_HOPS}"
    print("OK 12: REROUTE_MAX_HOPS is 1")

    print("\nALL 12 TESTS PASSED PERFECTLY!")
finally:
    main._routing_connected_ids = orig_conn
    main._PIN_LIMITED.clear()
