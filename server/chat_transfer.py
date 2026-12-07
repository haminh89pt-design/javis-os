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
import turn_context
from config import STATE_DIR

FILE = STATE_DIR / "chat-transfers.json"
SOURCE = "Javis transfer"
TIMEOUT = 3600
_DELIVERABLE_CHANNELS = frozenset({"telegram", "zalo", "slack", "whatsapp", "discord", "lark"})
_HOST = {}
_TASKS = {}
_JOBS = {}

PROPS = {
    "op": {"type": "string", "enum": ["find", "create", "send", "create_and_send", "result", "cancel", "get_model", "set_model", "clear_model", "set_effort", "clear_effort"]},
    "queue_if_busy": {"type": "boolean", "description": "Queue behind the current turn; never steer it. Default false."},
    "brain": {"type": "string", "description": "Exact brain folder, display name or path."},
    "query": {"type": "string", "description": "Chat title; accents ignored. Used by find/send."},
    "id": {"type": "string", "description": "Chat id returned by find; preferred when titles repeat."},
    "title": {"type": "string", "description": "Title for a newly created tab when create_if_missing=true or op=create_and_send."},
    "create_if_missing": {"type": "boolean", "description": "Create a new web chat tab in the target brain when no matching tab is found (default false)."},
    "message": {"type": "string"},
    "return_result": {"type": "boolean", "description": "Send the result back to the originating chat (default false)."},
    "source_chat": {"type": "string", "description": "Current channel id from conversation context, e.g. web:<id>, Telegram chat_id (with or without telegram: prefix), or zalo:<id>. Required if several chats are active."},
    "request_id": {"type": "string", "description": "Reuse the same id to retry send without sending twice; also used by result."},
    "provider": {"type": "string", "description": "Exact provider ID for set_model."},
    "model": {"type": "string", "description": "Exact model ID for set_model."},
    "effort": {"type": "string", "enum": ["off", "low", "medium", "high", "xhigh", "ultra"],
               "description": "Required for set_effort. Persists only in the specified ordinary web tab."},
}
DESCRIPTION = (
    "Set reasoning for an ordinary web tab: op=set_effort brain=... id=... effort=high. "
    "op=clear_effort restores the provider default; get_model reads pinned_reasoning and route.reasoning. "
    "Create a new tab with op=create, set its model, then set_effort before sending the first message. "
    "An effort override applies only on the pinned provider; fallback providers use their own defaults. "
    "clear_model clears both model and effort overrides. Engine-supported effort mapping still applies. "
    "Chuyển tin giữa các tab chat Javis. Tìm brain và tab: op=find brain=Sunny query=Học phí. "
    "Gửi cho AI xử lý: op=send brain=Sunny id=<mã tab> message=... (hoặc create_if_missing=true / "
    "op=create_and_send để tự mở tab mới trong brain đích); return_result=true để "
    "máy chủ tự trả kết quả về ĐÚNG kênh đang hỏi (Telegram/web). "
    "Trùng tên thì chọn id, không đoán. op=result request_id=... xem trạng thái và kết quả. "
    "op=create brain=... title=... chỉ tạo tab mới (không gửi tin) để ghim model trước lượt đầu. "
    "op=get_model / set_model / clear_model: truyền brain và id tab chính xác; set_model cần provider và model "
    "(phải có trong danh mục của provider), clear_model gỡ ghim về model mặc định. Kết quả có warning khi lượt sau "
    "sẽ chạy model khác model đã ghim (dự phòng/hết hạn mức). "
    "Từ chối đổi tab Core vì phạm vi có thể ảnh hưởng nhiều tab. Model chạy thật cần bằng chứng của lượt chạy. "
    "Chỉ dùng khi chủ yêu cầu chuyển tin hoặc xem/đổi model tab. Không chuyển tiếp từ lượt do tab khác gửi sang. "
    "Chỉ Toàn quyền; tab đang bận thì trả lỗi busy."
)


DESCRIPTION += (
    " queue_if_busy=true: xếp hàng khi tab bận, không nhập vào lượt cũ. "
    "op=cancel request_id=...: dừng đúng lượt đã chuyển hoặc huỷ đúng việc xếp hàng, không dừng lượt khác."
)


def gan(brains_dir, brain_keys, notify, model_get=None, model_set=None, is_core=None, cancel_job=None, effort_set=None):
    _HOST.update(brains_dir=brains_dir, brain_keys=brain_keys, notify=notify,
                 model_get=model_get, model_set=model_set, is_core=is_core, cancel_job=cancel_job, effort_set=effort_set)


def owned(rid, vault, origin):
    item = _load().get(str(rid))
    if (not item or luot_dang_chay._chuan(item["source_brain"]) != luot_dang_chay._chuan(vault)
            or item["source_chat"] != _normalize_source_chat(origin)):
        raise ValueError("transfer not found in this source chat")
    return item


def cancel(rid, vault, origin):
    item = owned(rid, vault, origin)
    if item["status"] == "queued":
        item = _update(rid, status="cancelled", result={"error": "Đã huỷ việc đang xếp hàng."})
        task = _TASKS.get(rid)
        if task:
            task.cancel()
        return item
    job = _JOBS.get(rid)
    current = chat_bridge._rt().get_job(item["id"])
    if item["status"] != "running" or job is None or current is not job or job.task.done():
        return {**item, "cancel_error": "Lượt này đã kết thúc hoặc không còn khớp; không dừng lượt khác."}
    if not _HOST.get("cancel_job"):
        raise ValueError("scoped cancellation is not available")
    _HOST["cancel_job"](item["id"], job)
    return _update(rid, stop_requested=True)


def _busy(sid, rid=""):
    return chat_bridge._dang_chay(sid) or any(
        k != rid and x["id"] == sid and x["status"] in ("sending", "running")
        for k, x in _load().items())


def _capture_end(rid, task):
    # Runs synchronously before a queued successor can dispatch.
    item = _load().get(rid)
    if item and item.get("status") == "running":
        _update(rid, end_id=chat_bridge._ma_cuoi(chat_bridge._store(), item["id"]))


async def _dispatch(rid):
    item = _load()[rid]
    row = chat_bridge._store().get_session(item["id"]) or {}
    if (not row or row.get("archived") or not chat_bridge.gui_duoc(row.get("channel"))
            or row.get("brain") not in _HOST["brain_keys"](item["brain"])):
        return _update(rid, status="failed", result={"error": "Tab đích đã đổi hoặc không còn tồn tại."})
    _update(rid, status="sending")
    try:
        ack = await chat_bridge.gui(item["id"], item["message"], SOURCE, idle_only=True)
    except asyncio.CancelledError:
        _update(rid, status="uncertain", result={"error": "Lượt gửi bị ngắt. Kiểm tra tab đích trước khi gửi lại; không tự phát lại tin."})
        _start(rid)
        raise
    except Exception as exc:
        return _update(rid, status="uncertain", result={"error": str(exc)})
    if not ack.get("ok"):
        return _update(rid, status="rejected", result={"error": ack.get("error") or "Target rejected message"})
    job = ack.get("job")
    item = _update(rid, status="running", after_id=ack["after_id"], accepted=True,
                   started=time.time())
    if job:
        _JOBS[rid] = job
        job.task.add_done_callback(lambda task: _capture_end(rid, task))
    return item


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


def _create_tab(brain, title):
    bkeys = _HOST["brain_keys"](brain)
    return chat_bridge._store().create_session(brain=bkeys[0] if bkeys else brain,
                                               title=str(title or "").strip()[:120] or "Chat mới", channel="web")


def _normalize_source_chat(value: str) -> str:
    """Normalize channel-prefixed chat ids to the canonical origin id."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    for prefix in ("telegram:", "tg:"):
        if low.startswith(prefix):
            return raw[len(prefix):].strip()
    if low.startswith("dashboard:"):
        rest = raw[len("dashboard:"):].strip()
        return f"web:{rest}" if rest else ""
    return raw


def _origin_from_turn_context() -> tuple[bool, str]:
    """Resolve (has_bound_context, canonical_origin) from turn_context if bound."""
    ctx = turn_context.current()
    if not isinstance(ctx, dict):
        return False, ""
    if not ctx.get("la_chu"):
        raise ValueError("chat transfer is owner-only and requires Full access")
    channel_name = str(ctx.get("kenh") or "").strip().lower()
    if channel_name == "dashboard":
        sid = str(ctx.get("session_id") or ctx.get("chat_id") or "").strip()
        return True, (f"web:{sid}" if sid else "")
    if channel_name in _DELIVERABLE_CHANNELS:
        cid = _normalize_source_chat(str(ctx.get("chat_id") or ""))
        if not cid or cid == "default":
            return True, ""
        if channel_name != "telegram" and ":" not in cid:
            cid = f"{channel_name}:{cid}"
        return True, cid
    return True, ""


def _origin(vault, source_chat):
    norm_source = _normalize_source_chat(source_chat)
    has_ctx, tc_origin = _origin_from_turn_context()
    if tc_origin:
        if norm_source and norm_source != tc_origin:
            raise ValueError("source_chat does not match the active source chat")
        origin = tc_origin
        turn = luot_dang_chay.doan_luot(vault, chat_id=origin)
    elif has_ctx:
        # Prevent an unsupported surface (e.g. CLI) from falling back to another active chat in the same brain.
        raise ValueError("cannot identify the active source chat; supply source_chat from conversation context")
    else:
        turn = luot_dang_chay.doan_luot(vault, chat_id=norm_source)
        if not turn:
            raise ValueError("cannot identify the active source chat; supply source_chat from conversation context")
        origin = turn["chat_id"]
    incoming = any("web:" + x["id"] == origin and x["status"] in ("sending", "running")
                   for x in _load().values())
    if incoming or (turn and chat_bridge.nguon_cua(turn.get("user_text") or "") == SOURCE):
        raise ValueError("a transferred turn cannot transfer to another chat")
    return origin


async def _watch(rid):
    try:
        item = _load()[rid]
        while item["status"] == "queued":
            older = any(x["id"] == item["id"] and x["status"] == "queued"
                        and x["created"] < item["created"] for x in _load().values())
            if time.time() - item["created"] >= TIMEOUT:
                item = _update(rid, status="timeout", result={"error": "Hết thời gian xếp hàng; chưa gửi tin."})
                break
            if not older and not _busy(item["id"], rid):
                item = await _dispatch(rid)
                break
            await asyncio.sleep(0.5)
            item = _load()[rid]
        if item["status"] == "running":
            job = _JOBS.get(rid)
            while job and not job.task.done() and time.time() - item["created"] < TIMEOUT:
                await asyncio.sleep(0.25)
            item = _load()[rid]
            if job and not job.task.done():
                item = _update(rid, status="timeout", result={"error": "Timed out; the target turn may still be running."})
            else:
                upper = item.get("end_id", chat_bridge._ma_cuoi(chat_bridge._store(), item["id"]))
                messages = chat_bridge._store().get_messages(item["id"])
                # A user correction can be steered into this same runtime job.
                # Its message must not cut off the job's eventual answer.
                answer = "\n\n".join(chat_bridge._sach(m) for m in messages
                                     if m.get("role") == "assistant" and item["after_id"] < int(m["id"]) <= upper)
                status = "cancelled" if item.get("stop_requested") else ("done" if answer.strip() else "failed")
                result = {"status": status, "answer": answer} if status == "done" else {
                    "status": status, "error": "Đã dừng việc này." if status == "cancelled" else "Lượt kết thúc chưa có câu trả lời."}
                item = _update(rid, status=status, result=result, finished=time.time())
        if item.get("reply_to") and not item.get("reported"):
            result = item.get("result") or {}
            body = result.get("answer") or result.get("error") or result.get("hint") or item["status"]
            text = f"{brain_label.display(item['brain'])} / {item['title']} (tab {item['id']}):\n\n{body}"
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
        _JOBS.pop(rid, None)


def _start(rid):
    if rid not in _TASKS:
        task = asyncio.create_task(_watch(rid))
        _TASKS[rid] = task
        def cleanup(done):
            if _TASKS.get(rid) is done:
                _TASKS.pop(rid, None)
        task.add_done_callback(cleanup)


async def resume():
    """After a restart, report interrupted transfers rather than silently sending them again."""
    for rid, item in _load().items():
        if item["status"] in ("queued", "sending", "running"):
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
        if op == "cancel":
            origin = _origin(vault, str(a.get("source_chat") or ""))
            return json.dumps({"ok": True, **cancel(str(a.get("request_id") or ""), vault, origin)}, ensure_ascii=False)
        if op == "result":
            item = _load().get(str(a.get("request_id") or ""))
            if not item or luot_dang_chay._chuan(item["source_brain"]) != luot_dang_chay._chuan(vault):
                raise ValueError("transfer not found in this source brain")
            bound, origin = _origin_from_turn_context()
            if bound and (not origin or item["source_chat"] != origin):
                raise ValueError("transfer not found in this source chat")
            return json.dumps({"ok": True, **item}, ensure_ascii=False)
        brain = _brain(a.get("brain"), vault)
        if op == "find":
            found, truncated = _find(brain, a.get("query") or "")
            return json.dumps({"ok": True, "results": found[:30], "truncated": truncated or len(found) > 30}, ensure_ascii=False)
        if op == "create":
            sid = _create_tab(brain, a.get("title") or a.get("query"))
            row = chat_bridge._store().get_session(sid) or {}
            return json.dumps({"ok": bool(row), "id": sid, "title": row.get("title") or "", "brain": brain,
                               "created_tab": True}, ensure_ascii=False)
        if op in ("get_model", "set_model", "clear_model", "set_effort", "clear_effort"):
            result, want = None, None
            sid = str(a.get("id") or "").strip()
            row = chat_bridge._store().get_session(sid) if sid else None
            if not row or row.get("archived") or row.get("brain") not in _HOST["brain_keys"](brain):
                raise ValueError("target chat not found in the specified brain")
            if not _HOST.get("model_get") or not _HOST.get("model_set") or not _HOST.get("is_core"):
                raise ValueError("model controls are not ready")
            if _HOST["is_core"](row.get("channel")):
                raise ValueError("Core chat model is shared; this tool only handles individual chats")
            if (row.get("channel") or "web") != "web":
                raise ValueError("only ordinary web chats can be changed")
            if op in ("set_effort", "clear_effort"):
                if not _HOST.get("effort_set"):
                    raise ValueError("effort controls are not ready")
                if chat_bridge._dang_chay(sid):
                    raise ValueError("target chat is busy")
                level = a.get("effort") if op == "set_effort" else ""
                from engine import REASONING_LEVELS
                if op == "set_effort" and level not in REASONING_LEVELS:
                    raise ValueError("valid effort is required")
                result = await _HOST["effort_set"](sid, level)
                if not isinstance(result, dict):
                    raise ValueError("effort change returned an invalid receipt")
                if not result.get("ok"):
                    return json.dumps({**result, "id": sid}, ensure_ascii=False)
            elif op != "get_model":
                provider = str(a.get("provider") or "").strip() if op == "set_model" else ""
                model = str(a.get("model") or "").strip() if op == "set_model" else ""
                if op == "set_model" and (not provider or not model):
                    raise ValueError("provider and model are required")
                want = (provider or None, model or None)
                if chat_bridge._dang_chay(sid):
                    raise ValueError("target chat is busy")
                result = await _HOST["model_set"](sid, provider, model)
                if not isinstance(result, dict):
                    raise ValueError("model change returned an invalid receipt")
                if not result.get("ok"):
                    return json.dumps({**result, "id": sid}, ensure_ascii=False)
            try:
                meta = await asyncio.to_thread(_HOST["model_get"], sid)
            except Exception:
                meta = None
            if not isinstance(meta, dict):
                if result is not None:
                    return json.dumps({**result, "id": sid, "route_available": False}, ensure_ascii=False)
                raise ValueError("cannot read model state")
            if op in ("set_effort", "clear_effort") and meta.get("pinned_reasoning") != (level or None):
                return json.dumps({**result, "ok": False, "verified": False, "id": sid,
                                   "error": "effort changed after save; inspect before retrying"}, ensure_ascii=False)
            pinned = (meta.get("pinned_provider") or None, meta.get("pinned_model") or None)
            if want is not None and pinned != want:
                return json.dumps({**result, "ok": False, "verified": False, "id": sid,
                                   "error": "model changed after save; inspect before retrying"}, ensure_ascii=False)
            route = meta.get("route") if isinstance(meta.get("route"), dict) else {}
            out = {**(result or {}), "ok": True, "id": sid, "title": row.get("title") or "",
                   "scope": "session", "pinned_provider": pinned[0], "pinned_model": pinned[1],
                   "pinned_reasoning": meta.get("pinned_reasoning"),
                   "pin_ok": meta.get("pin_ok"), "route": meta.get("route"),
                   "note": "route predicts the next turn, not proof of execution"}
            if pinned[0] and (meta.get("pin_ok") is False or route.get("fallback")
                              or (route.get("model") and route.get("model") != pinned[1])):
                out["warning"] = (f"next turn is predicted to run {route.get('provider') or '?'} / "
                                  f"{route.get('model') or '?'}, not the pinned model (fallback, quota or missing key)")
            return json.dumps(out, ensure_ascii=False)
        if op not in ("send", "create_and_send"):
            raise ValueError("op must be find, send, create_and_send or result")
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
        create_new = (op == "create_and_send") or bool(a.get("create_if_missing"))
        created_tab = False
        if not sid:
            q_str = str(a.get("query") or "").strip()
            if op == "create_and_send":
                tab_title = str(a.get("title") or q_str or message[:60]).strip()[:120] or "Chat mới"
                sid = _create_tab(brain, tab_title)
                created_tab = True
            elif q_str:
                found, truncated = _find(brain, q_str)
                if len(found) == 1 and not truncated:
                    sid = found[0]["id"]
                elif len(found) == 0 and create_new:
                    tab_title = str(a.get("title") or q_str or message[:60]).strip()[:120] or "Chat mới"
                    sid = _create_tab(brain, tab_title)
                    created_tab = True
                else:
                    raise ValueError("chat title missing, not found or ambiguous; use find then specify id")
            elif create_new:
                tab_title = str(a.get("title") or message[:60]).strip()[:120] or "Chat mới"
                sid = _create_tab(brain, tab_title)
                created_tab = True
            else:
                raise ValueError("chat title missing, not found or ambiguous; use find then specify id")
        row = chat_bridge._store().get_session(sid) or {}
        if (not row or row.get("archived") or not chat_bridge.gui_duoc(row.get("channel"))
                or row.get("brain") not in _HOST["brain_keys"](brain)):
            raise ValueError("target chat not found in the specified brain")
        if origin == "web:" + sid:
            raise ValueError("cannot transfer to the source chat")
        busy = _busy(sid) or any(x["id"] == sid and x["status"] == "queued" for x in data.values())
        if busy and not a.get("queue_if_busy"):
            raise ValueError("target chat is busy; retry after its turn finishes")
        # Persist before dispatch: a retry after an uncertain transport failure cannot send twice.
        data[rid] = {"request_id": rid, "id": sid, "title": row.get("title") or "",
                     "brain": brain, "source_brain": str(vault), "source_chat": origin,
                     "reply_to": origin if a.get("return_result") else "", "message": message,
                     "created_tab": created_tab, "created": time.time(), "status": "queued" if busy else "sending"}
        _save(data)
        item = data[rid] if busy else await _dispatch(rid)
        _start(rid)
        if item["status"] not in ("queued", "running"):
            raise ValueError(f"request_id={rid}: {item['status']}: " + str((item.get("result") or {}).get("error") or "Target did not accept message"))
        return json.dumps({"ok": item["status"] in ("queued", "running"), **item}, ensure_ascii=False)
    except (ValueError, OSError, KeyError) as exc:
        return "ERROR: " + str(exc)
