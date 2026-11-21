"""End-to-end regression suite for Telegram speed, accuracy, and efficiency bottlenecks.

Covers:
1. OpenAI-compatible DeepSeek thinking control (`thinking: {type: disabled}` for off,
   tool-loop reasoning_content preservation, and automatic 400 fallback on custom proxies).
2. Max-saving Fast Path admission for API-key engines via soft `api_context` ceiling and
   canonical `_brain_root(brain)` registry scope (eliminating `hard_quota_unknown` and
   `registry_revision_changed`), plus `effort='off'` on fast/casual DeepSeek turns.
3. Word-bounded, diacritic-aware `_tool_requirement` intent gating without false-forcing
   tools on casual chat, content writing (`post`, `repository`), or conceptual discussions.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ["JAVIS_STATE_DIR"] = tempfile.mkdtemp(prefix="javis-tg-v3-")
os.environ["BRAINS_DIR"] = tempfile.mkdtemp(prefix="javis-tg-v3-brains-")
os.environ["JAVIS_API_STREAM_TOOLS"] = "0"

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import config as cfgmod  # noqa: E402
import context_runtime  # noqa: E402
import engine  # noqa: E402
import fast_path_runtime as fp  # noqa: E402
import main  # noqa: E402
from capability_registry import CapabilityRegistry  # noqa: E402
from capability_resolver import DeterministicResolver  # noqa: E402
from context_compiler import ContextCompiler  # noqa: E402

fails = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  [{detail!r}]" if (detail and not cond) else ""))
    if not cond:
        fails.append(name)


# ============================================================
# 1. OpenAI-compatible DeepSeek thinking switch & proxy safety
# ============================================================
SEEN_BODIES = []
REJECT_THINKING_MODE = [False]


class _CompatHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN_BODIES.append(body)
        if REJECT_THINKING_MODE[0] and ("thinking" in body or "reasoning_effort" in body):
            return self._send_json(400, {"error": {"message": "Unknown parameter: 'thinking'"}})
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for tok in ("Chao ", "anh!"):
                chunk = {"choices": [{"delta": {"content": tok}}]}
                self.wfile.write(b"data: " + json.dumps(chunk).encode("utf-8") + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self._send_json(200, {
            "choices": [{"message": {"role": "assistant", "content": "OK tool loop"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4},
        })


_server = HTTPServer(("127.0.0.1", 0), _CompatHandler)
threading.Thread(target=_server.serve_forever, daemon=True).start()
_compat_url = f"http://127.0.0.1:{_server.server_address[1]}/v1/chat/completions"

TOOLS = [{"fn": "javis_connections", "server": "javis", "name": "javis_connections",
          "description": "list connections", "schema": {"type": "object", "properties": {}}}]


async def _test_openai_compat_deepseek():
    with patch.object(engine, "openai_compat_url", return_value=_compat_url):
        # 1a. DeepSeek model at reasoning='off' explicitly sends thinking={type: disabled}
        SEEN_BODIES.clear()
        REJECT_THINKING_MODE[0] = False
        evs = [e async for e in engine.openai_compat_stream(
            "sk-x", "chuitv1907/deepseek-v4.1-flash-1017-uncensored",
            [{"role": "user", "content": "Chào e"}], "off"
        )]
        txt = "".join(e.get("content", "") for e in evs if e.get("type") == "text")
        check("openai-compat DeepSeek stream yields text", txt == "Chao anh!", txt)
        check("openai-compat DeepSeek off sends thinking disabled",
              len(SEEN_BODIES) == 1 and SEEN_BODIES[0].get("thinking") == {"type": "disabled"},
              SEEN_BODIES)

        # 1b. Non-DeepSeek model on openai-compat sends no thinking field
        SEEN_BODIES.clear()
        _ = [e async for e in engine.openai_compat_stream(
            "sk-x", "qwen-2.5-72b-instruct", [{"role": "user", "content": "hi"}], "high"
        )]
        check("non-DeepSeek openai-compat model omits thinking field",
              len(SEEN_BODIES) == 1 and "thinking" not in SEEN_BODIES[0], SEEN_BODIES)

        # 1c. Custom proxy rejecting 'thinking' with 400 automatically retries cleanly with {}
        SEEN_BODIES.clear()
        REJECT_THINKING_MODE[0] = True
        evs_fb = [e async for e in engine.openai_compat_stream(
            "sk-x", "chuitv1907/deepseek-v4.1-flash-1017-uncensored",
            [{"role": "user", "content": "Chào e"}], "off"
        )]
        txt_fb = "".join(e.get("content", "") for e in evs_fb if e.get("type") == "text")
        check("proxy rejecting thinking on stream retries without error",
              txt_fb == "Chao anh!" and not [e for e in evs_fb if e.get("type") == "error"], evs_fb)
        check("proxy fallback sent 2 requests (first with thinking, second stripped)",
              len(SEEN_BODIES) == 2 and "thinking" in SEEN_BODIES[0] and "thinking" not in SEEN_BODIES[1],
              SEEN_BODIES)

        # 1d. Tool loop on proxy rejecting 'thinking' also strips field and completes cleanly
        SEEN_BODIES.clear()
        evs_tl = [e async for e in engine.openai_compat_chat_with_mcp(
            "sk-x", "chuitv1907/deepseek-v4.1-flash-1017-uncensored",
            [{"role": "user", "content": "hello"}], "off", TOOLS, {}
        )]
        txt_tl = "".join(e.get("content", "") for e in evs_tl if e.get("type") == "text")
        check("proxy rejecting thinking on tool loop retries cleanly",
              txt_tl == "OK tool loop" and len(SEEN_BODIES) == 2 and "thinking" not in SEEN_BODIES[1],
              (evs_tl, SEEN_BODIES))
        REJECT_THINKING_MODE[0] = False


asyncio.run(_test_openai_compat_deepseek())


# ============================================================
# 2. Fast Path admission on API engines + canonical brain scope + effort='off'
# ============================================================
for casual in (
    "Chúc e ngủ ngon",
    "Anh mới dậy nè, nhớ e quá",
    "Hôm nay mệt quá e yêu",
    "Ăn sáng chưa người đẹp",
):
    check(f"expanded small talk admitted: {casual!r}", fp.is_small_talk(casual))

for non_casual in (
    "e làm xong chưa",
    "em đang làm gì đấy",
    "nhớ nhắc anh 7h sáng mai",
    "nói chuyện với Lan giúp anh",
    "kiểm tra đơn hàng hôm nay",
    "ok làm đi",
):
    check(f"action/status prompt excluded from small talk: {non_casual!r}", not fp.is_small_talk(non_casual))


async def _test_api_fast_path_and_effort():
    brains_dir = Path(os.environ["BRAINS_DIR"])
    tg_brain = brains_dir / "Bot telegram"
    tg_brain.mkdir(parents=True, exist_ok=True)
    settings = {
        "context_runtime": {
            "mode": "canary",
            "canary": {
                "policy_version": "fast-path-canary-v1",
                "allocation_basis_points": 10000,
                "salt": "fast-path-canary-v1",
                "channels": ["dashboard", "telegram", "cli"],
                "provider_kinds": ["api", "oauth", "cli"],
                "registry_max_age_seconds": 3600,
                "estimator_safety_factor": 1.35,
                "min_resolver_score": 0.45,
                "quota_profiles": [],
            },
            "api_context": {"context_window": 32000, "reserved_output_tokens": 4000},
        },
        "model": {
            "telegram": {
                "provider": "openai-compat",
                "model": "chuitv1907/deepseek-v4.1-flash-1017-uncensored",
                "reasoning": "high",
            }
        },
    }
    state_root = Path(tempfile.mkdtemp(prefix="tg-v3-rt-"))
    runtime = context_runtime.ObserveRuntime(state_root, settings_reader=lambda: settings)
    registry = CapabilityRegistry(state_root / "reg")
    registry.refresh_tools(main._brain_root("Bot telegram"), TOOLS, {
        "javis_connections": {"source_type": "mcp", "source_id": "hub", "effect": "read",
                              "required_mode": "readonly", "health": "healthy", "call": lambda a: None}
    })
    fast = fp.FastPathCanary(
        registry, DeterministicResolver(registry), ContextCompiler(registry),
        runtime, settings_reader=lambda: settings,
    )

    seen_efforts = []

    def fake_api_stream(prov, key, model, messages, reasoning="off"):
        seen_efforts.append(reasoning)

        async def _gen():
            yield {"type": "meta", "model": model}
            yield {"type": "text", "content": "Trả lời nhanh gọn."}
            yield {"type": "usage", "input": 120, "output": 12}

        return _gen()

    with patch.object(main, "_FAST_PATH", fast), \
         patch.object(main, "_CONTEXT_RUNTIME", runtime), \
         patch.object(main, "_CAPABILITY_REGISTRY", registry), \
         patch("capability_registry.get_registry", return_value=registry), \
         patch.object(main.cfgmod, "read_settings", return_value=settings), \
         patch.object(main, "_api_stream", fake_api_stream), \
         patch.object(main, "_api_stream_mcp", AsyncMock(side_effect=AssertionError("should not hit full MCP loop"))), \
         patch.object(main, "_schedule_cancel_action", AsyncMock(return_value=None)):

        # 2a. Small talk after a tool turn still enters fast_path AND uses effort='off' (not 'high'!)
        trace1 = runtime.start_turn("tg-s1", main._brain_root("Bot telegram"), "telegram")
        tok1 = context_runtime.bind_trace(trace1)
        try:
            meta1 = {}
            sess1 = {"or": None, "last_used_tools": True}
            seen_efforts.clear()
            res1 = await main._tg_answer_engine(
                "E ăn cơm chưa", meta1, AsyncMock(), chat_id="881", sess=sess1,
                brain="Bot telegram", mcfg=settings["model"], prov="openai-compat", kind="api",
                api_key="sk-x", api_model="chuitv1907/deepseek-v4.1-flash-1017-uncensored",
            )
        finally:
            context_runtime.reset_trace(tok1)
        check("small talk runs fast_path=True", meta1.get("_timing", {}).get("fast_path") is True, meta1)
        check("small talk on DeepSeek forces effort='off'",
              seen_efforts == ["off"] and meta1.get("_timing", {}).get("effort") == "off",
              (seen_efforts, meta1))

        # 2b. Non-small-talk self-contained chat on API engine uses api_context (no hard_quota_unknown)
        #     and matches canonical _brain_root('Bot telegram') revision (no registry_revision_changed).
        trace2 = runtime.start_turn("tg-s2", main._brain_root("Bot telegram"), "telegram")
        tok2 = context_runtime.bind_trace(trace2)
        try:
            meta2 = {}
            sess2 = {"or": None, "last_used_tools": False}
            prog_events = []

            async def _prog(msg):
                prog_events.append(msg)

            seen_efforts.clear()
            res2 = await main._tg_answer_engine(
                "Giải thích entropy là gì ngắn gọn", meta2, _prog, chat_id="881", sess=sess2,
                brain="Bot telegram", mcfg=settings["model"], prov="openai-compat", kind="api",
                api_key="sk-x", api_model="chuitv1907/deepseek-v4.1-flash-1017-uncensored",
            )
        finally:
            context_runtime.reset_trace(tok2)
        check("self-contained API turn admitted via api_context soft rule",
              res2["text"] == "Trả lời nhanh gọn." and meta2.get("_timing", {}).get("fast_path") is True,
              (res2, meta2))
        check("self-contained short API fast_path turn runs effort='off' and streams draft",
              seen_efforts == ["off"] and any(str(x).startswith("✍") for x in prog_events),
              (seen_efforts, prog_events))

    # 2c. Soft api_context ceiling falls back to legacy on overflow, NEVER rejects user turn
    tiny_settings = json.loads(json.dumps(settings))
    tiny_settings["context_runtime"]["api_context"] = {"context_window": 300, "reserved_output_tokens": 250}
    tiny_fast = fp.FastPathCanary(
        registry, DeterministicResolver(registry), ContextCompiler(registry),
        runtime, settings_reader=lambda: tiny_settings,
    )
    trace3 = runtime.start_turn("tg-s3", main._brain_root("Bot telegram"), "telegram")
    plan3 = tiny_fast.prepare(
        trace3, "Giải thích chi tiết cơ chế hoạt động của máy tính lượng tử " * 10,
        main._brain_root("Bot telegram"), "telegram", "openai-compat", "deepseek-v4.1", "api",
        lang="vi",
    )
    check("soft api_context overflow falls back to legacy instead of rejecting",
          plan3.action == "legacy", (plan3.action, plan3.reason))


asyncio.run(_test_api_fast_path_and_effort())


# ============================================================
# 3. Precision _tool_requirement (no false tool forcing)
# ============================================================
ALL_TOOLS = [{"fn": "javis_search_tools"}, {"fn": "javis_schedule"}]

FALSE_POSITIVE_PROMPTS = (
    "Viết đúng 1 bài post Facebook hôm nay nhé",
    "Nội dung repository này trình bày khá dễ đọc",
    "Keep going nhé em yêu",
    "Giao task cho nhân viên thì nên nói thế nào",
    "Trà sữa quán đó đắt không, doanh thu chắc khủng lắm?",
    "MCP là gì và hoạt động như thế nào?",
    "Bàn phương án thiết kế bảng đơn hàng cho chuẩn",
    "Hôm nay anh còn mệt quá chưa muốn làm gì",
    "Con mèo nhà anh hôm nay lười lắm",
)
for prompt in FALSE_POSITIVE_PROMPTS:
    got = engine._tool_requirement([{"role": "user", "content": prompt}], ALL_TOOLS)
    check(f"no false tool force: {prompt[:46]!r}", got is None, got)

TRUE_LIVE_PROMPTS = (
    ("Xem Google Tasks hiện có giúp anh", "required"),
    ("Kiểm tra đơn hàng POS hôm nay", "required"),
    ("Đọc Gmail mới nhất giúp anh", "required"),
    ("Doanh thu hôm nay bao nhiêu em?", "required"),
    ("Tồn kho hiện tại còn bao nhiêu?", "required"),
    ("Xem lịch trên Google Calendar hôm nay", "required"),
    ("Kiem tra don hang pos hom nay", "required"),
    ("Kiểm tra cron đang chạy", "javis_schedule"),
)
for prompt, expected in TRUE_LIVE_PROMPTS:
    got = engine._tool_requirement([{"role": "user", "content": prompt}], ALL_TOOLS)
    check(f"live/schedule tool force preserved: {prompt[:42]!r}", got == expected, got)


print()
if fails:
    print(f"FAIL: {len(fails)} check(s): {fails}")
    sys.exit(1)
print("All Telegram bottleneck v3 checks passed.")
