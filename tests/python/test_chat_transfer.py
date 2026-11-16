"""Cross-brain dispatch, receipt replay, caller isolation and result delivery (no network)."""
from _paths import ROOT, SERVER  # noqa: F401
import asyncio
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["JAVIS_STATE_DIR"] = tempfile.mkdtemp(prefix="transfer-state-")
os.environ["BRAINS_DIR"] = tempfile.mkdtemp(prefix="transfer-brains-")
os.environ["JAVIS_API_STREAM_TOOLS"] = "0"

import main
import chat_bridge as CB
import chat_transfer as CT
import luot_dang_chay as LD
import mcp_hub
import engine
import turn_context as TC
from chat_runtime import ChatRuntime

base = Path(os.environ["BRAINS_DIR"])
source, target = base / "Telegram", base / "Sunny"
source.mkdir()
target.mkdir()
CT.FILE = Path(os.environ["JAVIS_STATE_DIR"]) / "transfers.json"
ss = main.get_store()
sid = ss.create_session(brain=str(target), title="Học phí", engine="test", model="test")
wrong = ss.create_session(brain=str(source), title="Học phí", engine="test", model="test")
bot = ss.create_session(brain=str(target), title="Học phí", channel="bot:shop")
team = ss.create_session(brain=str(target), title="Học phí", channel="team:shop")
reports = []
events = []
runtime = ChatRuntime()
main._CHAT_RUNTIME = runtime
main.cfgmod.gate_active = lambda: False
main._chat_provider = lambda cfg: ("openrouter", "api", "fake-key", "test-model")
main._reasoning_level = lambda cfg: "off"
main.log_conversation = lambda *a: None
main.usage_store.record = lambda *a, **kw: None


async def noop(*a, **kw):
    return None


async def no(*a, **kw):
    return False


main._schedule_cancel_action = noop
main.compaction.maybe_compact = no
main.learn_feature.enqueue = noop


class Client:
    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **kw):
        await asyncio.sleep(0.02)
        return Response()


class Response:
    status_code, headers, text = 200, {}, ""

    def json(self):
        return {"choices": [{"message": {"content": "Thu hom nay: 123"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


async def notify(chat, text, **kw):
    reports.append((chat, text, kw))
    return True, ""


async def listen(event):
    events.append(event)


CT.gan(lambda: base, main._brain_keys, notify)
runtime.add_client("observer", listen)


async def call(**args):
    value = await CT.call(args, str(source), "full")
    return value if value.startswith("ERROR:") else json.loads(value)


async def run():
    turn = LD.bat_dau("8812725867", str(source), user_text="Gui vao Sunny Hoc phi")
    found = await call(op="find", brain="Sunny", query="hoc phi")
    assert [r["id"] for r in found["results"]] == [sid], found
    assert (await CT.call({"op": "find"}, str(source), "auto")).startswith("ERROR:")
    assert (await CT.call({"op": "find"}, str(source), "full", for_bot=True)).startswith("ERROR:")
    for mode in ("readonly", "safe", "auto", "suggest"):
        specs, routes = mcp_hub._builtin_tools(mode, str(source))
        assert "javis_chat_transfer" not in routes
    specs, routes = mcp_hub._builtin_tools("full", str(source))
    assert "javis_chat_transfer" in routes
    specs, routes = mcp_hub._builtin_tools("full", str(source), for_bot=True)
    assert "javis_chat_transfer" not in routes
    for bad_sid in (wrong, bot, team):
        assert isinstance(await call(op="send", brain="Sunny", id=bad_sid, message="test"), str)
    dup = ss.create_session(brain=str(target), title="Học phí")
    assert "ambiguous" in await call(op="send", brain="Sunny", query="hoc phi", message="test")
    other_turn = LD.bat_dau("999", str(source), user_text="another owner turn")
    assert "source_chat" in await call(op="send", brain="Sunny", id=sid, message="test")
    assert "source_chat" in await call(op="send", brain="Sunny", id=sid, message="test", source_chat="not-active")
    assert LD.doan_luot(str(source), chat_id="8812725867")["chat_id"] == "8812725867"
    # Prefixed Telegram source_chat resolves to canonical raw chat_id even alongside another concurrent turn.
    assert CT._origin(str(source), "telegram:8812725867") == "8812725867"
    assert CT._origin(str(source), "TG: 8812725867") == "8812725867"
    # Bound turn_context identifies the origin without requiring source_chat and blocks mismatches.
    tok = TC.bind(TC.make("telegram", chat_id="8812725867", la_chu=True))
    try:
        assert CT._origin(str(source), "") == "8812725867"
        assert CT._origin(str(source), "telegram:8812725867") == "8812725867"
        assert "does not match" in await call(op="send", brain="Sunny", id=sid, message="test", source_chat="999")
    finally:
        TC.reset(tok)
    tok = TC.bind(TC.make("kanban", chat_id="job-1", la_chu=False))
    try:
        assert "owner-only" in await call(op="send", brain="Sunny", id=sid, message="test", source_chat="8812725867")
    finally:
        TC.reset(tok)
    tok = TC.bind(TC.make("cli", chat_id="cli:local", la_chu=True))
    try:
        assert "source_chat" in await call(op="send", brain="Sunny", id=sid, message="test")
    finally:
        TC.reset(tok)
    LD.ket_thuc(other_turn)
    LD.ket_thuc(turn)
    tok = TC.bind(TC.make("dashboard", chat_id=sid, session_id=sid, la_chu=True))
    try:
        assert "source chat" in await CT.call({"op": "send", "brain": "Sunny", "id": sid, "message": "test"}, str(target), "full")
        forwarded = LD.bat_dau("web:" + sid, str(target), user_text=CB.khoi(CT.SOURCE) + "send again")
        try:
            assert "cannot transfer" in await CT.call({"op": "send", "brain": "Telegram", "id": wrong, "message": "test"}, str(target), "full")
        finally:
            LD.ket_thuc(forwarded)
    finally:
        TC.reset(tok)
    zalo_turn = LD.bat_dau("zalo:6ede9afa", str(source), user_text="gui tin")
    try:
        assert CT._origin(str(source), "zalo:6ede9afa") == "zalo:6ede9afa"
    finally:
        LD.ket_thuc(zalo_turn)
    tok = TC.bind(TC.make("zalo", chat_id="zalo:6ede9afa", la_chu=True))
    try:
        assert CT._origin(str(source), "") == "zalo:6ede9afa"
    finally:
        TC.reset(tok)
    assert {"telegram", "zalo", "slack", "whatsapp", "discord", "lark"} <= main._TRANSFER_ORIGIN_CHANNELS
    assert "cli" not in main._TRANSFER_ORIGIN_CHANNELS
    self_turn = LD.bat_dau("web:" + sid, str(target), user_text="send")
    assert "source chat" in await CT.call({"op": "send", "brain": "Sunny", "id": sid, "message": "test"}, str(target), "full")
    LD.ket_thuc(self_turn)
    forwarded = LD.bat_dau("web:" + sid, str(target), user_text=CB.khoi(CT.SOURCE) + "send again")
    assert "cannot transfer" in await CT.call({"op": "send", "brain": "Telegram", "id": wrong, "message": "test"}, str(target), "full")
    LD.ket_thuc(forwarded)
    turn = LD.bat_dau("8812725867", str(source), user_text="Gui vao Sunny Hoc phi")
    args = dict(op="send", brain="Sunny", id=sid, message="kiem tra khoan thu hom nay",
                return_result=True, request_id="receipt-1")
    with patch.object(engine.httpx, "AsyncClient", Client):
        ack = await call(**args)
        assert ack["accepted"] and ack["status"] == "running", ack
        retry = await call(**args)
        assert retry["replayed"], retry
        assert "busy" in await call(op="send", brain="Sunny", id=sid, message="second")
        assert "different transfer" in await call(**{**args, "message": "changed"})
        await asyncio.gather(*list(CT._TASKS.values()))
    stored = ss.get_messages(sid)
    assert len([m for m in stored if m["role"] == "user"]) == 1, stored
    assert CB.nguon_cua(stored[0]["content"]) == CT.SOURCE
    assert stored[-1]["role"] == "assistant" and "123" in stored[-1]["content"], stored
    assert any(e.get("type") == "external_message" and e.get("session_id") == sid for e in events)
    result = await call(op="result", request_id="receipt-1")
    assert result["status"] == "done" and result["reported"], result
    assert len(reports) == 1 and reports[0][0] == "8812725867" and "123" in reports[0][1], reports
    assert reports[0][2]["brain"] == str(source)
    assert "not found" in await CT.call({"op": "result", "request_id": "receipt-1"}, str(target), "full")
    # Receipt survives a restart; unfinished sends are never automatically repeated.
    CT._update("receipt-1", status="running", reported=False)
    await CT.resume()
    await asyncio.gather(*list(CT._TASKS.values()))
    assert CT._load()["receipt-1"]["status"] == "interrupted"
    assert "restarted" in reports[-1][1]
    assert len([m for m in ss.get_messages(sid) if m["role"] == "user"]) == 1
    # Dispatch rejection and transport uncertainty must never be replayed as new sends.
    args["request_id"] = "receipt-rejected"
    with patch.object(CB, "gui", return_value={"ok": False, "error": "refused"}) as send:
        assert "refused" in await call(**args)
        replay = await call(**args)
        assert replay["replayed"] and not replay["ok"] and send.call_count == 1, replay
    args["request_id"] = "receipt-uncertain"
    with patch.object(CB, "gui", side_effect=RuntimeError("transport failed")) as send:
        assert "uncertain" in await call(**args)
        replay = await call(**args)
        assert replay["replayed"] and replay["status"] == "uncertain" and send.call_count == 1
    LD.ket_thuc(turn)
    # Full end-to-end send using source_chat="telegram:8812725867" still routes reply to raw "8812725867".
    turn2 = LD.bat_dau("8812725867", str(source), user_text="Gui Xin chao")
    try:
        with patch.object(engine.httpx, "AsyncClient", Client):
            ack2 = await call(op="send", brain="Sunny", id=sid, message="Xin chao",
                              return_result=True, source_chat="telegram:8812725867",
                              request_id="receipt-tg-prefixed")
            assert ack2["accepted"] and ack2["source_chat"] == "8812725867" and ack2["reply_to"] == "8812725867", ack2
            await asyncio.gather(*list(CT._TASKS.values()))
        assert reports[-1][0] == "8812725867" and "123" in reports[-1][1], reports
    finally:
        LD.ket_thuc(turn2)
    print("PASS: cross-brain real chat dispatch, single delivery, result routing, permissions, ambiguity, loop guard, restart")


asyncio.run(run())
