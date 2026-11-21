"""Handle owner feedback on Bus before calling an AI engine."""

import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone


_CASE = r"[a-f0-9]{10}"
_BUTTON = re.compile(rf"/canh-xe-bus-19 Báo sai xe buýt ({_CASE})")
_REPORT = re.compile(r"(?:k đúng|ko đúng|không đúng|chưa đúng|sai rồi)[.!?…]*")
_PROMPT = re.compile(rf"Đã lưu báo sai xe buýt ({_CASE})\b")
_LOCAL_TIME = timezone(timedelta(hours=7))


def button_case(command):
    match = _BUTTON.fullmatch(command or "")
    return match[1] if match else None


def offered_case(reply, choices, chat):
    for row in (reply.get("reply_markup") or {}).get("inline_keyboard", ()):
        for button in row:
            choice = choices.get(button.get("callback_data")) or {}
            if choice.get("chat") == chat:
                case = button_case(choice.get("val"))
                if case:
                    return case
    return None


def report_case(text, meta, last_case):
    text = unicodedata.normalize("NFC", text).strip()
    if (meta.get("forwarded_from") or meta.get("has_attachments")
            or not _REPORT.fullmatch(text.casefold())):
        return None
    if meta.get("reply_to_message_id"):
        match = _PROMPT.match(meta.get("reply_to_text") or "") if meta.get("reply_to_bot") else None
        return match[1] if match else None
    return last_case


def save(path, chat, case):
    """Write the case in the database owned by the Bus skill and acknowledge only after commit."""
    now = datetime.now(_LOCAL_TIME).isoformat(timespec="seconds")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)) as db, db:
        changed = db.execute("UPDATE cases SET reported_at = COALESCE(reported_at, ?) "
                             "WHERE chat = ? AND id = ?", (now, chat, case))
        if not changed.rowcount:
            raise ValueError("Em chưa tìm thấy phiếu góp ý này trong cuộc chat.")


def response(path, chat, case):
    try:
        save(path, chat, case)
    except ValueError as exc:
        return str(exc)
    except (OSError, sqlite3.Error):
        return "Em chưa lưu được góp ý vào kho Bus. Anh thử gửi lại nhé."
    return f"Đã lưu báo sai xe buýt {case}. Anh trả lời vào tin này giúp em biết sai chỗ nào nhé."
