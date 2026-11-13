"""Chat messages a bot's own tool already used inside an earlier turn (12/11/2026).

A parent sends a bill photo, then "E cẩm tú nộp tiền ạ" ten seconds later. The photo turn holds the chat lock, its
bill tool finds that text in the Zalo history and pairs it with the bill, and the group gets its confirmation. The
text's own turn was still queued behind the lock: it then ran for nearly 3 minutes (test 16:44, 12/11/2026), only to
read the record back and stay silent, with "đang soạn tin" showing in the group the whole time.

A tool that consumed a message marks it here; `chatbot_runtime` drops that message's turn before any model call. The
customer's message is still written to the inbox. Exact ids only, kept in RAM for `TTL_S`: a restart forgets them,
and the turn then simply runs as before.
"""
import threading
import time

TTL_S = 3600
_LOCK = threading.Lock()
_TAKEN: dict = {}       # (chat_id, message_id) -> time it was marked


def _sweep(now: float) -> None:
    for k in [k for k, t in _TAKEN.items() if now - t > TTL_S]:
        _TAKEN.pop(k, None)


def mark(chat_id, message_ids) -> int:
    """Remember that these messages of `chat_id` were already handled by a tool. Returns how many were marked."""
    chat = str(chat_id or "").strip()
    if not chat:
        return 0
    if isinstance(message_ids, (str, int)):
        message_ids = [message_ids]
    now = time.time()
    n = 0
    with _LOCK:
        _sweep(now)
        for mid in message_ids or []:
            mid = str(mid or "").strip()
            if mid:
                _TAKEN[(chat, mid)] = now
                n += 1
    return n


def taken(chat_id, message_id) -> bool:
    """True when a tool already used this exact message of this chat within the last `TTL_S` seconds."""
    chat, mid = str(chat_id or "").strip(), str(message_id or "").strip()
    if not chat or not mid:
        return False
    with _LOCK:
        t = _TAKEN.get((chat, mid))
        return t is not None and time.time() - t <= TTL_S


def clear() -> None:
    """Tests."""
    with _LOCK:
        _TAKEN.clear()
