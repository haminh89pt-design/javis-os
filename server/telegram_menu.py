"""Owner Telegram Control Panel (/menu): streamlined 1-tap hub + compact system page."""
from __future__ import annotations

import asyncio
import secrets
import time
from pathlib import Path

import brain_label
import chat_transfer
import telegram_control

CAT_LABELS = {
    "sys": "Hệ thống",
}

CAT_ALIASES = {
    "sys": "sys",
    "system": "sys",
    "hethong": "sys",
    "he-thong": "sys",
}

ACTION_COMMANDS = {
    ("main", "tabs"): ("tabs", ""),
    ("main", "work"): ("work", ""),
    ("main", "tasks"): ("tasks", ""),
    ("main", "loops"): ("loops", ""),
    ("main", "model"): ("model", ""),
    ("main", "brain"): ("brain", ""),
    ("main", "files"): ("files", ""),
    ("main", "status"): ("status", ""),
    ("sys", "connections"): ("connections", ""),
    ("sys", "settings"): ("settings", ""),
    ("sys", "stop"): ("stop", ""),
    ("sys", "restart"): ("restart", ""),
}

_HOST: dict = {}
_REFS: dict[str, tuple[float, str, str]] = {}
_REF_TTL_S = 3600.0
_MAX_EDIT_CHARS = 3900


def register_host(host: dict) -> None:
    """Register main-module callbacks and store accessors for menu views."""
    _HOST.clear()
    _HOST.update(host or {})


def _scope_key(chat: str, brain: str) -> str:
    return f"{chat}|{Path(brain).resolve()}".casefold()


def _ref_put(chat: str, brain: str, slug: str) -> str:
    now = time.monotonic()
    for k in [k for k, v in _REFS.items() if v[0] < now]:
        _REFS.pop(k, None)
    if len(_REFS) >= 1000:
        _REFS.pop(next(iter(_REFS)))
    tok = secrets.token_hex(8)
    _REFS[tok] = (now + _REF_TTL_S, _scope_key(chat, brain), slug)
    return f"mn:ag:{tok}"


def _clamp_text(text: str, limit: int = _MAX_EDIT_CHARS) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _nav_row(cat: str | None = None) -> list[dict]:
    row = []
    if cat in CAT_LABELS:
        row.append({"text": f"⬅ {CAT_LABELS[cat]}", "callback_data": f"mn:cat:{cat}"})
    row.append({"text": "🏠 Menu", "callback_data": "mn:home"})
    return row


def _with_nav(markup: dict | None, cat: str | None = None) -> dict:
    rows = [list(r) for r in ((markup or {}).get("inline_keyboard") or []) if r]
    # Drop standalone close-only footer row (mx / bx) so Menu views never stack two footer rows.
    if rows and len(rows[-1]) == 1 and rows[-1][0].get("callback_data") in ("mx", "bx"):
        rows.pop()
    nav = _nav_row(cat)
    nav_cbs = [b["callback_data"] for b in nav]
    if not rows or [b.get("callback_data") for b in rows[-1]] != nav_cbs:
        rows.append(nav)
    return {"inline_keyboard": rows}


def _footer_row(include_back: bool = True) -> list[dict]:
    row = []
    if include_back:
        row.append({"text": "⬅ Menu", "callback_data": "mn:home"})
    else:
        row.append({"text": "🔄 Làm mới", "callback_data": "mn:home"})
    row.append({"text": "✖ Đóng", "callback_data": "mn:close"})
    return row


async def _to_thread_safe(key: str, *args, default=None):
    fn = _HOST.get(key)
    if not callable(fn):
        return default
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception:
        return default


def _brain_name(brain: str) -> str:
    fn = _HOST.get("brain_root")
    try:
        root = fn(brain) if callable(fn) else brain
        return brain_label.display(root)
    except Exception:
        return str(brain or "brain")


def _board_counts(view: dict | None) -> tuple[int, int, int]:
    if not isinstance(view, dict):
        return 0, 0, 0
    cot = view.get("columns") or {}
    n_run = len(cot.get("running") or []) + len(view.get("in_progress") or [])
    n_blk = len(cot.get("blocked") or []) + len(cot.get("review") or []) + len(view.get("blocked") or [])
    n_q = (
        len(cot.get("ready") or [])
        + len(cot.get("todo") or [])
        + len(cot.get("triage") or [])
        + len(view.get("queued") or [])
    )
    return n_run, n_q, n_blk


def _transfer_counts(chat: str, brain: str, loaded: dict | None) -> tuple[int, int]:
    key = telegram_control._key(chat, brain)
    running, queued = 0, 0
    for item in (loaded or {}).values():
        if str(item.get("source_chat") or "") != str(chat):
            continue
        if telegram_control._key(chat, item.get("source_brain") or "") != key:
            continue
        st = item.get("status")
        if st in ("running", "sending"):
            running += 1
        elif st == "queued":
            queued += 1
    return running, queued


def _prov_label(prov: str) -> str:
    fn = _HOST.get("prov_label")
    if callable(fn):
        try:
            return str(fn(prov) or prov)
        except Exception:
            pass
    return str(prov or "")


async def _pin_line(chat: str, brain: str) -> tuple[str, bool]:
    pin = telegram_control.pin(chat, brain)
    if not pin:
        return "", False
    try:
        row = await asyncio.to_thread(telegram_control._target, pin)
        model_get = chat_transfer._HOST.get("model_get")
        meta = await asyncio.to_thread(model_get, pin["id"]) if callable(model_get) else {}
        route = (meta or {}).get("route") or {}
        prov = route.get("provider") or row.get("pinned_provider") or ""
        mdl = route.get("model") or row.get("pinned_model") or "mặc định"
        title = row.get("title") or pin["id"]
        prov_disp = _prov_label(prov) if prov else ""
        route_str = f"{prov_disp} · `{mdl}`" if prov_disp else f"`{mdl}`"
        return f"📌 **Tab ghim:** {title} ({route_str})", True
    except ValueError:
        return "⚠ Tab đang ghim không còn hợp lệ (chọn lại hoặc bỏ ghim).", True
    except Exception:
        return f"📌 **Tab ghim:** `{pin.get('id', '?')}`", True


def _agent_label(chat: str, brain: str) -> str:
    root_fn = _HOST.get("brain_root")
    rows_fn = _HOST.get("agent_rows")
    pinned_fn = _HOST.get("agent_pinned")
    if not (callable(root_fn) and callable(rows_fn) and callable(pinned_fn)):
        return ""
    try:
        root = root_fn(brain)
        rows = rows_fn(root)
        cur, _ = pinned_fn(chat, root, rows)
        return str(cur.get("name") or "") if cur else ""
    except Exception:
        return ""


def _model_line(chat: str) -> str:
    fn = _HOST.get("model_info")
    if not callable(fn):
        return ""
    try:
        prov, mdl, ghim = fn(chat)
        prov_disp = _prov_label(prov)
        rsn_fn = _HOST.get("model_reasoning")
        rsn = str(rsn_fn(chat) or "").strip() if callable(rsn_fn) else ""
        rsn_part = f" · {rsn}" if rsn else ""
        pin_note = " · 📌 riêng" if ghim else ""
        return f"🤖 **Model:** {prov_disp} · `{mdl}`{rsn_part}{pin_note}"
    except Exception:
        return ""


def _pack_buttons(items: list[dict], max_pair_len: int = 18) -> list[list[dict]]:
    """Arrange buttons in 2 columns when labels are short, or 1 column when long to prevent mobile truncation."""
    rows: list[list[dict]] = []
    buf: list[dict] = []
    for btn in items:
        txt = str(btn.get("text") or "")
        if len(txt) > max_pair_len:
            if buf:
                rows.append(buf)
                buf = []
            rows.append([btn])
        else:
            buf.append(btn)
            if len(buf) == 2:
                rows.append(buf)
                buf = []
    if buf:
        rows.append(buf)
    return rows


async def home(chat: str, brain: str) -> dict:
    """Render the streamlined 1-tap Telegram control panel."""
    (pin_txt, has_pin), view, loaded, unread = await asyncio.gather(
        _pin_line(chat, brain),
        _to_thread_safe("board_view", brain, default=None),
        asyncio.to_thread(chat_transfer._load),
        _to_thread_safe("inbox_unread", default=0),
    )
    n_run, n_q, n_blk = _board_counts(view)
    tr_run, tr_q = _transfer_counts(chat, brain, loaded)
    ag = ""
    card_lines = [f"🧠 **Brain:** {_brain_name(brain)}"]
    if pin_txt:
        card_lines.append(pin_txt)
    else:
        ml = _model_line(chat)
        if ml:
            card_lines.append(ml)
        ag = await asyncio.to_thread(_agent_label, chat, brain)
        if ag:
            card_lines.append(f"🤝 **Cộng sự:** {ag}")
    parts = []
    if n_run:
        parts.append(f"🟢 {n_run} chạy")
    if n_q:
        parts.append(f"{n_q} chờ")
    if n_blk:
        parts.append(f"⚠ {n_blk} duyệt")
    if not parts:
        parts.append("rảnh")
    if tr_run or tr_q:
        parts.append(f"📌 {tr_run + tr_q} việc tab")
    card_lines.append("📋 **Việc nền:** " + " · ".join(parts))
    if isinstance(unread, int) and unread > 0:
        card_lines.append(f"🔔 **Hộp thư:** {unread} chưa đọc (/inbox)")

    lines = ["**🎛 Bảng điều khiển Javis**"] + [f"> {ln}" for ln in card_lines]

    tab_btn = "📌 Tab · ghim" if has_pin else "📌 Tab"
    tr_total = tr_run + tr_q
    work_btn = f"💼 Việc tab ({tr_total})" if tr_total else "💼 Việc tab"
    if n_blk:
        tasks_btn = f"📋 Việc nền (⚠{n_blk})"
    elif n_run or n_q:
        tasks_btn = f"📋 Việc nền ({n_run + n_q})"
    else:
        tasks_btn = "📋 Việc nền"
    ag_btn = "🤝 Cộng sự · bật" if ag else "🤝 Cộng sự"

    kb = {"inline_keyboard": [
        [
            {"text": "🧠 Brain", "callback_data": "mn:go:main:brain"},
            {"text": "🤖 Model", "callback_data": "mn:go:main:model"},
        ],
        [
            {"text": tab_btn, "callback_data": "mn:go:main:tabs"},
            {"text": work_btn, "callback_data": "mn:go:main:work"},
        ],
        [
            {"text": tasks_btn, "callback_data": "mn:go:main:tasks"},
            {"text": "🔁 Lịch & Loop", "callback_data": "mn:go:main:loops"},
        ],
        [
            {"text": ag_btn, "callback_data": "mn:go:main:agent"},
            {"text": "📂 Tệp", "callback_data": "mn:go:main:files"},
        ],
        [
            {"text": "📊 Trạng thái", "callback_data": "mn:go:main:status"},
            {"text": "⚙ Hệ thống", "callback_data": "mn:cat:sys"},
        ],
        _footer_row(include_back=False),
    ]}
    return {"text": "\n".join(lines), "reply_markup": kb}


async def category(cat: str, chat: str, brain: str) -> dict:
    """Render the compact System sub-menu."""
    if cat != "sys":
        raise ValueError("Nhóm menu không hợp lệ.")
    conns, unread = await asyncio.gather(
        _to_thread_safe("list_connections", default=[]),
        _to_thread_safe("inbox_unread", default=0),
    )
    en_conns = sum(1 for c in (conns or []) if c.get("enabled"))
    card_lines = [
        _model_line(chat) or "🤖 **Model:** mặc định",
        f"🔌 **Kết nối MCP:** {en_conns}/{len(conns or [])} đang bật",
    ]
    if isinstance(unread, int) and unread > 0:
        card_lines.append(f"🔔 **Hộp thư:** {unread} chưa đọc (/inbox)")
    lines = ["**⚙ Hệ thống**"] + [f"> {ln}" for ln in card_lines]
    kb = {"inline_keyboard": [
        [
            {"text": f"🔌 Kết nối MCP ({en_conns}/{len(conns or [])})", "callback_data": "mn:go:sys:connections"},
            {"text": "⚙ Cài đặt bot", "callback_data": "mn:go:sys:settings"},
        ],
        [
            {"text": "⏹ Dừng lượt", "callback_data": "mn:go:sys:stop"},
            {"text": "🆕 Phiên mới", "callback_data": "mn:go:sys:reset_ask"},
        ],
        [
            {"text": "🔁 Khởi động lại server", "callback_data": "mn:go:sys:restart"},
        ],
        _footer_row(include_back=True),
    ]}
    return {"text": "\n".join(lines), "reply_markup": kb}


async def _agent_view(chat: str, brain: str) -> dict:
    owner_fn = _HOST.get("owner_chat")
    if callable(owner_fn) and not owner_fn(chat):
        return {
            "text": "Chỉ chat nằm trong danh sách cho phép của bot (trang Kênh) mới chọn được cộng sự.",
            "reply_markup": {"inline_keyboard": [_nav_row("main")]},
        }
    root = _HOST["brain_root"](brain)
    rows = await asyncio.to_thread(_HOST["agent_rows"], root)
    if not rows:
        return {
            "text": "Brain này chưa có cộng sự nào (tạo ở trang Cộng sự trên dashboard).",
            "reply_markup": {"inline_keyboard": [_nav_row("main")]},
        }
    cur, notice = _HOST["agent_pinned"](chat, root, rows)
    head = f"**🤝 Cộng sự**\n> Đang trả lời chat này: **{cur['name']}**" if cur else "**🤝 Cộng sự**\n> Đang trả lời chat này: **Javis**"
    if notice:
        head = notice + "\n" + head
    ag_btns = []
    for r in rows[:18]:
        mark = "✓ " if cur and cur.get("slug") == r["slug"] else ""
        ag_btns.append({
            "text": f"{mark}{r['name']}"[:55],
            "callback_data": _ref_put(chat, brain, r["slug"]),
        })
    buttons = _pack_buttons(ag_btns, max_pair_len=18)
    buttons.append([{"text": ("✓ " if not cur else "") + "Về Javis mặc định", "callback_data": "mn:ag:off"}])
    buttons.append(_nav_row("main"))
    return {
        "text": head + "\n\nChọn cộng sự bên dưới (hoặc gõ `@tên câu hỏi` để hỏi 1 lượt):",
        "reply_markup": {"inline_keyboard": buttons},
    }


async def _select_agent(value: str, chat: str, brain: str) -> dict:
    owner_fn = _HOST.get("owner_chat")
    if callable(owner_fn) and not owner_fn(chat):
        return {"alert": "Chỉ chat được phép mới chọn được cộng sự."}
    root = _HOST["brain_root"](brain)
    if value == "off":
        _HOST["set_agent"](chat, root, "")
        _HOST["audit"]("cb:menu:agent_off", "ok", chat, "")
        view = await _agent_view(chat, brain)
        return {**view, "alert": "Đã chuyển về Javis"}
    ref = _REFS.get(value)
    if not ref or ref[0] < time.monotonic() or ref[1] != _scope_key(chat, brain):
        return {"alert": "Danh sách cộng sự đã cũ hoặc thuộc phiên khác. Mở lại /menu."}
    slug = ref[2]
    rows = await asyncio.to_thread(_HOST["agent_rows"], root)
    hit = next((r for r in rows if r["slug"] == slug), None)
    if not hit:
        return {"alert": f"Không còn cộng sự '{slug}' trong brain này."}
    _HOST["set_agent"](chat, root, slug)
    _HOST["audit"](f"cb:menu:agent:{slug}", "ok", chat, "")
    view = await _agent_view(chat, brain)
    return {**view, "alert": f"Đã chọn {hit['name']}"[:32]}


async def _go(cat: str, action: str, chat: str, brain: str) -> dict:
    if cat not in ("main", "sys"):
        return {"alert": "Nhóm menu không hợp lệ."}
    if (cat, action) == ("main", "agent"):
        return {**(await _agent_view(chat, brain)), "alert": ""}
    if (cat, action) == ("sys", "reset_ask"):
        c = _HOST["issue_confirm"](
            "chat_reset",
            {"chat": chat},
            chat,
            "⚠️ Bắt đầu hội thoại mới (/reset)? Ngữ cảnh hiện tại của phiên này sẽ được đặt lại. (60s)",
        )
        return {
            "text": c["text"],
            "reply_markup": _with_nav(c.get("reply_markup"), "sys"),
            "alert": "Cần xác nhận",
        }
    spec = ACTION_COMMANDS.get((cat, action))
    if not spec:
        return {"alert": "Thao tác menu không hợp lệ."}
    cmd, arg = spec
    res = await _HOST["run_command"](cmd, arg, chat, None) or {}
    reply = str(res.get("reply") or "Không có nội dung.")
    if (cat, action) == ("main", "status"):
        ag = await asyncio.to_thread(_agent_label, chat, brain)
        if ag:
            reply += f"\n> 🤝 **Cộng sự:** {ag} (`/agent off` để về Javis)"
    return {
        "text": _clamp_text(reply),
        "reply_markup": _with_nav(res.get("reply_markup"), cat),
        "alert": "",
    }


async def menu(chat: str, brain: str, arg: str = "") -> dict:
    """Entry point for `/menu [sys]` and `/start`."""
    raw = str(arg or "").strip().lower()
    cat = CAT_ALIASES.get(raw)
    view = await (category(cat, chat, brain) if cat else home(chat, brain))
    return {"reply": view["text"], "reply_markup": view["reply_markup"]}


async def callback(data: str, chat: str, brain: str) -> dict:
    """Handle `mn:*` inline button clicks."""
    try:
        if data == "mn:home":
            return {**(await home(chat, brain)), "alert": ""}
        if data == "mn:close":
            return {
                "text": "Đã đóng bảng điều khiển. Gõ `/menu` khi cần mở lại.",
                "reply_markup": {"inline_keyboard": []},
                "alert": "Đã đóng",
            }
        if data.startswith("mn:cat:"):
            cat = data.split(":", 2)[2].strip()
            return {**(await category(cat, chat, brain)), "alert": ""}
        if data.startswith("mn:go:"):
            parts = data.split(":", 3)
            if len(parts) != 4:
                return {"alert": "Nút menu không hợp lệ."}
            return await _go(parts[2], parts[3], chat, brain)
        if data.startswith("mn:ag:"):
            val = data.split(":", 2)[2].strip()
            return await _select_agent(val, chat, brain)
        return {"alert": "Nút menu không hợp lệ."}
    except (ValueError, KeyError, OSError) as exc:
        return {"alert": str(exc)[:180]}
