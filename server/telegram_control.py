"""Owner Telegram controls: scoped tab pins, transfer receipts and measured latency."""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import statistics
import time
from collections import deque
from pathlib import Path

import brain_label
import chat_bridge
import chat_transfer
import turn_context
from config import STATE_DIR

PIN_FILE = STATE_DIR / "telegram-tab-pins.json"
_REFS = {}
_TIMINGS = deque(maxlen=500)
_CARDS = {}
LABELS = {"queued": "Đã nhận, đang xếp hàng", "sending": "Đang chuyển tin",
          "running": "Đang chạy", "done": "Đã xong", "cancelled": "Đã dừng",
          "failed": "Bị kẹt", "rejected": "Chưa được nhận", "uncertain": "Chưa xác minh đã nhận",
          "interrupted": "Bị ngắt khi khởi động lại", "timeout": "Quá thời gian theo dõi"}
STATUS_ICONS = {"queued": "🕒", "sending": "📤", "running": "⏳", "done": "✅",
                "cancelled": "⏹", "failed": "❌", "rejected": "🚫", "uncertain": "❓",
                "interrupted": "⚡", "timeout": "⌛"}


def _key(chat, brain):
    return str(chat) + "|" + str(Path(brain).resolve()).casefold()


def _pins():
    if not PIN_FILE.exists():
        return {}
    return json.loads(PIN_FILE.read_text(encoding="utf-8"))


def pin(chat, brain):
    return _pins().get(_key(chat, brain))


def set_pin(chat, brain, target=None):
    data = _pins()
    if target:
        _target(target)
        data[_key(chat, brain)] = target
    else:
        data.pop(_key(chat, brain), None)
    PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PIN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PIN_FILE)


def _target(target):
    row = chat_bridge._store().get_session(target["id"]) or {}
    if (not row or row.get("archived") or (row.get("channel") or "web") != "web"
            or row.get("brain") not in chat_transfer._HOST["brain_keys"](target["brain"])):
        raise ValueError("Tab đích không còn hợp lệ. Dùng /tabs để chọn lại hoặc /tabs off để bỏ ghim.")
    return row


def _ref(chat, brain, action, value):
    now = time.monotonic()
    for k, v in list(_REFS.items()):
        if v[0] < now:
            _REFS.pop(k, None)
    if len(_REFS) >= 2000:
        _REFS.pop(next(iter(_REFS)))
    token = secrets.token_hex(8)
    _REFS[token] = (now + 3600, _key(chat, brain), action, value)
    return "tc:ref:" + token


async def header(chat, brain, target=None):
    target = target or pin(chat, brain)
    if not target:
        return "📌 **Chưa ghim tab đích.**\nChọn một tab bên dưới (hoặc `/tabs`) để gửi tin tiếp vào hội thoại trên máy."
    row = _target(target)
    meta = await asyncio.to_thread(chat_transfer._HOST["model_get"], target["id"])
    route = (meta or {}).get("route") or {}
    model = route.get("model") or row.get("pinned_model") or "chưa xác định"
    provider = route.get("provider") or row.get("pinned_provider") or ""
    route_txt = f"{provider} / {model}" if provider else model
    rsn = route.get("reasoning") or "?"
    return (
        "**📌 Đang ghim tab web**\n"
        f"> 🧠 **Brain:** {brain_label.display(target['brain'])}\n"
        f"> 💬 **Tab:** {row.get('title') or target['id']}\n"
        f"> 🤖 **Model dự kiến:** `{route_txt}` ({rsn})\n"
        "> 📥 **Kết quả:** trả về khung Telegram này\n"
        "_Tin nhắn tiếp theo sẽ tới tab này; `/tabs off` để bỏ ghim._"
    )


async def tabs(chat, brain, query="", brains=None):
    if query.strip().lower() in ("off", "tat", "bỏ ghim"):
        set_pin(chat, brain)
        return {"reply": "🔓 Đã bỏ ghim tab. Tin nhắn tiếp theo được xử lý trực tiếp tại Telegram."}
    target_brain = chat_transfer._brain(query.strip(), brain) if query.strip() else brain
    found, truncated = chat_transfer._find(target_brain, "")
    store = chat_bridge._store()
    cur_pin = pin(chat, brain)
    cur_pin_id = str((cur_pin or {}).get("id") or "")
    rows = []
    summaries = []
    for r in found:
        raw_row = store.get_session(r["id"]) or {}
        if raw_row.get("channel", "web") != "web":
            continue
        rows.append(r)
        if len(summaries) < 12:
            title = (r.get("title") or r["id"])[:55]
            short_id = str(r["id"])[:12]
            busy = bool(r.get("busy") or r.get("dang_chay"))
            status = "🟠 đang chạy" if busy else "🟢 rảnh"
            mdl = raw_row.get("pinned_model") or raw_row.get("model") or r.get("model") or raw_row.get("engine") or "mặc định"
            mark = "📌 " if str(r["id"]) == cur_pin_id else ""
            summaries.append(f"- {mark}**{title}** (`{short_id}` · {status} · `{mdl}`)")
    buttons = [[{"text": (r.get("title") or r["id"])[:55], "callback_data": _ref(
        chat, brain, "pin", {"id": r["id"], "brain": target_brain})}] for r in rows[:20]]
    # Pack brain switcher buttons into 2 columns to keep mobile keyboard compact.
    try:
        target_resolved = str(Path(target_brain).resolve()).casefold()
    except Exception:
        target_resolved = str(target_brain).casefold()
    b_row = []
    for b in (brains or []):
        try:
            is_cur_b = str(Path(b["path"]).resolve()).casefold() == target_resolved
        except Exception:
            is_cur_b = False
        prefix = "✓ " if is_cur_b else "🧠 "
        b_lbl = (prefix + str(b.get("label") or b["name"]))[:24]
        b_row.append({"text": b_lbl, "callback_data": _ref(chat, brain, "brain", (b["path"], brains))})
        if len(b_row) == 2:
            buttons.append(b_row)
            b_row = []
    if b_row:
        buttons.append(b_row)
    if cur_pin:
        buttons.append([{"text": "🔓 Bỏ ghim tab", "callback_data": _ref(chat, brain, "unpin", None)}])
    try:
        current = await header(chat, brain)
    except ValueError as exc:
        current = str(exc)
    list_block = ("\n" + "\n".join(summaries)) if summaries else "\n_(Chưa có tab web nào.)_"
    return {"reply": current + f"\n\n**Chọn tab trong {brain_label.display(target_brain)}:**" + list_block
            + ("\n_Chỉ hiện 20 tab gần đây._" if truncated or len(rows) > 20 else ""),
            "reply_markup": {"inline_keyboard": buttons}}


def receipt(chat, brain, rid, *, result=False):
    item = chat_transfer.owned(rid, brain, chat)
    stopping = bool(item.get("stop_requested") and item["status"] == "running")
    icon = "⏹" if stopping else STATUS_ICONS.get(item["status"], "📌")
    state = "Đang yêu cầu dừng" if stopping else LABELS.get(item["status"], item["status"])
    meta_lines = [
        f"> 🧠 **Brain:** {brain_label.display(item['brain'])}",
        f"> 💬 **Tab:** {item['title']}",
        f"> 🆔 **Việc:** `{rid[:12]}` · Kết quả: khung Telegram này",
    ]
    if item.get("route_label"):
        meta_lines.append(f"> 🤖 **Model dự kiến:** `{item['route_label']}`")
    if item.get("finished") and item.get("started"):
        meta_lines.append(f"> ⏱ **Thời gian:** {item['finished'] - item['started']:.1f}s")
    text = f"**{icon} {state}**\n" + "\n".join(meta_lines)
    if item.get("cancel_error"):
        text += "\n\n⚠ " + item["cancel_error"]
    detail = item.get("result") or {}
    if detail.get("error"):
        text += "\n\n⚠ " + str(detail["error"])[:700]
    if result:
        answer = detail.get("answer") or "Chưa có kết quả hoàn tất."
        text += "\n\n" + str(answer)[:2700]
        if len(str(answer)) > 2700:
            text += "\n_(Bản đầy đủ được gửi riêng khi việc xong.)_"
    keys = [[{"text": "🔄 Cập nhật", "callback_data": _action(chat, brain, "refresh", rid)},
             {"text": "📄 Xem kết quả", "callback_data": _action(chat, brain, "result", rid)}]]
    if item["status"] in ("queued", "running"):
        keys.append([{"text": "⏹ Dừng việc này", "callback_data": _action(chat, brain, "stop", rid)}])
    return {"reply": text, "reply_markup": {"inline_keyboard": keys}}


def _action(chat, brain, action, rid):
    data = f"tc:{action}:{rid}"
    return data if len(data.encode("utf-8")) <= 64 else _ref(chat, brain, "receipt", (action, rid))


def work(chat, brain):
    items = [x for x in chat_transfer._load().values() if x["source_chat"] == str(chat)
             and _key(chat, x["source_brain"]) == _key(chat, brain)]
    items.sort(key=lambda x: x["created"], reverse=True)
    keys = []
    for x in items[:15]:
        icon = STATUS_ICONS.get(x["status"], "📌")
        lbl = LABELS.get(x["status"], x["status"])
        keys.append([{"text": f"{icon} {lbl}: {x['title']}"[:60],
                      "callback_data": _action(chat, brain, "refresh", x["request_id"])}])
    head = (f"**💼 Việc đã chuyển từ Telegram ({len(items)}):**\n_Chạm vào một mục để xem tiến độ hoặc kết quả._"
            if keys else "**💼 Việc tab**\nChưa có việc nào được chuyển sang tab web trong brain này.")
    return {"reply": head, "reply_markup": {"inline_keyboard": keys}}


def attach_card(bot, client, chat, mid, markup):
    """Refresh one accepted Telegram receipt in place; never infer delivery from a send attempt."""
    actions = []
    for row in (markup or {}).get("inline_keyboard", []):
        for b in row:
            parts = b.get("callback_data", "").split(":", 2)
            if len(parts) != 3 or parts[0] != "tc":
                continue
            if parts[1] == "ref":
                ref = _REFS.get(parts[2])
                if ref and ref[2] == "receipt":
                    actions.append(ref[3])
            else:
                actions.append((parts[1], parts[2]))
    refresh = [rid for action, rid in actions if action == "refresh"]
    if len(refresh) != 1 or ("result", refresh[0]) not in actions or not mid:
        return
    rid = refresh[0]
    item = chat_transfer._load().get(rid)
    if not item or item["source_chat"] != str(chat):
        return
    key = (str(chat), mid)
    if key in _CARDS:
        return

    async def update():
        last = None
        try:
            for _ in range(1800):
                await asyncio.sleep(2)
                current = chat_transfer.owned(rid, item["source_brain"], chat)
                state = (current["status"], bool(current.get("stop_requested")))
                if state != last:
                    card = receipt(chat, item["source_brain"], rid)
                    if hasattr(bot, "_edit_formatted"):
                        response = await asyncio.wait_for(
                            bot._edit_formatted(client, chat, mid, card["reply"], card["reply_markup"]),
                            timeout=10,
                        )
                    else:
                        response = await asyncio.wait_for(bot._tg_call(client, "editMessageText", {
                            "chat_id": chat, "message_id": mid, "text": card["reply"],
                            "reply_markup": card["reply_markup"]}), timeout=10)
                    if not response.get("ok") and "not modified" not in response.get("description", ""):
                        return
                    last = state
                if current["status"] not in ("queued", "sending", "running"):
                    return
        except (Exception, asyncio.CancelledError):
            # /work can recover every receipt even if this message was deleted or client closed.
            return
        finally:
            _CARDS.pop(key, None)
    _CARDS[key] = asyncio.create_task(update())


async def send(chat, brain, text, meta):
    target = pin(chat, brain)
    if not target:
        return None
    _target(target)
    # Deterministic on the originating Telegram message, including bot/process retries.
    mids = meta.get("message_id")
    if mids is None:
        raise ValueError("Thiếu mã tin Telegram; chưa gửi để tránh trùng việc.")
    rid = hashlib.sha256(f"telegram:{chat}:{brain}:{mids}".encode()).hexdigest()[:32]
    binding = turn_context.bind({"kenh": "telegram", "chat_id": str(chat), "sender_id": str(meta.get("user_id") or ""),
                                 "chat_type": meta.get("chat_type") or "private", "la_chu": True})
    try:
        raw = await chat_transfer.call({"op": "send", **target, "message": text, "source_chat": str(chat),
                                       "request_id": rid, "return_result": True, "queue_if_busy": True}, brain, "full")
    finally:
        turn_context.reset(binding)
    if raw.startswith("ERROR:"):
        raise ValueError(raw)
    item = json.loads(raw)
    if not item.get("request_id"):
        raise ValueError(str(item.get("error") or "Chưa nhận được biên nhận"))
    try:
        route = (await asyncio.to_thread(chat_transfer._HOST["model_get"], target["id"]) or {}).get("route") or {}
        chat_transfer._update(rid, route_label=f"{route.get('provider', '?')} / {route.get('model', '?')} ({route.get('reasoning', '?')})")
    except Exception:
        pass
    meta["_timing"] = {"engine": "transfer", "fast_path": True}
    return receipt(chat, brain, rid)


async def callback(data, chat, brain):
    try:
        _, op, value = data.split(":", 2)
        if op == "ref":
            ref = _REFS.get(value)
            if not ref or ref[0] < time.monotonic() or ref[1] != _key(chat, brain):
                raise ValueError("Nút đã cũ hoặc thuộc chat/brain khác. Dùng /tabs để mở lại.")
            _, _, action, target = ref
            if action == "receipt":
                return await callback(f"tc:{target[0]}:{target[1]}", chat, brain)
            elif action == "brain":
                if isinstance(target, tuple) and len(target) == 2:
                    b_path, b_list = target
                else:
                    b_path, b_list = target, None
                out = await tabs(chat, brain, b_path, brains=b_list)
            else:
                set_pin(chat, brain, target if action == "pin" else None)
                pin_kb = [[{"text": "📌 Đổi tab khác", "callback_data": "mn:go:main:tabs"},
                           {"text": "🏠 Menu", "callback_data": "mn:home"}]]
                if action == "pin":
                    pin_kb.insert(0, [{"text": "🔓 Bỏ ghim tab", "callback_data": _ref(chat, brain, "unpin", None)}])
                out = {"reply": await header(chat, brain), "reply_markup": {"inline_keyboard": pin_kb}}
        else:
            item = chat_transfer.owned(value, brain, chat)
            note = ""
            if op == "stop":
                item = chat_transfer.cancel(value, brain, chat)
                note = item.get("cancel_error") or ""
            if op not in ("stop", "refresh", "result"):
                raise ValueError("Nút không hợp lệ")
            out = receipt(chat, brain, value, result=op == "result")
            if note:
                out["reply"] += "\n" + note
        return {"text": out["reply"], "reply_markup": out.get("reply_markup"), "alert": ""}
    except (ValueError, KeyError, OSError) as exc:
        return {"alert": str(exc)[:180]}


def timing(chat, kind, **metrics):
    _TIMINGS.append({"chat": str(chat), "kind": kind, "at": time.time(), **metrics})


def latency(chat):
    lines = ["Độ trễ đo từ lần khởi động này (trung vị / p95):"]
    labels = {"delivery_ms": "Telegram → máy", "queue_ms": "Chờ lượt", "before_engine_ms": "Chuẩn bị",
              "first_event_ms": "Chờ sự kiện đầu", "engine_ms": "Xử lý", "tools_ms": "Gọi công cụ",
              "send_ms": "Trả kết quả", "total_ms": "Tổng"}
    for kind, label in (("turn", "Lượt AI"), ("transfer", "Biên nhận chuyển việc, chưa gồm chạy tab"), ("command", "Lệnh trực tiếp")):
        rows = [x for x in _TIMINGS if x["chat"] == str(chat) and x["kind"] == kind][-50:]
        if not rows:
            continue
        lines.append(f"\n{label}: {len(rows)} mẫu")
        for field, title in labels.items():
            vals = sorted(float(x[field]) for x in rows if isinstance(x.get(field), (int, float)))
            if vals:
                lines.append(f"- {title}: {statistics.median(vals):.0f} / {vals[min(len(vals)-1, int(0.95*len(vals)))]:.0f} ms")
    if len(lines) == 1:
        lines.append("Chưa đủ mẫu; không suy từ cấu hình model.")
    lines.append("Thời gian công cụ nằm trong thời gian xử lý, không cộng thêm. Thời gian tab đích xem trên thẻ việc.")
    return {"reply": "\n".join(lines)}
