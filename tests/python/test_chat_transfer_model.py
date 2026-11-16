"""Model controls use the owner transfer boundary and never touch real sessions."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

from _paths import SERVER  # noqa: F401
import chat_transfer as ct


class Store:
    def get_session(self, sid):
        return {"id": sid, "brain": "brain-a", "channel": "web", "title": "Test"} if sid == "one" else None


def run(args, *, mode="full", for_bot=False, core=False, busy=False):
    setter = AsyncMock(return_value={"ok": True})
    host = {"brain_keys": lambda brain: ["brain-a"], "model_get": lambda sid: {
        "pinned_provider": "openai-oauth", "pinned_model": "gpt-6.1-terra",
        "route": {"provider": "openai-oauth", "model": "gpt-6.1-terra"}},
        "model_set": setter, "is_core": lambda channel: core}
    with patch.object(ct, "_HOST", host), patch.object(ct, "_brain", return_value="brain-a"), \
         patch.object(ct.chat_bridge, "_store", return_value=Store()), \
         patch.object(ct.chat_bridge, "_dang_chay", return_value=busy):
        result = asyncio.run(ct.call(args, "brain-a", mode, for_bot=for_bot))
    return result, setter


def test_read_and_write_are_owner_only():
    for mode, bot in (("readonly", False), ("full", True)):
        result, setter = run({"op": "get_model", "id": "one"}, mode=mode, for_bot=bot)
        assert result.startswith("ERROR:")
        setter.assert_not_awaited()


def test_read_and_write_one_session():
    result, setter = run({"op": "set_model", "id": "one", "provider": "openai-oauth", "model": "gpt-6.1-terra"})
    data = json.loads(result)
    assert data["scope"] == "session" and data["pinned_model"] == "gpt-6.1-terra"
    setter.assert_awaited_once_with("one", "openai-oauth", "gpt-6.1-terra")


def test_rejects_missing_session_core_and_busy():
    args = {"op": "set_model", "id": "one", "provider": "openai-oauth", "model": "gpt-6.1-terra"}
    for changes, options in (({"id": "missing"}, {}), ({}, {"core": True}), ({}, {"busy": True}), ({"model": ""}, {})):
        result, setter = run({**args, **changes}, **options)
        assert result.startswith("ERROR:")
        setter.assert_not_awaited()


def test_wrong_brain_never_writes():
    with patch.object(Store, 'get_session', return_value={'id': 'one', 'brain': 'other', 'channel': 'web'}):
        result, setter = run({'op': 'set_model', 'id': 'one', 'provider': 'openai-oauth', 'model': 'gpt-6.1-terra'})
    assert result.startswith('ERROR:')
    setter.assert_not_awaited()


def test_get_does_not_write():
    result, setter = run({'op': 'get_model', 'id': 'one'})
    assert json.loads(result)['route']['model'] == 'gpt-6.1-terra'
    setter.assert_not_awaited()


def _run_meta(args, meta, setter_result=None):
    setter = AsyncMock(return_value=setter_result or {"ok": True})
    host = {"brain_keys": lambda brain: ["brain-a"], "model_get": lambda sid: meta,
            "model_set": setter, "is_core": lambda channel: channel == "agent:javis-core"}
    with patch.object(ct, "_HOST", host), patch.object(ct, "_brain", return_value="brain-a"), \
         patch.object(ct.chat_bridge, "_store", return_value=Store()), \
         patch.object(ct.chat_bridge, "_dang_chay", return_value=False):
        return json.loads(asyncio.run(ct.call(args, "brain-a", "full"))), setter


def test_fallback_route_is_warned():
    meta = {"pinned_provider": "openai-oauth", "pinned_model": "gpt-6.1-terra", "pin_ok": True,
            "route": {"provider": "antigravity-cli", "model": "gemini-4-hydrogen-medium", "fallback": True}}
    data, _ = _run_meta({"op": "set_model", "id": "one", "provider": "openai-oauth", "model": "gpt-6.1-terra"}, meta)
    assert data["ok"] and "warning" in data


def test_matching_route_has_no_warning():
    meta = {"pinned_provider": "openai-oauth", "pinned_model": "gpt-6.1-terra", "pin_ok": True,
            "route": {"provider": "openai-oauth", "model": "gpt-6.1-terra", "fallback": False}}
    data, _ = _run_meta({"op": "get_model", "id": "one"}, meta)
    assert data["ok"] and "warning" not in data


def test_clear_model_passes_empty_pair():
    meta = {"pinned_provider": None, "pinned_model": None, "route": {"provider": "codex", "model": "gpt-6-astra"}}
    data, setter = _run_meta({"op": "clear_model", "id": "one"}, meta)
    setter.assert_awaited_once_with("one", "", "")
    assert data["ok"] and data["pinned_model"] is None and "warning" not in data


def test_core_tab_gets_core_error():
    with patch.object(Store, "get_session", return_value={"id": "one", "brain": "brain-a", "channel": "agent:javis-core"}):
        setter = AsyncMock()
        host = {"brain_keys": lambda b: ["brain-a"], "model_get": lambda s: {}, "model_set": setter, "is_core": lambda c: c == "agent:javis-core"}
        with patch.object(ct, "_HOST", host), patch.object(ct, "_brain", return_value="brain-a"), \
             patch.object(ct.chat_bridge, "_store", return_value=Store()):
            result = asyncio.run(ct.call({"op": "set_model", "id": "one", "provider": "x", "model": "y"}, "brain-a", "full"))
    assert "Core" in result
    setter.assert_not_awaited()


def test_create_only_makes_tab_without_sending(tmp_path):
    from sessions import SessionStore
    store = SessionStore(tmp_path / "s.db")
    host = {"brain_keys": lambda b: ["brain-a"], "notify": AsyncMock()}
    with patch.object(ct, "_HOST", host), patch.object(ct, "_brain", return_value="brain-a"), \
         patch.object(ct.chat_bridge, "_store", return_value=store), \
         patch.object(ct.chat_bridge, "gui", new=AsyncMock()) as send:
        data = json.loads(asyncio.run(ct.call({"op": "create", "title": "Tab Terra"}, "brain-a", "full")))
    row = store.get_session(data["id"])
    assert data["ok"] and row["brain"] == "brain-a" and row["title"] == "Tab Terra" and row["channel"] == "web"
    send.assert_not_awaited()
    assert store.get_messages(data["id"]) == []
