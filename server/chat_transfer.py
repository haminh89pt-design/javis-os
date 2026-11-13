"""Owner-authorized transfers between existing Javis chats, using the normal chat bridge."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path

import brain_label
import chat_bridge
import luot_dang_chay
from config import STATE_DIR

FILE = STATE_DIR / "chat-transfers.json"
SOURCE = "Javis transfer"
TIMEOUT = 3600
_HOST = {}
_TASKS = {}

PROPS = {
    "op": {"type": "string", "enum": ["find", "send", "result"]},
    "brain": {"type": "string", "description": "Exact brain folder, display name or path."},
    "query": {"type": "string", "description": "Chat title; accents ignored. Used by find/send."},
    "id": {"type": "string", "description": "Chat id returned by find; preferred when titles repeat."},
    "message": {"type": "string"},
    "return_result": {"type": "boolean", "description": "Send the result back to the originating chat (default false)."},
    "source_chat": {"type": "string", "description": "Current channel id from conversation context, e.g. web:<id> or Telegram chat_id. Required if several chats are active."},
    "request_id": {"type": "string", "description": "Reuse the same id to retry send without sending twice; also used by result."},
}
DESCRIPTION = (
    "Chuyển tin giữa các tab chat Javis. Tìm brain và tab: op=find brain=Sunny query=Học phí. "
    "Gửi cho AI xử lý: op=send brain=Sunny id=<mã tab> message=...; return_result=true để "
    "máy chủ tự trả kết quả về ĐÚNG kênh đang hỏi (Telegram/web). "
    "Trùng tên thì chọn id, không đoán. op=result request_id=... xem trạng thái và kết quả. "
    "Chỉ dùng khi chủ yêu cầu chuyển tin. Không chuyển tiếp từ lượt do tab khác gửi sang. "
    "Chỉ Toàn quyền; tab đang bận thì trả lỗi busy."
)


def gan(brains_dir, brain_keys, notify):
    _HOST.update(brains_dir=brains_dir, brain_keys=brain_keys, notify=notify)


def _load():
    if not FILE.exists():
        return {}
    data = json.loads(FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("invalid chat transfer store")
    return data


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)


def _update(rid, **fields):
    data = _load()
    data[rid].update(fields)
    _save(data)
    return data[rid]


def _brain(value, current):
    want = str(value or current or "").strip()
    base = Path(_HOST["brains_dir"]())
    choices = [p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")]
    matches = [p for p in choices if chat_bridge._gap(want) in
               (chat_bridge._gap(p.name), chat_bridge._gap(brain_label.display(p)))
               or want in (str(p), str(p.resolve()), "path:" + str(p.resolve()))]
    if len(matches) != 1:
        raise ValueError("brain not found or ambiguous; specify its exact folder/path")
    return str(matches[0].resolve())


def _card(row, brain):
    return {**chat_bridge._the(row), "brain": brain}


def _find(brain, query):
    rows = chat_bridge._store().list_sessions(
        brain=_HOST["brain_keys"](brain), channel="*", limit=1001)
    words = chat_bridge._gap(query).split()
    return [_card(r, brain) for r in rows if chat_bridge.gui_duoc(r.get("channel"))
            and all(w in chat_bridge._gap(r.get("title")) for w in words)], len(rows) > 1000


def _origin(vault, source_chat):
    turn = luot_dang_chay.doan_luot(vault, chat_id=source_chat)
    if not turn:
        raise ValueError("cannot identify the active source chat; supply source_chat from conversation context")
    incoming = any("web:" + x["id"] == turn["chat_id"] and x["status"] in ("sending", "running")
                   for x in _load().values())
    if incoming or chat_bridge.nguon_cua(turn.get("user_text") or "") == SOURCE:
        raise ValueError("a transferred turn cannot transfer to another chat")
    return turn["chat_id"]


async def _watch(rid):
    try:
        item = _load()[rid]
        if item["status"] == "running":
            while True:
                result = await chat_bridge.ket_qua(item["id"], item["after_id"], 25)
                if result.get("status") != "running":
                    item = _update(rid, status="done" if result.get("status") == "done" else "failed",
                                   result=result)
                    break
                if time.time() - item["created"] >= TIMEOUT:
                    item = _update(rid, status="timeout", result={"error": "Timed out waiting for the target chat; its turn may still be running."})
                    break
        if item.get("reply_to") and not item.get("reported"):
            result = item.get("result") or {}
            body = result.get("answer") or result.get("error") or result.get("hint") or item["status"]
            text = f"{brain_label.display(item['brain'])} / {item['title']}:\n\n{body}"
            ok, err = await _HOST["notify"](item["reply_to"], text, kind="answer", label="Chat transfer",
                                           source="chat-transfer", brain=item["source_brain"],
                                           dedup="chat-transfer:" + rid)
            _update(rid, reported=bool(ok), report_error=err or "")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Keep the receipt and surface the failure through result; never resend the message.
        item = _update(rid, status="failed", error=f"{type(exc).__name__}: {exc}")
        if item.get("reply_to"):
            try:
                ok, err = await _HOST["notify"](
                    item["reply_to"], f"Chat transfer {rid} failed: {item['error']}",
                    kind="answer", label="Chat transfer", source="chat-transfer",
                    brain=item["source_brain"], dedup="chat-transfer-error:" + rid)
                _update(rid, reported=bool(ok), report_error=err or "")
            except Exception as report_exc:
                _update(rid, report_error=str(report_exc))
    finally:
        _TASKS.pop(rid, None)


def _start(rid):
    if rid not in _TASKS:
        _TASKS[rid] = asyncio.create_task(_watch(rid))


async def resume():
    """After a restart, report interrupted transfers rather than silently sending them again."""
    for rid, item in _load().items():
        if item["status"] in ("sending", "running"):
            _update(rid, status="interrupted", result={"error": "Javis restarted before the transfer completed. Check the target chat before retrying."})
        if item.get("reply_to") and not item.get("reported"):
            _start(rid)


async def call(args, vault, mode, for_bot=False):
    if for_bot or mode != "full":
        return "ERROR: chat transfer is owner-only and requires Full access"
    if not _HOST:
        return "ERROR: chat transfer is not ready"
    a = args or {}
    try:
        op = a.get("op")
        if op == "result":
            item = _load().get(str(a.get("request_id") or ""))
            if not item or luot_dang_chay._chuan(item["source_brain"]) != luot_dang_chay._chuan(vault):
                raise ValueError("transfer not found in this source brain")
            return json.dumps({"ok": True, **item}, ensure_ascii=False)
        brain = _brain(a.get("brain"), vault)
        if op == "find":
            found, truncated = _find(brain, a.get("query") or "")
            return json.dumps({"ok": True, "results": found[:30], "truncated": truncated or len(found) > 30}, ensure_ascii=False)
        if op != "send":
            raise ValueError("op must be find, send or result")
        origin = _origin(vault, str(a.get("source_chat") or ""))
        message = str(a.get("message") or "").strip()
        if not message or len(message) > chat_bridge.MAX_TIN:
            raise ValueError(f"message must contain 1-{chat_bridge.MAX_TIN} characters")
        rid = str(a.get("request_id") or uuid.uuid4().hex)
        if len(rid) > 128:
            raise ValueError("request_id must be at most 128 characters")
        data = _load()
        old = data.get(rid)
        if old:
            if (old["source_chat"] != origin or old["source_brain"] != str(vault)
                    or old["brain"] != brain or old["message"] != message
                    or (a.get("id") and old["id"] != a["id"])
                    or bool(old.get("reply_to")) != bool(a.get("return_result"))):
                raise ValueError("request_id already belongs to a different transfer")
            return json.dumps({"ok": old["status"] != "rejected", "replayed": True, **old}, ensure_ascii=False)
        sid = str(a.get("id") or "")
        if not sid:
            found, truncated = _find(brain, a.get("query") or "")
            if not str(a.get("query") or "").strip() or len(found) != 1 or truncated:
                raise ValueError("chat title missing, not found or ambiguous; use find then specify id")
            sid = found[0]["id"]
        row = chat_bridge._store().get_session(sid) or {}
        if (not row or row.get("archived") or not chat_bridge.gui_duoc(row.get("channel"))
                or row.get("brain") not in _HOST["brain_keys"](brain)):
            raise ValueError("target chat not found in the specified brain")
        if origin == "web:" + sid:
            raise ValueError("cannot transfer to the source chat")
        if chat_bridge._dang_chay(sid) or any(x["id"] == sid and x["status"] in ("sending", "running") for x in data.values()):
            raise ValueError("target chat is busy; retry after its turn finishes")
        # Persist before dispatch: a retry after an uncertain transport failure cannot send twice.
        data[rid] = {"request_id": rid, "id": sid, "title": row.get("title") or "",
                     "brain": brain, "source_brain": str(vault), "source_chat": origin,
                     "reply_to": origin if a.get("return_result") else "", "message": message,
                     "created": time.time(), "status": "sending"}
        _save(data)
        try:
            ack = await chat_bridge.gui(sid, message, SOURCE)
        except Exception as exc:
            _update(rid, status="uncertain", error=str(exc))
            raise ValueError(f"dispatch outcome uncertain (request_id={rid}); inspect result/target before retrying with a new request_id") from exc
        if not ack.get("ok"):
            _update(rid, status="rejected", error=ack.get("error"))
            raise ValueError(f"request_id={rid}: " + str(ack.get("error") or "target rejected the message"))
        item = _update(rid, status="running", after_id=ack["after_id"], accepted=True)
        _start(rid)
        return json.dumps({"ok": True, **item}, ensure_ascii=False)
    except (ValueError, OSError, KeyError) as exc:
        return "ERROR: " + str(exc)
