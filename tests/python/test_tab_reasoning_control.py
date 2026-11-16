"""Per-tab effort through the owner tool, real SQLite, and the normal route view."""
import asyncio
import json
import os
import tempfile
from unittest.mock import patch

os.environ["JAVIS_STATE_DIR"] = tempfile.mkdtemp(prefix="javis-tab-effort-")
from _paths import SERVER  # noqa: F401,E402
import pytest
import main
import chat_transfer as ct
from sessions import SessionStore
from session_model_control import set_effort, reasoning_for_session


@pytest.fixture
def tabs(tmp_path):
    store = SessionStore(tmp_path / "tabs.db")
    sid = store.create_session(brain="brain-a", channel="web")
    other = store.create_session(brain="brain-b", channel="web")
    return store, sid, other


def test_persistence_isolation_and_clear(tabs):
    store, sid, other = tabs
    original = store.get_session(other)
    for level in ("off", "low", "medium", "high", "xhigh", "ultra"):
        result = set_effort(store, sid, level, busy=lambda _: False)
        assert result["ok"] and result["verified"] and result["saved"]
        reopened = SessionStore(store.db_path)
        assert reopened.get_session(sid)["pinned_reasoning"] == level
        reopened.close()
        assert store.get_session(sid)["pinned_reasoning"] == level
        assert store.get_session(other) == original
    assert set_effort(store, sid, "", busy=lambda _: False)["pinned_reasoning"] is None


@pytest.mark.parametrize("level", [None, 1, "max", "", "bogus"])
def test_tool_rejects_invalid_effort(tabs, level):
    store, sid, _ = tabs
    before = store.get_session(sid)
    result = call_tool(store, {"op": "set_effort", "id": sid, "effort": level})
    assert result.startswith("ERROR:")
    assert store.get_session(sid) == before


@pytest.mark.parametrize("kind", ["missing", "busy", "archived", "core"])
def test_service_rejects_without_writing(tabs, kind):
    store, sid, _ = tabs
    if kind == "core":
        sid = store.create_session(brain="brain-a", channel="agent:javis-core")
    if kind == "archived":
        store._write(lambda c: c.execute("UPDATE sessions SET archived = 1 WHERE id = ?", (sid,)))
    before = store.get_session(sid)
    with pytest.raises(ValueError):
        set_effort(store, "absent" if kind == "missing" else sid, "high", busy=lambda _: kind == "busy")
    assert store.get_session(sid) == before


def call_tool(store, args, mode="full", for_bot=False):
    async def setter(sid, level):
        return set_effort(store, sid, level, busy=lambda _: False)
    host = {"brain_keys": lambda _: ["brain-a"], "model_get": store.get_session,
            "model_set": object(), "effort_set": setter, "is_core": lambda c: c == "agent:javis-core"}
    with patch.object(ct, "_HOST", host), patch.object(ct, "_brain", return_value="brain-a"), \
         patch.object(ct.chat_bridge, "_store", return_value=store), \
         patch.object(ct.chat_bridge, "_dang_chay", return_value=False):
        return asyncio.run(ct.call(args, "brain-a", mode, for_bot=for_bot))


def test_tool_roundtrip_and_boundaries(tabs):
    store, sid, other = tabs
    args = {"op": "set_effort", "id": sid, "effort": "high"}
    for mode, bot in [("readonly", False), ("safe", False), ("full", True)]:
        assert call_tool(store, args, mode, bot).startswith("ERROR:")
    assert call_tool(store, {**args, "id": other}).startswith("ERROR:")
    assert json.loads(call_tool(store, args))["pinned_reasoning"] == "high"
    assert json.loads(call_tool(store, {"op": "get_model", "id": sid}))["pinned_reasoning"] == "high"
    assert json.loads(call_tool(store, {"op": "clear_effort", "id": sid}))["pinned_reasoning"] is None


def test_readback_failure_is_not_success(tabs):
    store, sid, _ = tabs
    before = store.get_session(sid)
    with patch.object(store, "get_session", side_effect=[before, before, OSError("read error")]):
        result = set_effort(store, sid, "high", busy=lambda _: False)
    assert result["saved"] and not result["ok"] and not result["verified"]
    assert store.get_session(sid)["pinned_reasoning"] == "high"


def test_clear_model_also_clears_effort(tabs):
    store, sid, _ = tabs
    store.set_pinned_model(sid, "openai-oauth", "gpt-6.1-terra")
    set_effort(store, sid, "high", busy=lambda _: False)
    store.set_pinned_model(sid, "", "")
    assert store.get_session(sid)["pinned_reasoning"] is None


def test_route_and_runtime_share_tab_effort(tabs):
    store, sid, _ = tabs
    store.set_pinned_model(sid, "openai-oauth", "gpt-6.1-terra")
    set_effort(store, sid, "high", busy=lambda _: False)
    row = store.get_session(sid)
    cfg = {"main": {"provider": "openai-oauth", "model": "gpt-6.1-terra"},
           "profiles": {"openai-oauth": {"reasoning": "low"}}}
    with patch.object(main, "_route_rest_until", return_value=0), patch.object(main, "_signed_out_until", return_value=0):
        route = main._route_view(cfg, row, ("openai-oauth", "oauth", "", "gpt-6.1-terra"))
    assert route["reasoning"] == "high"
    assert reasoning_for_session(row, "openai-oauth", "low") == "high"
    assert reasoning_for_session(row, "anthropic-cli", "medium") == "medium"
    assert reasoning_for_session({**row, "channel": "agent:javis-core"}, "openai-oauth", "low") == "low"
    assert reasoning_for_session({}, "openai-oauth", "low") == "low"
