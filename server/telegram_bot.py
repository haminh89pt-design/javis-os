"""
Telegram bot cho Javis - long-polling getUpdates, whitelist theo chat_id (MỘT hoặc NHIỀU ID).
- Trả lời chạy ở BACKGROUND task → vẫn nhận /stop giữa chừng.
- Lệnh /...: command_fn(cmd, arg, chat, meta) -> {"reply": str} | {"ask": str} | None
  (chat = chat_id người gõ → /reset //stop /retry chỉ tác động PHIÊN của họ).
- answer_fn(text, meta) nhận thêm META KÊNH (chat/user/loại chat) để engine biết
  mình đang trả lời qua đâu (port ý tưởng gateway hermes-agent), và có thể trả
  dict {"text":..., "files":[...]} để bot gửi file đính kèm sau câu trả lời.
- Gửi tin: thử MarkdownV2 (đậm/nghiêng/code hiện đẹp) → hỏng thì gửi lại plain
  (mirror vòng (True, False) trong telegram adapter của hermes).
- Nhận file/ảnh từ user: tự tải về download_dir rồi đưa đường dẫn vào tin nhắn.
- Nhận TIN THOẠI: stt_fn(bytes, tên) -> dict (xem server/stt.py, Whisper qua Groq) → nghe
  thành chữ rồi chạy như câu user gõ tay. Không có stt_fn / chưa đấu key Groq thì trả lời là
  cần dán API key Groq ở trang Models mới ra lệnh bằng ghi âm được.
- precheck_fn(text, meta) -> None|{"reply":...}: chặn một tin TRƯỚC khi tốn lượt (bot chuyên
  trách dùng để không mở miệng trong nhóm chưa được cho phép).
- event_fn(loai, thong_tin): tin DỊCH VỤ của nhóm (bot vào nhóm / bị đá / nhóm nâng cấp lên
  siêu nhóm và đổi id). Telegram gửi mấy tin này bất kể chế độ riêng tư.
Decoupled: main.py cấp answer_fn (1 lượt chat) + command_fn (xử lý lệnh).

Audit of 2026-11-20 (parity with Slack, WhatsApp and Messenger):
  - Forum topics: an answer goes back into the TOPIC it was asked in (`message_thread_id`), carried by the turn's
    own meta so a message in another topic meanwhile cannot redirect it. Before, every answer landed in General.
  - In a group the answer quotes the message it answers (`reply_parameters`), so a busy group can tell which
    question it belongs to. Private chats are unchanged.
  - An album (several photos sent at once) is ONE turn: its parts are gathered for `ALBUM_WAIT` seconds. Before,
    the first photo started a turn alone and the rest were answered in a second one.
  - Location, venue, shared contact, sticker and poll reach the bot as text instead of being dropped.
  - A customer's VIDEO (up to the 20MB the Bot API lets a bot download) is saved in the bot's brain and watched
    through `meta["video_path"]` (frames, plus speech with a key), like Zalo and Messenger videos.
  - HTTP 429 waits the `retry_after` Telegram asks for and sends again; long answers split at paragraph breaks;
    an .mp4 goes out as a playable video.
"""
import asyncio
import collections
import hashlib
import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

_ASYNC_CLIENT_CLS = httpx.AsyncClient

import bot_split
import stt
import localefmt
from bot_gateway import HangLuot, dong_vet, ten_tool, trace_wanted


def parse_chat_ids(raw):
    """Chuẩn hoá whitelist chat_id: nhận chuỗi 'id1, id2 id3' (phẩy/chấm phẩy/khoảng trắng)
    hoặc list → trả list str đã strip, bỏ trùng, giữ thứ tự. RỖNG = cho phép MỌI người
    (giữ hành vi cũ). ID nhóm Telegram là số ÂM nên không ép kiểu/không lọc dấu '-'."""
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else re.split(r"[,;\s]+", str(raw))
    out = []
    for x in items:
        x = str(x).strip()
        if x and x not in out:
            out.append(x)
    return out


TG_API = "https://api.telegram.org/bot{token}/{method}"

# Lệnh hiện trong menu Telegram (gõ "/" hoặc nút Menu). Tên chỉ a-z0-9_ (skill có dấu "-" gõ tay).
BOT_COMMANDS = [
    {"command": "menu", "description": "Bảng điều khiển nút bấm (Lịch, Cộng sự, Tệp, Trạng thái)"},
    {"command": "brain", "description": "Xem hoặc đổi brain của phiên này"},
    {"command": "model", "description": "Xem hoặc đổi model"},
    {"command": "reset", "description": "Bắt đầu hội thoại mới"},
    {"command": "tabs", "description": "Chọn hoặc bỏ ghim tab web đích"},
    {"command": "work", "description": "Tiến độ, kết quả và dừng việc ở tab"},
    {"command": "tasks", "description": "Việc nền đang chạy hoặc chờ duyệt"},
    {"command": "stop", "description": "Dừng lượt đang trả lời"},
    {"command": "restart", "description": "Khởi động lại máy chủ Javis (2 bước)"},
]

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
# 0.202.0: audio (voice notes) goes as sendAudio so Telegram shows a player instead of a file.
AUDIO_EXTS = {".mp3", ".m4a"}
MAX_DOC_MB = 50     # trần sendDocument của bot API
MAX_PHOTO_MB = 10   # trần sendPhoto
MAX_DOWNLOAD_MB = 20  # bot API chỉ cho TẢI VỀ file ≤ 20MB
VIDEO_EXTS = {".mp4", ".mov", ".m4v"}
MAX_VIDEO_MB = 50     # sendVideo
MAX_CHUNK = bot_split.CHANNELS["telegram"].max_len   # chars per message (4096 minus room for MarkdownV2 escapes)
ALBUM_WAIT = 1.5      # seconds to gather the parts of an album before answering it once
RETRY_429 = 2
RETRY_MAX_WAIT = 30

# ---- Chế độ "nói như người thật" (giau_trang_thai=True) ----
# Chủ repo gửi ảnh chụp một nhóm Telegram (2026-08-07): bot chuyên trách đang nói chuyện như
# một người, rồi giữa cuộc nói chuyện hiện ra "⏳ Đang xử lý câu trước. Gửi /stop để dừng rồi
# hỏi lại." trước mặt cả nhóm. Một câu như vậy là khai ngay đây là máy, và còn dạy người lạ
# một lệnh quản trị. Yêu cầu: "các phần trạng thái của Javis anh không muốn để lộ ra như vậy,
# anh muốn ẩn đi để như cảm giác người thật nói chứ ko phải bot."
#
# Ở chế độ này, thứ THAY THẾ tin trạng thái là chấm "đang nhập…" của chính Telegram - đúng thứ
# một người thật để lại khi họ đang gõ. Và tin nhắn tới lúc bot đang bận thì XẾP HÀNG rồi trả
# lời một thể, chứ không bị chặn: im lặng mà đánh rơi câu hỏi của khách còn tệ hơn cả tin
# trạng thái.
TYPING_MOI_GIAY = 4.0   # Telegram tắt chấm "đang nhập" sau ~5 giây, phải nhắc lại trước đó

# ---- Human texting (2026-11-24) ----
# The owner: "Nâng cấp bot tele như người". A person texts a chatty answer as two or three short bubbles with
# a typing pause between them, and answers a plain "thanks" with a heart instead of a sentence. Reports, lists
# and anything with structure stay one message so they are easy to read back (owner's call, same day).
HUMAN_MAX_BUBBLES = 3
HUMAN_MAX_CHARS = 700            # longer than this is not small talk any more
BUBBLE_DELAY_MIN_S = 0.8
BUBBLE_DELAY_MAX_S = 2.5
BUBBLE_DELAY_TOTAL_S = 5.0       # never make the reader wait longer than this in total
BUBBLE_CHARS_PER_S = 60.0
# Reactions a bot may set (all are in Telegram's allowed reaction list).
REACTION_ONLY_EMOJI = ("👍", "❤", "🔥", "🥰", "👏", "😁", "🙏", "👌", "😍", "🤗", "😘", "🤝")
_STRUCTURED_LINE = re.compile(r"^\s*(?:[-*•+]\s|\d+[.)]\s|#|```|~~~|\|)")


def human_split_enabled() -> bool:
    return os.getenv("JAVIS_TG_HUMAN_SPLIT", "1").strip().lower() not in ("0", "false", "no", "off")


def split_human_bubbles(text: str, max_bubbles: int = HUMAN_MAX_BUBBLES,
                        max_chars: int = HUMAN_MAX_CHARS) -> list[str]:
    """Chatty answer -> up to `max_bubbles` short bubbles split at blank lines; anything else -> [text]."""
    raw = str(text or "")
    body = raw.strip()
    if not body or len(body) > max_chars:
        return [raw]
    if any(_STRUCTURED_LINE.match(line) for line in body.splitlines()):
        return [raw]
    parts = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    if len(parts) < 2:
        return [raw]
    if len(parts) > max_bubbles:
        parts = parts[:max_bubbles - 1] + ["\n\n".join(parts[max_bubbles - 1:])]
    return parts


def bubble_typing_delay(text: str) -> float:
    """Seconds of "typing…" shown before a bubble, by its length."""
    secs = len(str(text or "")) / BUBBLE_CHARS_PER_S
    return round(min(BUBBLE_DELAY_MAX_S, max(BUBBLE_DELAY_MIN_S, secs)), 2)


def reaction_only_emoji(text: str):
    """The reaction to set when the whole answer is one supported emoji, else None."""
    s = str(text or "").strip().replace("️", "")
    return s if s in REACTION_ONLY_EMOJI else None
# ---- telegram-v2, stage A (stability) ----
# Every update type `_handle_update` reads. Telegram remembers the last list it was given, so it is sent on every poll.
ALLOWED_UPDATES = ["message", "edited_message", "callback_query", "message_reaction"]
SEND_TIMEOUT_S = 20.0       # sending calls get their own deadline instead of the 40 s long-poll one
MAX_RETRY_AFTER_S = 30.0    # longest 429 `retry_after` worth waiting for inside a turn
IMPORTANT_RETRIES = 3       # retries of a final answer or file after a transient network error
OUTBOX_MAX = 20             # final answers waiting for the connection to come back
OUTBOX_MAX_AGE_S = 3600     # an answer older than this is dropped instead of arriving out of context
EDIT_ACCEPT_S = 60          # an edited message re-runs only within this many seconds of the original
ERROR_REBUILD_S = 180       # polling failing this long: drop the HTTP client and build a new one
CONTINUE_CB = "tn:continue"  # "Continue" button under an answer cut short by a stalled engine
RETRY_CB = "tn:retry"        # "Retry" button under an owner error reply (Stage D6)
STOP_CB = "tn:stop"          # "Stop" button under a long-running owner status bubble
TRACE_LEVELS = ("off", "tools", "all")
_TRANSIENT = (httpx.TransportError,)
# Owner, 20/11/2026: menu taps (/model, /brain) "chập chờn". Cause: the ISP drops 25-50% of new connections to
# api.telegram.org, and a dropped connect hung for the full 20 s send deadline with no retry. A connect-phase
# failure means the request never left this machine, so trying again can never send anything twice.
CONNECT_TIMEOUT_S = 3.0     # a TCP/TLS connect that has not finished by now is a dropped one; try a fresh socket
CONNECT_RETRIES = 2         # extra connect attempts for menu/command calls: 3 x 3 s fits Telegram's ~15 s callback window
KEEPALIVE_S = 60.0          # keep idle sockets warm (httpx default is 5 s) so most taps never open a new connection
_CONNECT_PHASE = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def _send_timeout():
    return httpx.Timeout(SEND_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)


def _poll_client():
    """The long-poll client, shared by the per-chat lanes for callbacks and command replies."""
    return httpx.AsyncClient(timeout=httpx.Timeout(40.0, connect=CONNECT_TIMEOUT_S),
                             limits=httpx.Limits(keepalive_expiry=KEEPALIVE_S))


def catchup_minutes() -> int:
    """JAVIS_TG_CATCHUP_MIN: messages sent while Javis was off and younger than this run as usual; older ones are
    summed up in one question. 0 restores the old behaviour (skip everything sent while off)."""
    raw = os.getenv("JAVIS_TG_CATCHUP_MIN", "15")
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return 15


# Hàng đợi lượt, luật /stop, cổng precheck và dòng vết công cụ nằm ở `bot_gateway`: chúng là
# luật hành vi của Javis, không phải chi tiết của Telegram, nên kênh Zalo dùng chung y hệt.

# Câu xin lỗi CŨ khi một lượt gãy ở chế độ người thật. Từ 15/10/2026 không kênh nào gửi nó nữa:
# chủ repo chốt trục trặc kỹ thuật là việc của chủ, khách không nhận gì (xem
# chatbot_runtime.CAU_LUOT_HONG). Giữ tên để mã cũ import không gãy.
CAU_LOI_NGUOI_THAT = ("Dạ em xin lỗi, chỗ này em đang trục trặc nên chưa trả lời ngay được ạ. "
                      "Anh chị nhắn lại giúp em một chút nữa nhé.")


def _im_khi_hong() -> dict:
    """Kết quả 'im lặng' cho một lượt gãy ở chế độ người thật: kênh thấy im_lang thì không gửi gì."""
    return {"text": "", "files": [], "im_lang": True}



# Dòng mở đầu khối tin thoại đã nghe thành chữ. Nằm ở `stt` vì kênh nào cũng dùng, và
# `_caption_command_text` (Zalo mượn luôn hàm này) phải nhận ra khối của MỌI kênh.
MARK_THOAI = stt.MARK_THOAI


def _caption_command_text(ingested, caption):
    """Text cuối cho tin CHỈ có đính kèm (ảnh/file/thoại). Nếu caption là LỆNH ('/...', vd
    '/notes ...') thì đưa LỆNH lên ĐẦU + dòng marker '[... đã tải về: path]' để _dispatch nhận
    đúng lệnh mà skill vẫn thấy đường dẫn file; caption thường hoặc rỗng thì giữ NGUYÊN ingested
    (hành vi cũ). Cần vì gửi ảnh + caption '/notes' trước đây bị chôn lệnh giữa text ingest nên
    không route được như lệnh - đúng ca dùng chính của /notes (chộp ảnh lưu vào Sources).
    _ingest_attachment ghép caption vào CUỐI marker, nên ở nhánh lệnh ta lấy lại dòng marker
    (dòng đầu, marker luôn 1 dòng) rồi đặt SAU lệnh.

    NGOẠI LỆ tin thoại: khối của nó là NHIỀU dòng (dòng dặn + câu đã nghe, câu nói dài thì
    xuống dòng thoải mái). Cắt lấy dòng đầu như file đính kèm là vứt luôn câu người ta vừa
    nói - im lặng, không lỗi. Nên khối thoại đi nguyên vẹn xuống sau lệnh."""
    cap = (caption or "").strip()
    ing = ingested or ""
    if cap.startswith("/") and ing:
        if ing.startswith(MARK_THOAI):
            return cap + "\n" + ing
        return cap + "\n" + ing.split("\n", 1)[0]
    return ing


# ---- Markdown thường → Telegram MarkdownV2 (port rút gọn từ hermes-agent
#      plugins/platforms/telegram/adapter.py:format_message) ----
_MDV2_ESC_RE = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")


def _esc_mdv2(s: str) -> str:
    return _MDV2_ESC_RE.sub(r"\\\1", s)


def _tg_parse_mode() -> str:
    """Target parse mode for Telegram messages (`JAVIS_TG_PARSE`: 'html' default, 'mdv2' fallback)."""
    raw = os.getenv("JAVIS_TG_PARSE", "html").strip().lower()
    return "MarkdownV2" if raw in ("mdv2", "markdownv2", "markdown") else "HTML"


def _split_md_table_row_tg(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _convert_md_tables_for_tg(text: str) -> str:
    """Convert Markdown tables outside fenced code blocks into clean key-value bullets."""
    if "|" not in (text or ""):
        return text or ""
    lines = (text or "").splitlines()
    out = []
    i = 0
    in_fence = False
    sep_rx = re.compile(r"^\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?$")
    while i < len(lines):
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            i += 1
            continue
        if (
            not in_fence
            and i + 1 < len(lines)
            and "|" in ln
            and sep_rx.match(lines[i + 1].strip())
        ):
            headers = _split_md_table_row_tg(ln)
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                cells = _split_md_table_row_tg(lines[i])
                if headers and len(cells) >= 1:
                    first = cells[0]
                    pairs = []
                    for h, c in zip(headers[1:], cells[1:]):
                        if c:
                            pairs.append(f"{h}: {c}" if h else c)
                    if pairs:
                        out.append(f"- **{first}**: " + " · ".join(pairs) if first else "- " + " · ".join(pairs))
                    elif first:
                        out.append(f"- {first}")
                i += 1
            continue
        out.append(ln)
        i += 1
    return "\n".join(out)


def _apply_inline_html(s: str) -> str:
    """Convert inline markdown markers (already HTML-escaped outside tags/stashes) to Telegram HTML."""
    s = re.sub(r"\*\*\*([^*\n]+?)\*\*\*", r"<b><i>\1</i></b>", s)
    s = re.sub(r"\*\*([^\n*](?:[^\n]*?[^\n*])?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\w)__(?!\s)([^\n]+?)(?<!\s)__(?!\w)", r"<b>\1</b>", s)
    s = re.sub(r"~~([^~\n]+?)~~", r"<s>\1</s>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"(?<!\w)_(?!\s)([^_\n]+?)(?<!\s)_(?!\w)", r"<i>\1</i>", s)
    return s


def _validate_tg_html(rendered: str) -> bool:
    try:
        ET.fromstring(f"<tg>{rendered}</tg>")
        return True
    except ET.ParseError:
        return False


def md_to_tg_html(text: str) -> str:
    """Convert Markdown to Telegram Bot API HTML cleanly with balanced-tag verification (D4)."""
    t = str(text or "").replace("\r\n", "\n")
    t = _convert_md_tables_for_tg(t)
    ph = {}
    idx = [0]

    def _stash(val: str) -> str:
        k = f"\x00H{idx[0]}\x00"
        idx[0] += 1
        ph[k] = val
        return k

    # 1) Stash fenced code blocks first so inline formatting never touches code.
    def _fence(m):
        lang = re.sub(r"[^A-Za-z0-9_+#.-]", "", (m.group(1) or "").strip())
        body = html.escape((m.group(2) or "").strip("\n"), quote=False)
        if lang:
            return _stash(f'<pre><code class="language-{html.escape(lang, quote=True)}">{body}</code></pre>')
        return _stash(f"<pre>{body}</pre>")

    t = re.sub(r"```([^\n`]*)\n?([\s\S]*?)```", _fence, t)

    # 2) Inline code spans
    t = re.sub(
        r"`([^`\n]+)`",
        lambda m: _stash(f"<code>{html.escape(m.group(1), quote=False)}</code>"),
        t,
    )

    # 3) Markdown links [label](https://...) - preserve inline bold/italic inside link text cleanly.
    t = re.sub(
        r"\[([^\]\n]+)\]\((https?://(?:[^()\s]|\([^()\s]*\))+)\)",
        lambda m: _stash(
            f'<a href="{html.escape(m.group(2), quote=True)}">'
            f"{_apply_inline_html(html.escape(m.group(1), quote=False))}</a>"
        ),
        t,
    )

    # 4) Escape remaining HTML special chars (&, <, >) before emitting formatting tags.
    t = html.escape(t, quote=False)

    # 5) Line-level blocks: blockquotes (> ...), headings (# ...), horizontal rules, checkboxes, unordered lists.
    lines = t.splitlines()
    out_lines = []
    bq_buf = []

    def _flush_bq():
        if bq_buf:
            inner = "\n".join(_apply_inline_html(x) for x in bq_buf)
            out_lines.append(_stash(f"<blockquote>{inner}</blockquote>"))
            bq_buf.clear()

    for ln in lines:
        m_bq = re.match(r"^&gt;\s?(.*)$", ln)
        if m_bq:
            bq_buf.append(m_bq.group(1))
            continue
        _flush_bq()
        if re.match(r"^\s*(?:---+|\*\*\*+|___+)\s*$", ln):
            out_lines.append("──────────")
            continue
        m_hd = re.match(r"^#{1,6}\s+(.+?)\s*$", ln)
        if m_hd:
            raw_hd = m_hd.group(1)
            if raw_hd.startswith("**") and raw_hd.endswith("**") and len(raw_hd) > 4 and "**" not in raw_hd[2:-2]:
                raw_hd = raw_hd[2:-2]
            inner = _apply_inline_html(raw_hd)
            out_lines.append(f"<b>{inner}</b>")
            continue
        m_chk = re.match(r"^(\s*)[-*+]\s+\[([ xX])\]\s+(.+)$", ln)
        if m_chk:
            indent = "  " if len(m_chk.group(1)) >= 2 else ""
            box = "☑" if m_chk.group(2).lower() == "x" else "☐"
            out_lines.append(f"{indent}{box} {_apply_inline_html(m_chk.group(3))}")
            continue
        m_li = re.match(r"^(\s*)[-*+]\s+(.+)$", ln)
        if m_li:
            indent = "  " if len(m_li.group(1)) >= 2 else ""
            out_lines.append(f"{indent}• {_apply_inline_html(m_li.group(2))}")
            continue
        out_lines.append(_apply_inline_html(ln))
    _flush_bq()

    rendered = "\n".join(out_lines)
    for k, v in reversed(list(ph.items())):
        rendered = rendered.replace(k, v)
    if _validate_tg_html(rendered):
        return rendered
    # Repair crossed inline tags (e.g. broken LLM emphasis) while preserving valid code/links/quotes.
    repaired = re.sub(r"</?(?:b|i|s)>", "", rendered)
    if _validate_tg_html(repaired):
        return repaired
    return html.escape(str(text or ""), quote=False)


def smart_split_message(text: str, max_len: int = 3500) -> list[str]:
    """Split long replies at paragraph, line, sentence, or space boundaries while keeping code fences balanced (D3)."""
    s = str(text or "")
    if len(s) <= max_len:
        return [s]

    chunks = []
    fence_open = ""   # language info string when currently inside a ``` fence, else ""
    in_fence = False
    pos = 0
    n = len(s)
    # Leave room for "\n```" close at chunk end + reopen header in the next slice.
    fence_reserve = 24

    def _scan_fence_state(segment: str, cur_in: bool, cur_lang: str) -> tuple[bool, str]:
        for ln in segment.splitlines():
            st = ln.lstrip()
            if st.startswith("```"):
                if cur_in:
                    cur_in = False
                    cur_lang = ""
                else:
                    cur_in = True
                    cur_lang = st[3:].strip().split()[0] if st[3:].strip() else ""
        return cur_in, cur_lang

    while pos < n:
        prefix = f"```{fence_open}\n" if in_fence else ""
        limit = max(200, max_len - len(prefix) - fence_reserve)
        if n - pos <= limit:
            part = prefix + s[pos:]
            in_fence, fence_open = _scan_fence_state(s[pos:], in_fence, fence_open)
            chunks.append(part)
            break

        window = s[pos:pos + limit]
        # Prefer paragraph boundary, then newline, then sentence end, then whitespace.
        cut = -1
        for sep in ("\n\n", "\n"):
            idx = window.rfind(sep)
            if idx >= max(80, limit // 4):
                cut = idx + len(sep)
                break
        if cut < 0:
            for m in re.finditer(r"[.!?…](?=\s|$)", window):
                if m.end() >= max(80, limit // 4):
                    cut = m.end()
        if cut < 0:
            sp = window.rfind(" ")
            if sp >= max(80, limit // 4):
                cut = sp + 1
        if cut <= 0:
            cut = limit

        raw_piece = s[pos:pos + cut]
        end_in_fence, end_lang = _scan_fence_state(raw_piece, in_fence, fence_open)
        piece_body = raw_piece.rstrip("\n") if end_in_fence else raw_piece
        if end_in_fence:
            chunk_text = prefix + piece_body + "\n```"
        else:
            chunk_text = prefix + raw_piece.rstrip()
        if not chunk_text:
            chunk_text = prefix + raw_piece
        chunks.append(chunk_text)
        pos += cut
        while pos < n and s[pos] in (" ", "\n") and not end_in_fence:
            # Avoid leaving blank leading lines when cutting on whitespace/paragraphs outside code fences.
            if s[pos] == "\n":
                pos += 1
                break
            pos += 1
        in_fence, fence_open = end_in_fence, end_lang

    return chunks or [s]


def build_human_tg_error(text: str) -> str:
    """Translate raw technical Telegram error replies into concise actionable copy without exposing raw noise (D6)."""
    raw = str(text or "").strip()
    low = raw.lower()
    if any(k in low for k in ("401", "unauthorized", "sign in", "đăng nhập", "token expired", "relogin", "oauth")):
        return localefmt.chu(
            "⚠ Phiên đăng nhập của model đã hết hạn. Vào trang Models trên dashboard để đăng nhập lại rồi bấm Thử lại nhé.",
            "⚠ Model sign-in expired. Reconnect on the Models page in the dashboard, then tap Retry.")
    if any(k in low for k in ("quota", "rate limit", "hạn mức", "429", "credit", "số dư")):
        return localefmt.chu(
            "⚠ Model đang chạm hạn mức hoặc hết số dư. Bạn đợi một lát hoặc đổi model bằng /model rồi bấm Thử lại nhé.",
            "⚠ Model reached its quota or rate limit. Wait a moment or switch models with /model, then tap Retry.")
    if any(k in low for k in ("không phản hồi", "timed out", "timeout", "quá hạn")):
        return localefmt.chu(
            "⚠ Quá thời gian chờ mà model không phản hồi. Bấm Thử lại để gửi lại câu vừa rồi nhé.",
            "⚠ Request timed out waiting for a response. Tap Retry to send your message again.")
    if any(k in low for k in ("connecterror", "readerror", "remotedisconnected", "network", "kết nối")):
        return localefmt.chu(
            "⚠ Mất kết nối tạm thời khi gọi model. Bấm Thử lại giúp mình nhé.",
            "⚠ Temporary network error while contacting the model. Please tap Retry.")
    return raw


def _retry_markup(reply_text: str = "") -> dict:
    row = [{"text": localefmt.chu("🔄 Thử lại", "🔄 Retry"), "callback_data": RETRY_CB}]
    low = str(reply_text or "").lower()
    if any(k in low for k in ("hạn mức", "rate limit", "quota", "đăng nhập", "sign-in", "quá thời gian", "timed out", "/model")):
        row.append({"text": localefmt.chu("🤖 Đổi model", "🤖 Switch model"), "callback_data": "mn:go:main:model"})
    return {"inline_keyboard": [row]}


def md_to_mdv2(text: str) -> str:
    """Bảo toàn code/link bằng placeholder, dịch heading/**bold** → MDV2, escape phần còn lại."""
    ph = {}
    idx = [0]

    def _stash(v):
        k = "\x00%d\x00" % idx[0]
        idx[0] += 1
        ph[k] = v
        return k

    t = text or ""
    # 1) code block ```...``` (escape \ và ` trong thân theo spec MDV2)
    def _fence(m):
        head = m.group(1) or ""
        body = (m.group(2) or "").replace("\\", "\\\\").replace("`", "\\`")
        return _stash("```" + head + "\n" + body + "```")
    t = re.sub(r"```([^\n`]*)\n?([\s\S]*?)```", _fence, t)
    # 2) inline code
    t = re.sub(r"`([^`\n]+)`",
               lambda m: _stash("`" + m.group(1).replace("\\", "\\\\").replace("`", "\\`") + "`"), t)
    # 3) link [text](url) - trong URL chỉ cần escape ')' và '\'; cho phép 1 tầng
    #    ngoặc lồng trong URL (kiểu wikipedia .../Python_(language))
    t = re.sub(r"\[([^\]\n]+)\]\((https?://(?:[^()\s]|\([^()\s]*\))+)\)",
               lambda m: _stash("[" + _esc_mdv2(m.group(1)) + "](" +
                                m.group(2).replace("\\", "\\\\").replace(")", "\\)") + ")"), t)
    # 4) heading → đậm
    t = re.sub(r"^#{1,6}\s+(.+?)\s*$",
               lambda m: _stash("*" + _esc_mdv2(m.group(1)) + "*"), t, flags=re.M)
    # 5) **đậm**
    t = re.sub(r"\*\*([^*\n]+)\*\*", lambda m: _stash("*" + _esc_mdv2(m.group(1)) + "*"), t)
    # 6) escape toàn bộ phần còn lại rồi trả placeholder về chỗ cũ
    t = _esc_mdv2(t)
    for k, v in ph.items():
        t = t.replace(k, v)
    return t


def _chunks(text: str, size: int = MAX_CHUNK) -> list:
    """Split at a paragraph, else a line, else a space, so a chunk never ends mid-word or mid-markup (a cut through
    `**bold**` made that chunk fail MarkdownV2 and go out as plain text)."""
    text = str(text or "")
    if len(text) <= size:
        return [text]
    out = []
    while len(text) > size:
        cut = text.rfind("\n\n", 0, size)
        if cut < size // 2:
            cut = text.rfind("\n", 0, size)
        if cut < size // 2:
            cut = text.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        out.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text.strip():
        out.append(text)
    return out


def other_text(msg: dict):
    """Messages with neither text nor a file (2026-11-20): before, they returned None and the turn was dropped in
    silence, so a customer sharing their delivery address or phone number got no answer at all."""
    loc = msg.get("location") or {}
    venue = msg.get("venue") or {}
    if venue:
        loc = venue.get("location") or loc
        place = " - ".join(x for x in (str(venue.get("title") or ""), str(venue.get("address") or "")) if x)
        return f"[location: {loc.get('latitude')}, {loc.get('longitude')} {place}]".replace(" ]", "]")
    if loc:
        return f"[location: {loc.get('latitude')}, {loc.get('longitude')}]"
    c = msg.get("contact") or {}
    if c:
        name = " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x)
        return localefmt.chu(f"[Người dùng gửi danh bạ: {name}: {c.get('phone_number') or ''}]",
                             f"[The user shared a contact: {name}: {c.get('phone_number') or ''}]")
    st = msg.get("sticker") or {}
    if st:
        return localefmt.chu(f"[Người dùng gửi một sticker {st.get('emoji') or ''}]".replace(" ]", "]"),
                             f"[The user sent a sticker {st.get('emoji') or ''}]".replace(" ]", "]"))
    poll = msg.get("poll") or {}
    if poll:
        opts = "; ".join(str(o.get("text") or "") for o in (poll.get("options") or []))
        return localefmt.chu(f"[Người dùng tạo bình chọn: {poll.get('question') or ''} ({opts})]",
                             f"[The user posted a poll: {poll.get('question') or ''} ({opts})]")
    return None


def _where(payload: dict, thread_id=None, reply_to=None) -> dict:
    """Add the forum topic and the quoted message to a send payload (both optional)."""
    if thread_id:
        payload["message_thread_id"] = thread_id
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    return payload


class TelegramBot(HangLuot):
    def __init__(self, token, chat_id, answer_fn, command_fn=None, callback_fn=None,
                 download_dir=None, commands=None, precheck_fn=None, event_fn=None,
                 giau_trang_thai=False, stt_fn=None, owner_user_ids=None):
        self.token = token
        # Giấu MỌI tin trạng thái/kỹ thuật của Javis, để cuộc trò chuyện đọc như người thật.
        # Bot của CHỦ để False (chủ cần thấy "đang gọi công cụ…", cần lệnh /stop); bot chuyên
        # trách nói với khách thì True. Xem khối chú thích ở đầu file.
        self.giau_trang_thai = bool(giau_trang_thai)
        # chat_id nhận chuỗi "id1,id2" hoặc list → whitelist NHIỀU người dùng chung 1 bot.
        self.chat_ids = parse_chat_ids(chat_id)
        self.owner_user_ids = parse_chat_ids(owner_user_ids) if owner_user_ids else []
        # Menu lệnh đẩy lên Telegram. Mặc định là menu của CHỦ; bot chuyên trách truyền menu
        # riêng vào đây. Trước đây ghim cứng BOT_COMMANDS nên bot chăm sóc khách hiện cho
        # khách thấy "/brain - Xem hoặc đổi brain (vault) của phiên này" - khai ra cả một tập
        # lệnh quản trị mà chính nó từ chối chạy.
        self.commands = BOT_COMMANDS if commands is None else list(commands)
        self.answer_fn = answer_fn          # async (text, meta, progress) -> str | {"text":..., "files":[...]}; progress(txt) = báo trạng thái trung gian
        self.command_fn = command_fn        # async (cmd, arg, chat, meta) -> dict|None
        self.prewarm_fn = None              # (chat) -> None, set by main.py: reopen the owner's warm engine
        self.silent_for_chat = None         # (chat) -> bool, set by the owner bot
        self.callback_fn = callback_fn      # async (data, chat) -> dict|None (bấm nút inline; chat = ai bấm)
        # Chốt chặn TRƯỚC khi tốn một lượt: sync (text, meta) -> None|dict. CHỈ `None` là chạy
        # tiếp; MỌI dict đều bỏ lượt, kể cả `{}` (chặn mà không nói gì). Đừng đổi thành kiểm
        # tra truthy: `{}` falsy nên lượt sẽ chạy tiếp, và đó đúng là con bọ đã sống ở đây.
        # `reply` trong dict (nếu có) được gửi thẳng như một câu nói thường.
        #
        # Vì sao chặn ở ĐÂY chứ không để answer_fn trả chuỗi rỗng: `_handle_turn` gửi tin
        # "🤔 đang xử lý…" NGAY trước khi gọi answer_fn, nên bot từ chối một tin trong nhóm lạ
        # vẫn kịp nhấp nháy một tin rồi xoá, và cuối cùng gửi "(không có nội dung)" vào mặt
        # người ngoài. Im lặng phải là im lặng thật, quyết ngay từ lúc chưa gửi gì.
        self.precheck_fn = precheck_fn
        # Tin DỊCH VỤ của nhóm: async (loai, thong_tin) -> None. Xem `_bao_su_kien`.
        self.event_fn = event_fn
        self.download_dir = download_dir    # str | callable(chat) -> str: nơi lưu file user gửi lên
        # Nghe tin thoại: async (bytes, tên file) -> dict như `stt.groq_nghe`. None = chưa đấu
        # (gửi tin thoại sẽ được trả lời là cần dán API key Groq ở trang Models). Nhận qua tham
        # số chứ không tự đọc settings: module này cố ý không biết gì về config của Javis.
        self.stt_fn = stt_fn
        self._task = None
        # ĐA PHIÊN: mỗi chat_id có lượt trả lời RIÊNG → các tài khoản chạy song song,
        # cùng 1 tài khoản vẫn tuần tự (1 lượt/lúc). Map chat_id(str) -> asyncio.Task.
        self._current = {}
        # Tin đến trong lúc chat đó đang bận, chờ trả lời xong lượt trước rồi gộp làm một lượt.
        # Human mode merges them here. Owner mode (0.213.0) hands them to the running turn first
        # (bot_gateway._steer); whatever that turn never read lands here too, for the next turn.
        # chat_id(str) -> {"texts": [str], "meta": dict}
        self._cho = {}
        self._stop = False
        self.offset = 0
        self.status = "off"      # off | starting | polling | conflict | error | stopped
        self.last_error = ""
        # Danh tính của CHÍNH con bot này, lấy bằng getMe lúc khởi động. Cần để biết một tin
        # trong nhóm có nhắc tên nó hay reply vào nó không - xem _build_meta.
        self.bot_id = 0
        self.bot_username = ""
        # Chế độ riêng tư của Telegram, đọc từ getMe (`can_read_all_group_messages`). True =
        # ĐÃ TẮT riêng tư ở BotFather, bot nhận mọi tin trong nhóm. False = còn bật (mặc định),
        # trong nhóm bot chỉ nhận tin nhắc tên nó, tin trả lời vào nó, và lệnh.
        #
        # Cần phơi ra vì nó im lặng vô hiệu hoá một tuỳ chọn của Javis: đặt bot "trả lời mọi
        # tin trong nhóm" mà riêng tư còn bật thì Telegram chặn từ trước khi Javis nhìn thấy,
        # và trang Chatbot cứ hiện xanh trong khi bot điếc một nửa.
        self.doc_moi_tin_nhom = False
        # getMe hỏng thì bot KHÔNG biết @username của chính nó, và lúc đó `_co_nhac_ten` trả
        # False cho MỌI tin - bot điếc trong mọi nhóm trong khi tin nhắn riêng vẫn chạy ngon
        # lành. Bản trước nuốt lỗi này bằng một dòng stderr rồi đặt trạng thái "polling", nên
        # thẻ vẫn xanh và không có chỗ nào nói ra. Giữ riêng khỏi `last_error` vì vòng lặp xoá
        # `last_error` sau mỗi lượt poll thành công, còn lỗi này thì vẫn còn nguyên đó.
        self.loi_danh_tinh = ""
        self._lan_hoi_danh_tinh = 0.0
        # Menu lệnh "/" đẩy lên Telegram hỏng thì cũng phải có chỗ nói ra. Xem `_day_menu_lenh`.
        self.loi_menu_lenh = ""
        # telegram-v2 stage A. Set by main.py after construction (this module knows nothing of Javis config):
        # state_dir enables the durable offset (A2), notify_fn(text, dedup) leaves a line in the bell inbox.
        self.state_dir = None
        self.notify_fn = None
        self._lanes = {}            # chat -> last queued command/callback/message task (A1, per-chat order)
        self._lane_tasks = set()    # strong refs so the loop does not lose a running lane task
        self._outbox = []           # final answers that could not be delivered (A3)
        self._flushing = False
        self._answered = {}         # chat -> deque of message_ids already answered (A4)
        self._running_mid = {}      # chat -> message_id of the running turn (A4)
        self._continue_meta = {}    # chat -> meta of the turn cut short by a stall (A7)
        self.last_update_at = 0.0   # wall time of the last update received (A6)
        self._poll_errors = collections.deque(maxlen=500)   # wall times of polling errors, last hour shown
        self._error_since = 0.0
        self.loop_restarts = 0
        # Stage D options (overridden from settings.telegram by main.restart_telegram).
        env_trace = os.getenv("JAVIS_TG_TRACE", "").strip().lower()
        self.trace_mode = env_trace if env_trace in TRACE_LEVELS else "all"
        try:
            self.status_delay_s = max(0.0, float(os.getenv("JAVIS_TG_TRACE_DELAY_S", "0")))
        except ValueError:
            self.status_delay_s = 0.0
        self.voice_reply_mode = "off"
        self.tts_fn = None
        self._topic = {}            # chat -> forum topic of its latest message (default for sends outside a turn)
        self._albums = {}           # media_group_id -> {"msgs": [...], "task": Task}

    def _ensure_v2_state(self):
        """Lazy-init stage A/D state when a caller builds an instance with TelegramBot.__new__."""
        d = self.__dict__
        d.setdefault("state_dir", None)
        d.setdefault("notify_fn", None)
        d.setdefault("_lanes", {})
        d.setdefault("_lane_tasks", set())
        d.setdefault("_outbox", [])
        d.setdefault("_flushing", False)
        d.setdefault("_answered", {})
        d.setdefault("_running_mid", {})
        d.setdefault("_continue_meta", {})
        d.setdefault("last_update_at", 0.0)
        if "_poll_errors" not in d:
            d["_poll_errors"] = collections.deque(maxlen=500)
        d.setdefault("_error_since", 0.0)
        d.setdefault("loop_restarts", 0)
        if "trace_mode" not in d:
            env_trace = os.getenv("JAVIS_TG_TRACE", "").strip().lower()
            d["trace_mode"] = env_trace if env_trace in TRACE_LEVELS else "all"
        if "status_delay_s" not in d:
            try:
                d["status_delay_s"] = max(0.0, float(os.getenv("JAVIS_TG_TRACE_DELAY_S", "0")))
            except ValueError:
                d["status_delay_s"] = 0.0
        d.setdefault("voice_reply_mode", "off")
        d.setdefault("tts_fn", None)
        d.setdefault("owner_user_ids", [])
        d.setdefault("edit_in_place", None)
        d.setdefault("_topic", {})
        d.setdefault("_albums", {})
        d.setdefault("album_wait_s", None)

    def _has_explicit_owners(self) -> bool:
        """Whether explicit owner user IDs are configured via settings or env."""
        self._ensure_v2_state()
        if any(str(x).strip() for x in (self.owner_user_ids or [])):
            return True
        return bool(os.getenv("JAVIS_TG_OWNER_IDS", "").strip())

    def _owner_user_ids_set(self) -> set[str]:
        """Allowed Telegram user IDs for inline control buttons (E5)."""
        self._ensure_v2_state()
        explicit = {str(x).strip() for x in (self.owner_user_ids or []) if str(x).strip()}
        if explicit:
            return explicit
        env_raw = os.getenv("JAVIS_TG_OWNER_IDS", "").strip()
        if env_raw:
            return {x.strip() for x in env_raw.split(",") if x.strip()}
        return {str(c).strip() for c in (self.chat_ids or []) if str(c).strip() and not str(c).strip().startswith("-")}

    def _audit_cb_denied(self, chat: str, frm_id: str, data: str) -> None:
        """Record an unauthorized callback attempt without secrets (E5/E6)."""
        act = str(data or "").split(":", 1)[0][:32]
        print(f"[telegram audit] denied callback chat={chat} user={frm_id or '?'} action={act}", file=sys.stderr)
        sd = getattr(self, "state_dir", None)
        if not sd:
            return
        try:
            p = Path(sd) / "tg_control_audit.jsonl"
            p.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "chat": str(chat or ""),
                "user": str(frm_id or ""),
                "action": f"callback:{act}",
                "result": "denied",
            }
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _resolve_trace_mode(self) -> str:
        env_trace = os.getenv("JAVIS_TG_TRACE", "").strip().lower()
        if env_trace in TRACE_LEVELS:
            return env_trace
        self._ensure_v2_state()
        raw = str(self.trace_mode or "all").strip().lower()
        return raw if raw in TRACE_LEVELS else "all"

    def _status_delay_s(self) -> float:
        raw_env = os.getenv("JAVIS_TG_TRACE_DELAY_S", "").strip()
        if raw_env:
            try:
                return max(0.0, float(raw_env))
            except ValueError:
                pass
        self._ensure_v2_state()
        try:
            return max(0.0, float(self.status_delay_s or 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _reaction_enabled(self) -> bool:
        return (not self.giau_trang_thai) and (
            os.getenv("JAVIS_TG_REACTION", "1").strip().lower() not in ("0", "false", "no", "off")
        )

    def _voice_reply_enabled(self) -> bool:
        self._ensure_v2_state()
        return (not self.giau_trang_thai) and str(self.voice_reply_mode or "off").strip().lower() == "auto"

    @staticmethod
    def _format_outgoing(chunk: str) -> tuple[str, str]:
        mode = _tg_parse_mode()
        if mode == "MarkdownV2":
            return md_to_mdv2(chunk), "MarkdownV2"
        return md_to_tg_html(chunk), "HTML"

    async def _react(self, client, chat, message_id, emoji: str) -> bool:
        """Best-effort emoji reaction via setMessageReaction (D2). Never blocks or raises."""
        if not self._reaction_enabled():
            return False
        return await self._react_any(client, chat, message_id, emoji)

    async def _react_any(self, client, chat, message_id, emoji: str) -> bool:
        """A reaction that IS the answer (a heart for "thanks"), so human mode may send it too."""
        if os.getenv("JAVIS_TG_REACTION", "1").strip().lower() in ("0", "false", "no", "off"):
            return False
        if not (client and message_id):
            return False
        try:
            d = await self._tg_call(
                client,
                "setMessageReaction",
                {
                    "chat_id": chat,
                    "message_id": int(message_id),
                    "reaction": [{"type": "emoji", "emoji": emoji}],
                },
            )
            return bool(d.get("ok"))
        except Exception:
            return False

    async def _ack_steer(self, client, chat, text, meta, live: bool):
        """Confirm queued mid-turn owner message with 👌 reaction, falling back to text bubble (D2)."""
        mid = (meta or {}).get("message_id") if isinstance(meta, dict) else None
        if mid and await self._react(client, chat, mid, "👌"):
            return
        await super()._ack_steer(client, chat, text, meta, live)

    async def send_voice(self, client, chat, audio_bytes: bytes, filename: str = "reply.mp3",
                         reply_to_message_id=None, thread_id=None) -> bool:
        """Send an audio voice bubble via Telegram sendVoice (D8)."""
        if not (client and audio_bytes):
            return False
        data = {"chat_id": str(chat)}
        thread_id = thread_id or self._topic_of(chat)
        if thread_id:
            data["message_thread_id"] = str(thread_id)
        if reply_to_message_id:
            data["reply_parameters"] = json.dumps({
                "message_id": int(reply_to_message_id),
                "allow_sending_without_reply": True,
            })
        d = await self._tg_call(
            client,
            "sendVoice",
            important=True,
            data=data,
            files={"voice": (filename, audio_bytes, "audio/mpeg")},
        )
        return bool(d.get("ok"))

    def _url(self, method):
        return TG_API.format(token=self.token, method=method)

    def _topic_of(self, chat):
        """Forum topic of the chat's latest message. `getattr`: some callers build the bot without `__init__`."""
        return (getattr(self, "_topic", None) or {}).get(str(chat))

    def _is_silent_chat(self, chat):
        policy = getattr(self, "silent_for_chat", None)
        return bool(chat and policy and policy(chat))

    async def _tg_call(self, client, method, payload=None, *, important=False, files=None, data=None,
                       retry_connect=False, retry_429=None):
        """One Bot API call with the stage A3 rules. Returns Telegram's JSON as a dict, never raises.

        - 429: an important call (final answer, file) or an explicit `retry_429=True` send waits exactly
          `retry_after` (up to MAX_RETRY_AFTER_S) and tries again; a status edit gives up at once, because it runs
          inside the engine's progress callback.
        - Network error or 5xx: an important call retries IMPORTANT_RETRIES times with a growing pause; anything
          else returns at once. The returned dict then carries `_network` (or `_rate_limited`) so the caller knows
          a plain-text resend would fail the same way.
        - `retry_connect=True` (menu taps, command replies): a CONNECT-phase failure is retried up to CONNECT_RETRIES
          times, since the request never left the machine. Status edits, typing and reactions leave it off.
        - Logs carry the method and the error TYPE only: an httpx exception text contains the URL, and the URL
          contains the bot token.
        """
        self._ensure_v2_state()
        if method.startswith("send") and method != "sendChatAction":
            message = data if files is not None else payload
            if (message and "disable_notification" not in message
                    and self._is_silent_chat(message.get("chat_id"))):
                if files is not None:
                    data = {**message, "disable_notification": "true"}
                else:
                    payload = {**message, "disable_notification": True}
        allow_429 = bool(important) if retry_429 is None else bool(retry_429)
        tries = IMPORTANT_RETRIES + 1 if important else 1
        connect_tries = max(tries, CONNECT_RETRIES + 1) if retry_connect else tries
        rate_tries = max(tries, 2) if allow_429 else tries
        max_attempts = max(connect_tries, rate_tries)
        last = {"ok": False, "description": "no attempt"}
        for i in range(max_attempts):
            kw = {"files": files, "data": data} if files is not None else {"json": payload}
            if files is None and isinstance(client, _ASYNC_CLIENT_CLS):
                kw["timeout"] = _send_timeout()
            try:
                r = await client.post(self._url(method), **kw)
            except _CONNECT_PHASE as e:
                last = {"ok": False, "_network": True, "description": type(e).__name__}
                if i + 1 < connect_tries:
                    await asyncio.sleep(0.5 * (2 ** i) if important else 0.2)
                    continue
                print(f"[telegram {method}] {type(e).__name__}", file=sys.stderr)
                return last
            except _TRANSIENT as e:
                last = {"ok": False, "_network": True, "description": type(e).__name__}
                if i + 1 < tries:
                    await asyncio.sleep(0.5 * (2 ** i))
                    continue
                print(f"[telegram {method}] {type(e).__name__}", file=sys.stderr)
                return last
            except Exception as e:  # noqa: BLE001 - a send must never raise into the turn
                print(f"[telegram {method}] {type(e).__name__}", file=sys.stderr)
                return {"ok": False, "_network": True, "description": type(e).__name__}
            code = getattr(r, "status_code", 200)
            try:
                d = r.json()
            except Exception:  # noqa: BLE001
                d = None
            if not isinstance(d, dict):
                d = {"ok": code == 200, **({} if code == 200 else {"description": f"HTTP {code}"})}
            if d.get("ok"):
                return d
            last = d
            if d.get("error_code") == 429 or code == 429:
                try:
                    wait = float((d.get("parameters") or {}).get("retry_after") or 1)
                except (TypeError, ValueError):
                    wait = 1.0
                d["_rate_limited"] = True
                if allow_429 and wait <= MAX_RETRY_AFTER_S and i + 1 < rate_tries:
                    print(f"[telegram {method}] 429, waiting {wait:.0f}s", file=sys.stderr)
                    await asyncio.sleep(wait)
                    continue
                return d
            if isinstance(code, int) and code >= 500:
                d["_network"] = True
                if i + 1 < tries:
                    await asyncio.sleep(0.5 * (2 ** i))
                    continue
            return d
        return last

    async def _day_menu_lenh(self, client):
        """Đẩy menu lệnh `/` lên Telegram - có KIỂM kết quả và đặt cho TỪNG PHẠM VI.

        Hai chỗ hỏng âm thầm mà bản cũ (`client.post(...)` trần trong try/except) không thấy:

        1. **Không đọc `ok`.** Telegram từ chối là trả HTTP 200 kèm `{"ok": false, "description":
           ...}` chứ không ném lỗi mạng, nên `except` không bắt được gì và code đi tiếp như đã
           đặt xong. Bot vẫn chạy hoàn hảo, chỉ là gõ `/` không sổ ra gì - đúng triệu chứng
           người dùng báo, và không để lại một dòng log nào.

        2. **Chỉ đặt phạm vi MẶC ĐỊNH.** Telegram chọn menu theo phạm vi HẸP nhất đang có, nên
           một danh sách cũ từng đặt cho `all_private_chats` (BotFather, hay một app khác từng
           dùng chung token này) sẽ CHE danh sách mặc định vĩnh viễn. Ghi đè thẳng vào hai
           phạm vi hẹp là chạm đúng chỗ đang che.

        Hỏng thì giữ lý do trong `loi_menu_lenh` (không dùng `last_error` vì vòng poll xoá nó
        sau mỗi lượt thành công) để trang Chatbot / trạng thái Telegram nói ra được.
        """
        loi = []
        for scope in (None, {"type": "all_private_chats"}, {"type": "all_group_chats"}):
            payload = {"commands": self.commands}
            if scope:
                payload["scope"] = scope
            ten = scope["type"] if scope else "default"
            d = await self._tg_call(client, "setMyCommands", payload)
            if not d.get("ok"):
                loi.append(f"{ten}: {d.get('description') or 'setMyCommands failed'}")
        if loi:
            self.loi_menu_lenh = localefmt.chu(
                "Không đặt được menu lệnh / trên Telegram (" + "; ".join(loi) + "). "
                "Bot vẫn hiểu lệnh khi gõ tay, chỉ là danh sách không tự sổ ra.",
                "Could not set the / command menu on Telegram (" + "; ".join(loi) + "). "
                "The bot still understands typed commands, the list just does not pop up.")
            print(f"[telegram setMyCommands] {'; '.join(loi)}", file=sys.stderr)
        else:
            self.loi_menu_lenh = ""

    async def _send(self, client, chat, text, reply_markup=None, *, important=False,
                    reply_to_message_id=None, thread_id=None, reply_to=None):
        """Send a reply, split into chunks. Returns True when a chunk fell back to plain text (G0 timing).

        `important=True` (the final answer of a turn): transient failures are retried, and what still could not be
        delivered waits in the outbox until polling recovers, with one line in the bell inbox (A3)."""
        self._ensure_v2_state()
        # "(không có nội dung)" là một dòng gỡ lỗi. Ở chế độ người thật thì thà không nói gì
        # còn hơn nói ra một câu chỉ có nghĩa với người viết code.
        if not str(text or "").strip() and self.giau_trang_thai:
            return
        text = text or "(không có nội dung)"
        silent = self._is_silent_chat(chat)
        tid = thread_id or self._topic_of(chat)
        rep_id = reply_to_message_id if reply_to_message_id is not None else reply_to
        fell_back, rest = await self._send_chunks(
            client, chat, text, reply_markup, important=important, reply_to_message_id=rep_id,
            silent=True if silent else None, thread_id=tid,
        )
        if rest and important:
            self._queue_outbox(chat, rest, reply_markup, silent=silent, thread_id=tid)
        return fell_back

    async def _send_chunks(self, client, chat, text, reply_markup=None, *, important=False,
                           reply_to_message_id=None, silent=None, thread_id=None):
        """-> (fell_back, undelivered text). Stops at the first chunk lost to the network or a rate limit."""
        fell_back = False   # G0: True when a chunk went out as plain text after markup failed
        raw_text = str(text or "")
        parts = bot_split.outgoing(raw_text, bot_split.splits("telegram")) if self.giau_trang_thai else [raw_text]
        chunks = [chunk for part in parts for chunk in (smart_split_message(part, 3500) or [part])]
        attach_full_md = important and (not self.giau_trang_thai) and len(chunks) > 4
        if attach_full_md:
            note = localefmt.chu(
                "\n\n📎 Nội dung dài, bản đầy đủ nằm trong tệp .md đính kèm bên dưới.",
                "\n\n📎 Full long response is attached as a .md file below.",
            )
            head = smart_split_message(chunks[0][:max(200, 3500 - len(note))] + note, 3500)[0]
            send_list = [head]
        else:
            send_list = chunks

        for idx, chunk in enumerate(send_list):
            base = _where(
                {"chat_id": chat, "text": chunk},
                thread_id,
                int(reply_to_message_id) if (reply_to_message_id and idx == 0) else None,
            )
            if silent is not None:
                base["disable_notification"] = silent
            if reply_markup is not None and idx == len(send_list) - 1:
                base["reply_markup"] = reply_markup   # nút chỉ gắn vào tin cuối
            # Formatted (HTML by default, MDV2 via JAVIS_TG_PARSE=mdv2) first, plain text fallback on 400.
            formatted_text, pmode = self._format_outgoing(chunk)
            modes = (True, False) if len(formatted_text) <= 4096 else (False,)
            for use_fmt in modes:
                payload = dict(base)
                if use_fmt:
                    payload["text"] = formatted_text
                    payload["parse_mode"] = pmode
                d = await self._tg_call(client, "sendMessage", payload, important=important,
                                        retry_connect=True, retry_429=True)
                if d.get("ok"):
                    if not self.giau_trang_thai and base.get("reply_markup"):
                        try:
                            import telegram_control
                            telegram_control.attach_card(self, client, chat,
                                (d.get("result") or {}).get("message_id"), base["reply_markup"])
                        except Exception:
                            pass
                    if not use_fmt:
                        fell_back = True
                    break
                if d.get("_network") or d.get("_rate_limited"):
                    rem = raw_text if attach_full_md and idx == 0 else "".join(send_list[idx:])
                    return fell_back, rem
                if not use_fmt:
                    print(f"[telegram send] plain vẫn lỗi: {str(d.get('description') or '')[:200]}",
                          file=sys.stderr)

        if attach_full_md:
            data = {"chat_id": str(chat)}
            if thread_id:
                data["message_thread_id"] = str(thread_id)
            if silent is not None:
                data["disable_notification"] = "true" if silent else "false"
            d_doc = await self._tg_call(
                client,
                "sendDocument",
                important=important,
                data=data,
                files={"document": ("reply.md", raw_text.encode("utf-8"), "text/markdown; charset=utf-8")},
            )
            if not d_doc.get("ok") and not self.giau_trang_thai:
                warning = _where({"chat_id": chat, "text": localefmt.chu(
                        "⚠ Không gửi được tệp .md đính kèm.",
                        "⚠ Could not upload the full .md attachment.",
                    )}, thread_id)
                if silent is not None:
                    warning["disable_notification"] = silent
                await self._tg_call(client, "sendMessage", warning)
        return fell_back, ""

    # ---- A3: answers that could not be delivered wait here until the connection is back ----
    def _queue_outbox(self, chat, text, reply_markup=None, *, silent=None, thread_id=None):
        self._ensure_v2_state()
        if len(self._outbox) >= OUTBOX_MAX:
            self._outbox.pop(0)
        self._outbox.append({"chat": chat, "text": text, "markup": reply_markup,
                             "at": time.time(), "silent": silent, "thread_id": thread_id})
        print(f"[telegram outbox] chat={chat} answer queued ({len(text)} chars)", file=sys.stderr)
        self._notify(localefmt.chu(
            "Javis chưa gửi được một câu trả lời qua Telegram vì mất kết nối. Câu trả lời đang chờ và sẽ tự gửi "
            "khi kết nối Telegram trở lại.",
            "Javis could not deliver an answer on Telegram because the connection dropped. It is waiting and goes "
            "out on its own once Telegram is reachable again."), dedup=f"tg-outbox:{time.strftime('%Y-%m-%d-%H')}")

    async def _flush_outbox(self, client):
        self._ensure_v2_state()
        if self._flushing or not self._outbox:
            return
        self._flushing = True
        try:
            while self._outbox:
                item = self._outbox[0]
                if time.time() - item["at"] > OUTBOX_MAX_AGE_S:
                    self._outbox.pop(0)
                    print(f"[telegram outbox] chat={item['chat']} answer dropped (too old)", file=sys.stderr)
                    continue
                _, rest = await self._send_chunks(client, item["chat"], item["text"], item.get("markup"),
                                                  silent=item.get("silent"), thread_id=item.get("thread_id"))
                if rest:
                    item["text"] = rest
                    return      # still down: try again at the next healthy poll
                self._outbox.pop(0)
        finally:
            self._flushing = False

    def _notify(self, text, dedup=""):
        self._ensure_v2_state()
        fn = self.notify_fn
        if not fn:
            return
        try:
            fn(text, dedup)
        except Exception as e:  # noqa: BLE001 - a missed bell line never breaks the bot
            print(f"[telegram notify] {type(e).__name__}", file=sys.stderr)

    async def send_text(self, chat, text):
        """Gửi MỘT tin chữ và NÓI KẾT QUẢ. Trả (ok, lỗi).

        `_send` ở trên nuốt lỗi (nó phục vụ vòng trả lời, nơi không có ai để báo). Hộp thư
        hội thoại thì cần biết tin có đi hay không, vì chủ đang nhìn vào ô soạn tin và một
        câu "đã gửi" sai còn tệ hơn một câu lỗi. Không cần poller đang chạy: mở client riêng.
        """
        text = str(text or "").strip()
        if not text:
            return False, "tin rỗng"
        loi = ""
        chunks = smart_split_message(text, 3500) or [text]
        async with httpx.AsyncClient(timeout=_send_timeout()) as client:
            for chunk in chunks:
                da_gui = False
                formatted_text, pmode = self._format_outgoing(chunk)
                modes = (True, False) if len(formatted_text) <= 4096 else (False,)
                for use_fmt in modes:
                    payload = {"chat_id": chat, "text": formatted_text if use_fmt else chunk}
                    if use_fmt:
                        payload["parse_mode"] = pmode
                    d = await self._tg_call(client, "sendMessage", payload, important=True)
                    if d.get("ok"):
                        da_gui = True
                        break
                    loi = str(d.get("description") or "Telegram rejected")
                    if d.get("_network") or d.get("_rate_limited"):
                        return False, loi
                if not da_gui:
                    return False, loi or "Telegram từ chối"
        return True, ""

    async def send_file(self, path, caption="", chat=None, *, silent=None, thread_id=None):
        """Gửi 1 file tới chat (mặc định ID ĐẦU TIÊN trong whitelist - chủ bot).
        Ảnh nhỏ → sendPhoto (có preview), video → sendVideo, còn lại / bị từ chối → sendDocument.
        Trả (ok, error)."""
        chat = chat or (self.chat_ids[0] if self.chat_ids else "")
        if not chat:
            return False, "Chưa cấu hình chat_id"
        try:
            p = Path(str(path))
            if not p.is_file():
                return False, f"File không tồn tại: {path}"
            size = p.stat().st_size
            if size == 0:
                return False, "File rỗng"
            if size > MAX_DOC_MB * 1024 * 1024:
                return False, f"File {size // (1024 * 1024)}MB vượt trần {MAX_DOC_MB}MB của Telegram bot"
            content = p.read_bytes()
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        caption = (caption or "")[:1000]
        data = {"chat_id": chat}
        thread_id = thread_id or self._topic_of(chat)
        if thread_id:
            data["message_thread_id"] = str(thread_id)
        if silent is not None:
            data["disable_notification"] = "true" if silent else "false"
        if caption:
            data["caption"] = caption
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=CONNECT_TIMEOUT_S)) as client:
            if p.suffix.lower() in IMG_EXTS and size <= MAX_PHOTO_MB * 1024 * 1024:
                d = await self._tg_call(client, "sendPhoto", important=True, data=data,
                                        files={"photo": (p.name, content)})
                if d.get("ok"):
                    return True, ""
                # image rejected (size/format) -> fall back to sendDocument unless transport/429 failed
                if d.get("_network") or d.get("_rate_limited"):
                    return False, str(d.get("description") or "sendPhoto failed")
            elif p.suffix.lower() in VIDEO_EXTS and size <= MAX_VIDEO_MB * 1024 * 1024:
                # Plays in the chat instead of arriving as a file to download (2026-11-20).
                d = await self._tg_call(client, "sendVideo", important=True, data=data,
                                        files={"video": (p.name, content)})
                if d.get("ok"):
                    return True, ""
                if d.get("_network") or d.get("_rate_limited"):
                    return False, str(d.get("description") or "sendVideo failed")
            elif p.suffix.lower() in AUDIO_EXTS:
                d = await self._tg_call(client, "sendAudio", important=True, data=data,
                                        files={"audio": (p.name, content)})
                if d.get("ok"):
                    return True, ""
                if d.get("_network") or d.get("_rate_limited"):
                    return False, str(d.get("description") or "sendAudio failed")
            d = await self._tg_call(client, "sendDocument", important=True, data=data,
                                    files={"document": (p.name, content)})
            if d.get("ok"):
                return True, ""
            return False, str(d.get("description") or "sendDocument failed")

    async def _typing(self, client, chat, thread_id=None):
        await self._tg_call(client, "sendChatAction",
                            _where({"chat_id": chat, "action": "typing"}, thread_id))

    async def _pause(self, secs: float):
        await asyncio.sleep(secs)

    async def _send_bubbles(self, client, chat, bubbles, *, reply_markup=None,
                            reply_to_message_id=None, thread_id=None) -> bool:
        """Send short bubbles with a "typing…" pause before each one after the first. -> fell_back."""
        fell_back = False
        waited = 0.0
        last = len(bubbles) - 1
        for idx, bubble in enumerate(bubbles):
            if idx:
                await self._typing(client, chat, thread_id)
                secs = min(bubble_typing_delay(bubble), max(0.0, BUBBLE_DELAY_TOTAL_S - waited))
                if secs > 0:
                    await self._pause(secs)
                    waited += secs
            fb = await self._send(
                client, chat, bubble, reply_markup=reply_markup if idx == last else None,
                important=True, reply_to_message_id=reply_to_message_id if idx == 0 else None,
                thread_id=thread_id,
            )
            fell_back = fell_back or bool(fb)
        return fell_back

    async def _giu_typing(self, client, chat, thread_id=None):
        """Giữ chấm "đang nhập…" sáng suốt cả lượt trả lời (chế độ người thật).

        Đây là thứ THAY THẾ tin "🤔 Javis đang xử lý…": người đang chờ vẫn thấy đầu kia có
        động tĩnh, nhưng thấy đúng cái một người thật để lại chứ không phải một tin nhắn máy.
        Telegram tự tắt chấm sau ~5 giây nên phải nhắc lại đều.
        """
        while True:
            await self._typing(client, chat, thread_id)
            await asyncio.sleep(TYPING_MOI_GIAY)

    # ---- Tin TRẠNG THÁI: gửi IM LẶNG → cập nhật theo tiến trình → ở lại làm dòng vết ----
    async def _send_status(self, client, chat, text, thread_id=None, reply_to=None):
        """Gửi 1 tin trạng thái (plain, không markdown) → trả message_id để sửa sau.

        `disable_notification` là phần quan trọng chứ không phải chi tiết làm đẹp. Trước đây
        mỗi lượt hỏi nổ HAI thông báo lên điện thoại: một cái "🤔 Javis đang xử lý…" hoàn toàn
        vô nghĩa, rồi mới tới câu trả lời. Tin này chỉ để NHÌN trong lúc chờ, không phải để
        gọi người ta ra xem, nên nó đi im. Sửa tin (`editMessageText`) vốn không nổ thông báo,
        nên cả lượt chỉ còn đúng một tiếng chuông: lúc câu trả lời thật được gửi.
        """
        d = await self._tg_call(
            client,
            "sendMessage",
            _where({"chat_id": chat, "text": text, "disable_notification": True}, thread_id, reply_to),
        )
        try:
            if d.get("ok"):
                return d["result"]["message_id"]
        except Exception:  # noqa: BLE001
            pass
        return None

    async def _edit_status(self, client, chat, mid, text, reply_markup=None):
        if not mid:
            return
        payload = {"chat_id": chat, "message_id": mid, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._tg_call(client, "editMessageText", payload)

    async def _edit_formatted(self, client, chat, mid, text, reply_markup=None, *, important=False,
                              retry_connect=False):
        """Edit a message with formatted HTML/MDV2, falling back to plain text on Telegram parse rejection."""
        if not mid:
            return {"ok": False, "description": "missing message_id"}
        raw = str(text or "")
        formatted_text, pmode = self._format_outgoing(raw)
        modes = (True, False) if len(formatted_text) <= 4096 else (False,)
        last = {"ok": False, "description": "no attempt"}
        for use_fmt in modes:
            payload = {
                "chat_id": chat,
                "message_id": mid,
                "text": formatted_text if use_fmt else raw[:4096],
            }
            if use_fmt:
                payload["parse_mode"] = pmode
            if reply_markup is not None:
                payload["reply_markup"] = reply_markup
            d = await self._tg_call(client, "editMessageText", payload, important=important,
                                    retry_connect=retry_connect)
            last = d
            if d.get("ok"):
                return d
            desc = str(d.get("description") or "").lower()
            if "message is not modified" in desc or d.get("_network") or d.get("_rate_limited"):
                return d
        return last

    @staticmethod
    def _edit_in_place_enabled() -> bool:
        return os.environ.get("JAVIS_TG_EDIT_IN_PLACE", "1").strip().lower() not in ("0", "false", "no", "off")

    async def _edit_reply_in_place(self, client, chat, mid, text, *, clear_markup=False):
        """Edit status message into a formatted final reply (B1/D4). Returns (ok, fmt_fallback)."""
        if not mid:
            return False, False
        formatted_text, pmode = self._format_outgoing(text)
        modes = (True, False) if len(formatted_text) <= 4096 else (False,)
        for use_fmt in modes:
            payload = {
                "chat_id": chat,
                "message_id": mid,
                "text": formatted_text if use_fmt else text,
            }
            if use_fmt:
                payload["parse_mode"] = pmode
            if clear_markup:
                payload["reply_markup"] = {"inline_keyboard": []}
            d = await self._tg_call(client, "editMessageText", payload, important=True)
            if d.get("ok"):
                return True, (not use_fmt)
            desc = str(d.get("description") or "").lower()
            if "message is not modified" in desc:
                return True, (not use_fmt)
            if d.get("_network") or d.get("_rate_limited"):
                return False, False
        return False, False

    def _dong_vet(self, tools, giay):
        """Chữ CUỐI CÙNG của tin trạng thái. Luật nằm ở `bot_gateway.dong_vet` (dùng chung
        với kênh Zalo); giữ phương thức này làm cửa cho test và cho chỗ gọi đọc dễ."""
        return dong_vet(tools, giay)

    @staticmethod
    def _extract_forward_label(msg: dict) -> str:
        """Extract original sender/chat name from Telegram forward_origin or legacy fields."""
        fo = msg.get("forward_origin")
        if isinstance(fo, dict):
            ftype = str(fo.get("type") or "")
            if ftype == "user":
                u = fo.get("sender_user") or {}
                nm = " ".join(x for x in (u.get("first_name", ""), u.get("last_name", "")) if x).strip()
                un = str(u.get("username") or "").strip()
                return nm or (f"@{un}" if un else "")
            if ftype == "hidden_user":
                return str(fo.get("sender_user_name") or "").strip()
            if ftype in ("chat", "channel"):
                ch = fo.get("sender_chat") or fo.get("chat") or {}
                title = str(ch.get("title") or ch.get("username") or "").strip()
                sig = str(fo.get("author_signature") or "").strip()
                return f"{title} ({sig})" if (title and sig) else (title or sig)
        ff = msg.get("forward_from")
        if isinstance(ff, dict):
            nm = " ".join(x for x in (ff.get("first_name", ""), ff.get("last_name", "")) if x).strip()
            return nm or str(ff.get("username") or "").strip()
        fc = msg.get("forward_from_chat")
        if isinstance(fc, dict):
            return str(fc.get("title") or fc.get("username") or "").strip()
        return str(msg.get("forward_sender_name") or "").strip()

    @staticmethod
    def _describe_special_message(msg: dict) -> str:
        """Format non-text Telegram updates (location, venue, contact, poll, sticker, animation)."""
        if not isinstance(msg, dict):
            return ""
        cap = (msg.get("caption") or "").strip()
        if msg.get("venue"):
            v = msg["venue"]
            loc = v.get("location") or {}
            coords = f"{loc.get('latitude')}, {loc.get('longitude')}" if ("latitude" in loc and "longitude" in loc) else ""
            title = str(v.get("title") or "").strip()
            addr = str(v.get("address") or "").strip()
            desc = f"[Người dùng gửi địa điểm qua Telegram: {title}"
            if addr:
                desc += f" - {addr}"
            if coords:
                desc += f" ({coords})"
            desc += "]"
            return f"{desc}\n{cap}" if cap else desc
        if msg.get("location"):
            loc = msg["location"]
            live = f", chia sẻ trực tiếp {loc['live_period']}s" if loc.get("live_period") else ""
            desc = f"[Người dùng chia sẻ vị trí qua Telegram: {loc.get('latitude')}, {loc.get('longitude')}{live}]"
            return f"{desc}\n{cap}" if cap else desc
        if msg.get("contact"):
            c = msg["contact"]
            nm = " ".join(x for x in (c.get("first_name", ""), c.get("last_name", "")) if x).strip() or "liên hệ"
            ph = str(c.get("phone_number") or "").strip()
            desc = f"[Người dùng gửi danh bạ qua Telegram: {nm}" + (f" ({ph})" if ph else "") + "]"
            return f"{desc}\n{cap}" if cap else desc
        if msg.get("poll"):
            p = msg["poll"]
            q = str(p.get("question") or "").strip()
            opts = [str(o.get("text") or "").strip() for o in (p.get("options") or []) if o.get("text")]
            ptype = str(p.get("type") or "regular")
            desc = f"[Người dùng gửi bình chọn ({ptype}): {q}"
            if opts:
                desc += " | Lựa chọn: " + "; ".join(f"{i + 1}. {o}" for i, o in enumerate(opts[:10]))
            desc += "]"
            return desc
        if msg.get("sticker"):
            st = msg["sticker"]
            emo = str(st.get("emoji") or "").strip()
            sname = str(st.get("set_name") or "").strip()
            desc = "[Người dùng gửi sticker" + (f" {emo}" if emo else "") + (f" (bộ {sname})" if sname else "") + "]"
            return desc
        if msg.get("animation"):
            an = msg["animation"]
            fn = str(an.get("file_name") or "animation.gif")
            dur = an.get("duration")
            dur_s = f", {dur}s" if dur else ""
            desc = f"[Người dùng gửi ảnh động GIF ({fn}{dur_s}) - hãy dựa vào caption hoặc hỏi thêm nếu cần.]"
            return f"{desc}\n{cap}" if cap else desc
        return ""

    # ---- Meta kênh: engine cần biết tin đến từ đâu (DM/nhóm, ai gửi) ----
    def _build_meta(self, msg):
        chat_obj = msg.get("chat") or {}
        frm = msg.get("from") or {}
        name = " ".join(x for x in (frm.get("first_name", ""), frm.get("last_name", "")) if x).strip()
        rep = msg.get("reply_to_message") or {}
        rep_txt = str(rep.get("text") or rep.get("caption") or "").strip()
        fwd_lbl = self._extract_forward_label(msg)
        co_media = bool(msg.get("document") or msg.get("photo") or msg.get("voice")
                        or msg.get("audio") or msg.get("video") or msg.get("video_note")
                        or msg.get("animation"))
        return {
            "platform": "telegram",
            "chat_id": str(chat_obj.get("id", "")),
            "chat_type": chat_obj.get("type", ""),
            "chat_title": chat_obj.get("title", ""),
            "user_name": name,
            "username": frm.get("username", ""),
            # id NGƯỜI gửi (khác chat_id trong nhóm). Hộp thư hội thoại dùng nó làm khoá khách.
            "user_id": str(frm.get("id") or ""),
            "message_id": msg.get("message_id"),
            "bot_username": self.bot_username,
            "mentioned": self._co_nhac_ten(msg),
            "reply_to_bot": self._la_reply_bot(msg),
            "has_attachments": co_media,
            "is_voice": bool(msg.get("voice") or msg.get("audio")),
            "reply_to_message_id": rep.get("message_id"),
            "reply_to_text": rep_txt[:500] if rep_txt else "",
            "forwarded_from": fwd_lbl[:120] if fwd_lbl else "",
            "media_group_id": str(msg.get("media_group_id") or "").strip(),
            # Forum topic of the message (2026-11-20): the answer goes back into it. Only for a real topic message:
            # a plain supergroup also puts `message_thread_id` on replies, and sending with it there fails.
            "thread_id": msg.get("message_thread_id") if msg.get("is_topic_message") else None,
            **({"video_path": msg["_video_path"]} if msg.get("_video_path") else {}),
        }

    def _co_nhac_ten(self, msg):
        """Tin này có nhắc tên CHÍNH con bot này không.

        Cần cho bot chuyên trách trong nhóm: mặc định nó chỉ mở miệng khi được gọi tên. Trước
        0.19.1 hai cờ này không ai gắn, nên luật "chỉ trả lời khi được gọi tên" đọc phải None
        và bot IM trong mọi nhóm - hỏng đúng kiểu im lặng, không log, không báo.

        Hai đường nhắc của Telegram, phải nhận cả hai:
          - `mention`: khách gõ "@ten_bot", entity chỉ cho offset/length nên phải cắt chuỗi ra so.
          - `text_mention`: khách bấm chọn từ danh sách thành viên, không có "@" trong chữ,
            danh tính nằm ở `entity.user.id`.
        """
        if not (self.bot_username or self.bot_id):
            return False
        u = "@" + str(self.bot_username or "").lower()
        for khoa_text, khoa_ent in (("text", "entities"), ("caption", "caption_entities")):
            s = msg.get(khoa_text) or ""
            for e in (msg.get(khoa_ent) or []):
                loai = e.get("type")
                if loai == "mention" and self.bot_username:
                    off, ln = e.get("offset") or 0, e.get("length") or 0
                    if s[off:off + ln].lower() == u:
                        return True
                elif loai == "text_mention" and self.bot_id:
                    if (e.get("user") or {}).get("id") == self.bot_id:
                        return True
        # Không có entity nào khớp: rơi xuống so chuỗi thô. Cần vì `entities` là thứ Telegram
        # gắn thêm chứ không phải một bảo đảm - tin chuyển tiếp, tin do bot khác dựng lại, và
        # vài client đã thấy về tới nơi mà không kèm entity nào. Bỏ nhánh này thì đúng cái ca
        # "gọi tên mà bot im" quay lại, và nó im lặng không log gì.
        #
        # Chặn hậu tố ở cuối: "@shopbot" và "@shopbotvn" là hai username hợp lệ khác nhau, và
        # so chuỗi trần trụi thì con thứ nhất nhận vơ mọi câu gọi con thứ hai.
        if self.bot_username:
            re_ten = re.compile(re.escape(u) + r"(?![A-Za-z0-9_])", re.I)
            for khoa_text in ("text", "caption"):
                if re_ten.search(str(msg.get(khoa_text) or "")):
                    return True
        return False

    def _anh_cua_tin_duoc_tra_loi(self, msg):
        """Tin này trả lời vào một ẢNH (ảnh thường, hoặc ảnh gửi dạng file) VÀ đang gọi bot: trả một tin giả chỉ mang ảnh đó
        để `_ingest_attachment` tải về. Không gọi bot (trong nhóm) thì None: không tải ảnh của người khác cho vui.

        Telegram gửi kèm nguyên tin được trả lời trong `reply_to_message`, kể cả khi tin gốc chưa từng tới bot (chế độ riêng
        tư đang bật), nên đây là cách chắc nhất để bot thấy một ảnh trong nhóm."""
        rep = msg.get("reply_to_message") or {}
        doc = rep.get("document") or {}
        la_anh_file = str(doc.get("mime_type") or "").startswith("image/")
        if not (rep.get("photo") or la_anh_file):
            return None
        rieng = str((msg.get("chat") or {}).get("type") or "") == "private"
        if not (rieng or self._co_nhac_ten(msg) or self._la_reply_bot(msg)):
            return None
        return {"photo": rep.get("photo") or [], "document": doc if la_anh_file else None,
                "chat": msg.get("chat") or {}, "message_id": rep.get("message_id")}

    def _file_of_replied_message(self, msg):
        """Return synthetic message for non-image document/voice in reply_to_message when calling the bot."""
        rep = msg.get("reply_to_message") or {}
        doc = rep.get("document") or {}
        voice = rep.get("voice") or rep.get("audio")
        if not (doc or voice):
            return None
        if str(doc.get("mime_type") or "").startswith("image/"):
            return None
        rieng = str((msg.get("chat") or {}).get("type") or "") == "private"
        if not (rieng or self._co_nhac_ten(msg) or self._la_reply_bot(msg)):
            return None
        return {
            "document": doc or None,
            "voice": rep.get("voice"),
            "audio": rep.get("audio"),
            "chat": msg.get("chat") or {},
            "message_id": rep.get("message_id"),
        }

    def _la_reply_bot(self, msg):
        """Tin này có phải reply vào một tin của CHÍNH con bot này không.

        So theo id chứ không theo cờ `is_bot`: trong nhóm có thể có nhiều bot, reply vào bot
        khác mà tính là gọi mình thì bot chen ngang vào việc của người ta.
        """
        rep = msg.get("reply_to_message") or {}
        return bool(self.bot_id) and (rep.get("from") or {}).get("id") == self.bot_id

    async def _hoi_danh_tinh(self, client, lan=3):
        """getMe: bot phải biết @username và id của CHÍNH NÓ. Hỏng cái này là điếc trong nhóm.

        Vì sao đáng một hàm riêng có thử lại: getMe hỏng thì bot vẫn poll, vẫn trả lời tin
        nhắn riêng hoàn hảo, chỉ **im trong mọi nhóm** -
        vì `_co_nhac_ten` không có gì để so nên trả False cho mọi tin. Triệu chứng đó (riêng
        thì được, nhóm im re) trùng khít với chế độ riêng tư của Telegram, nên đứng ngoài nhìn
        không thể phân biệt được hai nguyên nhân, và cả hai đều không để lại dấu vết nào.

        Một cú mạng hỏng đúng giây khởi động là đủ. Nên: thử lại, và thất bại thì GIỮ LẠI lý do
        cho trang Chatbot nói ra, chứ không nuốt bằng một dòng stderr.
        """
        self._lan_hoi_danh_tinh = time.monotonic()
        loi = ""
        for i in range(max(1, lan)):
            try:
                kw = {"timeout": SEND_TIMEOUT_S} if isinstance(client, _ASYNC_CLIENT_CLS) else {}
                r = await client.get(self._url("getMe"), **kw)
                d = r.json() or {}
                me = d.get("result") or {}
                if me.get("id"):
                    self.bot_id = me["id"]
                    self.bot_username = me.get("username") or ""
                    self.doc_moi_tin_nhom = bool(me.get("can_read_all_group_messages"))
                    self.loi_danh_tinh = ""
                    return True
                loi = str(d.get("description") or f"getMe HTTP {r.status_code}")
            except Exception as e:
                loi = type(e).__name__
            if i < lan - 1:
                await asyncio.sleep(2 ** i)
        self.loi_danh_tinh = localefmt.chu(
            f"Không hỏi được danh tính bot từ Telegram ({loi}). Bot vẫn trả lời tin nhắn RIÊNG, "
            "nhưng trong nhóm nó không nhận ra được ai đang gọi tên mình nên sẽ im. "
            "Tắt rồi bật lại bot để thử lại.",
            f"Could not get the bot's identity from Telegram ({loi}). The bot still answers PRIVATE "
            "messages, but in groups it cannot tell who is calling it, so it stays silent. "
            "Turn the bot off and on again to retry.")
        print(f"[telegram getMe] {loi}", file=sys.stderr)
        return False

    async def _bao_su_kien(self, msg):
        """Tin DỊCH VỤ của nhóm - thứ Javis nghe được BẤT KỂ chế độ riêng tư của Telegram.

        Ba loại đáng quan tâm, cả ba đều là lúc "im lặng" nghĩa là hỏng:

          - **vao_nhom**: có người vừa thả bot vào một nhóm. Đây là lúc DUY NHẤT biết được id
            nhóm mà không bắt chủ đi gõ /id rồi chép tay sang dashboard.
          - **roi_nhom**: bot bị đá ra. Không dọn thì trang Chatbot còn nhắc mãi một nhóm
            không còn nữa.
          - **nhom_nang_cap**: nhóm thường lên siêu nhóm thì Telegram ĐỔI id (thêm tiền tố
            -100). Danh sách nhóm chủ khai lúc trước lập tức trỏ vào một id không còn tồn tại,
            và bot im trong đúng cái nhóm nó vừa trả lời được hôm qua.
        """
        if not self.event_fn:
            return
        chat_obj = msg.get("chat") or {}
        loai = ""
        if self.bot_id and any((u or {}).get("id") == self.bot_id
                               for u in (msg.get("new_chat_members") or [])):
            loai = "vao_nhom"
        elif self.bot_id and (msg.get("left_chat_member") or {}).get("id") == self.bot_id:
            loai = "roi_nhom"
        elif msg.get("migrate_to_chat_id"):
            loai = "nhom_nang_cap"
        elif str(chat_obj.get("type") or "private") != "private":
            # Bất kỳ tin nào về từ một nhóm. Nghe cả loại này vì nó là đường DUY NHẤT còn chắc
            # chắn khi chế độ riêng tư của Telegram đang bật: lệnh `/...` luôn về tới nơi, còn
            # tin nhắc tên thì chưa chắc. Không nghe thì gõ /id trong nhóm xong quay lại
            # dashboard vẫn không thấy nhóm nào - đúng ngõ cụt cần tránh.
            loai = "thay_nhom"
        if not loai:
            return
        try:
            await self.event_fn(loai, {
                "chat_id": str(chat_obj.get("id", "")),
                "chat_title": chat_obj.get("title", ""),
                "chat_type": chat_obj.get("type", ""),
                "chat_id_moi": str(msg.get("migrate_to_chat_id") or ""),
            })
        except Exception as e:
            print(f"[telegram sự kiện nhóm] {type(e).__name__}", file=sys.stderr)

    # ---- Tải một file từ Telegram về BỘ NHỚ (không ghi đĩa) ----
    async def _tai_ve_ram(self, client, file_id):
        """Trả (bytes, loi). Dùng cho tin thoại: nghe xong là xong, không cần để lại file."""
        try:
            kw = {"timeout": SEND_TIMEOUT_S} if isinstance(client, _ASYNC_CLIENT_CLS) else {}
            r = await client.get(self._url("getFile"), params={"file_id": file_id}, **kw)
            fp = ((r.json() or {}).get("result") or {}).get("file_path")
            if not fp:
                return b"", "Telegram không trả đường dẫn file"
            rr = await client.get(f"https://api.telegram.org/file/bot{self.token}/{fp}",
                                  timeout=httpx.Timeout(180.0))
            rr.raise_for_status()
            return rr.content, ""
        except Exception as e:
            return b"", type(e).__name__

    # ---- Tin THOẠI → chữ (Whisper qua Groq) → chạy như câu người dùng gõ tay ----
    async def _nghe_tin_thoai(self, client, media, caption):
        """Trả chuỗi đưa vào lượt chat. `stt_fn` do main.py cấp: async (bytes, tên) -> dict.

        Chưa cấu hình `stt_fn`, chưa đấu key, nghe hỏng: mọi ngả đều trả một dòng DẶN Javis
        nói gì, không phải câu nói sẵn - kênh nào cũng đi qua engine nên giọng còn hợp ngữ
        cảnh (chủ hay khách). Im lặng nuốt tin thoại là ngả duy nhất không được phép.
        """
        if not self.stt_fn:
            return stt.loi_thanh_dong("thieu_key")
        fsize = media.get("file_size") or 0
        if fsize and fsize > MAX_DOWNLOAD_MB * 1024 * 1024:
            return stt.loi_thanh_dong("qua_lon", f"({fsize // (1024 * 1024)}MB, "
                                                 f"trần tải về của Telegram bot là {MAX_DOWNLOAD_MB}MB)")
        ten = media.get("file_name") or f"voice_{int(time.time())}.ogg"
        data, loi = await self._tai_ve_ram(client, media.get("file_id"))
        if loi:
            return stt.loi_thanh_dong("loi", "không tải được tin thoại về (" + loi + ")")
        try:
            kq = await self.stt_fn(data, ten)
        except Exception as e:
            kq = {"ok": False, "noi_voi_javis": stt.loi_thanh_dong("loi", f"{type(e).__name__}: {e}")}
        if not (kq or {}).get("ok"):
            return (kq or {}).get("noi_voi_javis") or stt.loi_thanh_dong("loi")
        # Caption là LỆNH thì để `_caption_command_text` đưa nó lên đầu (khối này đi nguyên
        # vẹn xuống dưới); ghép ở đây nữa là lệnh xuất hiện hai lần trong cùng một lượt.
        khoi = stt.khoi_thoai(kq.get("text"), "Telegram")
        return khoi + ("\n" + caption if caption and not caption.startswith("/") else "")

    # ---- User gửi file/ảnh lên bot → tải về, trả dòng mô tả (đường dẫn) cho engine ----
    async def _ingest_attachment(self, client, msg):
        doc = msg.get("document")
        photos = msg.get("photo") or []
        thoai = msg.get("voice") or msg.get("audio")
        media_khac = msg.get("video") or msg.get("video_note")
        caption = (msg.get("caption") or "").strip()

        def _with_cap(s):
            return s + ("\n" + caption if caption else "")

        if thoai:
            # Tin thoại có đường đi RIÊNG: nghe thành chữ rồi chạy như một câu hỏi, chứ không
            # tải về đĩa rồi báo "đã tải về path" như file thường - người ta ghi âm để RA LỆNH,
            # không phải để gửi Javis một file .ogg.
            return await self._nghe_tin_thoai(client, thoai, caption)
        if doc:
            kind = "file"
            file_id = doc.get("file_id")
            name = doc.get("file_name") or f"file_{msg.get('message_id')}"
            fsize = doc.get("file_size") or 0
        elif photos:
            big = photos[-1]   # Telegram xếp size tăng dần → phần tử cuối nét nhất
            kind = "ảnh"
            file_id = big.get("file_id")
            name = f"photo_{msg.get('message_id')}.jpg"
            fsize = big.get("file_size") or 0
        elif media_khac:
            return await self._ingest_video(client, msg, media_khac, _with_cap)
        elif msg.get("animation") or msg.get("location") or msg.get("venue") or msg.get("contact") or msg.get("poll") or msg.get("sticker"):
            return self._describe_special_message(msg) or other_text(msg)
        else:
            return other_text(msg)

        if fsize and fsize > MAX_DOWNLOAD_MB * 1024 * 1024:
            return _with_cap(f"[Người dùng gửi {kind} '{name}' ({fsize // (1024 * 1024)}MB) nhưng "
                             f"Telegram bot chỉ cho tải file dưới {MAX_DOWNLOAD_MB}MB - không tải về được. "
                             "Hãy báo user và gợi ý cách gửi khác.]")
        try:
            kw = {"timeout": SEND_TIMEOUT_S} if isinstance(client, _ASYNC_CLIENT_CLS) else {}
            r = await client.get(self._url("getFile"), params={"file_id": file_id}, **kw)
            fp = ((r.json() or {}).get("result") or {}).get("file_path")
            if not fp:
                return _with_cap(f"[Người dùng gửi {kind} '{name}' nhưng không lấy được từ Telegram.]")
            rr = await client.get(f"https://api.telegram.org/file/bot{self.token}/{fp}",
                                  timeout=httpx.Timeout(180.0))
            rr.raise_for_status()
            # download_dir nhận chat_id → file rơi vào inbox của ĐÚNG brain phiên người gửi
            chat = str((msg.get("chat") or {}).get("id", ""))
            ddir = self.download_dir(chat) if callable(self.download_dir) else self.download_dir
            d = Path(ddir) if ddir else Path("telegram-inbox")
            d.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip() or "file"
            dest = d / safe
            i = 1
            while dest.exists():
                dest = d / f"{Path(safe).stem}_{i}{Path(safe).suffix}"
                i += 1
            dest.write_bytes(rr.content)
            return _with_cap(f"[Người dùng gửi {kind} qua Telegram, gateway đã tải về: {dest}]")
        except Exception as e:
            return _with_cap(f"[Người dùng gửi {kind} qua Telegram nhưng tải về lỗi: {type(e).__name__}]")

    def _record_receipt(self, msg):
        """Note when a message reached the bot, for the [tg timing] line of its turn."""
        mid = msg.get("message_id")
        if mid is None:
            return
        d = self.__dict__.setdefault("_luc_nhan", {})
        if len(d) > 200:
            d.clear()
        d[mid] = (msg.get("date"), time.time(), time.monotonic())

    async def _dispatch(self, client, chat, text, meta=None):
        if not text.startswith("/") or self.giau_trang_thai:
            return await super()._dispatch(client, chat, text, meta)
        started = time.monotonic()
        try:
            return await super()._dispatch(client, chat, text, meta)
        finally:
            # Direct commands already bypass the AI. Include response transport here.
            import telegram_control
            received = self.__dict__.get("_luc_nhan", {}).pop((meta or {}).get("message_id"), None)
            telegram_control.timing(chat, "command", total_ms=(time.monotonic() - started) * 1000,
                                    queue_ms=max(0, (started - received[2]) * 1000) if received else None,
                                    delivery_ms=max(0, (received[1] - received[0]) * 1000) if received and received[0] else None)

    async def _ingest_video(self, client, msg, media, _with_cap):
        """A video or round video note (2026-11-20). Saved in the download folder and handed to the runtime as
        `msg["_video_path"]` (read by `_build_meta`), which watches it like a Zalo or Messenger video. The owner's
        chat keeps the usual download line; a customer bot gets no server path in its text."""
        fsize = media.get("file_size") or 0
        if fsize and fsize > MAX_DOWNLOAD_MB * 1024 * 1024:
            return _with_cap(f"[Người dùng gửi video ({fsize // (1024 * 1024)}MB) nhưng Telegram bot chỉ cho tải file "
                             f"dưới {MAX_DOWNLOAD_MB}MB, Javis không xem được. Hãy nhờ người dùng gửi đoạn ngắn hơn hoặc "
                             "tả lại bằng chữ.]")
        data, loi = await self._tai_ve_ram(client, media.get("file_id"))
        if loi:
            return _with_cap(f"[Người dùng gửi video qua Telegram nhưng tải về lỗi: {loi}]")
        chat = str((msg.get("chat") or {}).get("id", ""))
        ddir = self.download_dir(chat) if callable(self.download_dir) else self.download_dir
        d = Path(ddir) if ddir else Path("telegram-inbox")
        d.mkdir(parents=True, exist_ok=True)
        dest = d / f"video_{msg.get('message_id')}_{int(time.time())}.mp4"
        await asyncio.to_thread(dest.write_bytes, data)     # up to 20MB: off the event loop
        msg["_video_path"] = str(dest)
        if self.giau_trang_thai:
            return _with_cap("[Người dùng gửi một video qua Telegram]")
        return _with_cap(f"[Người dùng gửi video qua Telegram, gateway đã tải về: {dest}]")

    async def _handle_turn(self, client, chat, text, meta=None):
        # Owner, 12/11/2026: "slow" can be Telegram delivering late, the turn waiting in line, the engine, or the
        # reply going out. One stderr line per turn splits the wait into those parts.
        self._ensure_v2_state()
        received = self.__dict__.get("_luc_nhan", {}).pop((meta or {}).get("message_id"), None)
        if meta is None:
            meta = {}   # G0: the engine writes its timing note (engine/model/effort) into this dict
        mid = meta.get("message_id") if isinstance(meta, dict) else None
        if mid is not None:
            self._running_mid[chat] = mid
        sent_ok = False
        do = {"t0": time.monotonic()}
        thread = meta.get("thread_id") if isinstance(meta, dict) else None
        quote = mid if (mid is not None and str(meta.get("chat_type") or "") in ("group", "supergroup")) else None
        files = []
        # Chờ dài mà đầu kia im hẳn thì người ta tưởng hỏng. Hai cách nói điều đó:
        #   - bot của CHỦ: một tin trạng thái gửi IM LẶNG, cập nhật theo tiến trình (đang gọi
        #     công cụ / nhận data / soạn trả lời), xong thì Ở LẠI thành một dòng vết gọn;
        #   - chế độ NGƯỜI THẬT: không tin nào cả, chỉ giữ chấm "đang nhập…" của Telegram.
        #
        # Trước 0.26.4 tin trạng thái bị XOÁ rồi mới gửi câu trả lời. Hai chỗ sai: người dùng
        # thấy một tin nhấp nháy rồi biến mất (đọc như lỗi, và ai đang đọc dở thì mất chữ), và
        # mỗi lượt nổ hai thông báo mà cái đầu chỉ nói "đang xử lý". Nay không xoá gì nữa.
        # Telegram KHÔNG có bề mặt nào hiện chữ tuỳ ý ngoài tin nhắn (`sendChatAction` chỉ nhận
        # một bộ hành động cố định, không nhận chữ), nên "hiện trạng thái mà không gửi tin" là
        # bất khả; thứ sửa được là đừng để tin nào biến mất và đừng nổ thông báo thừa.
        # 12/11/2026: these Telegram calls no longer sit on the critical path. The engine starts at once; the typing
        # dot and the status message go out beside it, each capped at 5 s so one stuck call blocks nothing.
        giu = None
        # The owner turned the tool trail off (issue #1893): the status message would end as that trail, so it is not
        # sent at all; the "typing…" dots carry the wait, as in human mode.
        quiet_status = self.giau_trang_thai or not trace_wanted()
        status_task = None
        react_task = None
        _delay = 0.0 if self.giau_trang_thai else self._status_delay_s()
        _status_sending = [False]
        _turn_done = [False]
        _in_mid = meta.get("message_id") if isinstance(meta, dict) else None
        if not self.giau_trang_thai and _in_mid and self._reaction_enabled():
            react_task = asyncio.create_task(self._react(client, chat, _in_mid, "👀"))
        if quiet_status:
            giu = asyncio.create_task(self._giu_typing(client, chat, thread))
        else:
            async def _open_status():
                await self._typing(client, chat, thread)
                if _delay > 0:
                    rem = _delay
                    while rem > 0 and not _turn_done[0]:
                        step = min(rem, TYPING_MOI_GIAY)
                        await asyncio.sleep(step)
                        rem -= step
                        if rem > 0 and not _turn_done[0]:
                            await self._typing(client, chat, thread)
                    if _turn_done[0]:
                        return None
                _status_sending[0] = True
                mid_s = await asyncio.wait_for(
                    self._send_status(client, chat, "🤔 Javis đang xử lý…", thread, quote), timeout=5)
                do["status_sent"] = time.monotonic()
                return mid_s
            status_task = asyncio.create_task(_open_status())

        def _mid_immediate():
            """The status message id if it is already out, else None (that progress edit is skipped)."""
            if status_task is not None and status_task.done() and not status_task.cancelled() \
                    and status_task.exception() is None:
                return status_task.result()
            return None

        async def _await_mid():
            """The status message id if status send started (never waits after a fast turn finishes)."""
            if status_task is None:
                return None
            if _delay > 0 and not _status_sending[0]:
                if not status_task.done():
                    status_task.cancel()
                return None
            try:
                return await asyncio.wait_for(asyncio.shield(status_task), timeout=5)
            except Exception:  # noqa: BLE001 - a lost status message must not break the reply
                return None

        _last = [0.0]
        _has_stop_btn = [False]
        _stop_kb = {"inline_keyboard": [[{"text": localefmt.chu("⏹ Dừng", "⏹ Stop"), "callback_data": STOP_CB}]]}
        _clear_kb = {"inline_keyboard": []}
        t0 = time.monotonic()
        do["engine0"] = t0
        tools = []          # tên công cụ đã gọi trong lượt, giữ thứ tự, không trùng
        tool_durations = {} # tool_name -> cumulative elapsed ms (B4)
        active_tool = [None, 0.0]

        def _close_active_tool(now_mono):
            if active_tool[0]:
                elapsed_ms = max(0, int((now_mono - active_tool[1]) * 1000))
                tool_durations[active_tool[0]] = tool_durations.get(active_tool[0], 0) + elapsed_ms
                active_tool[0] = None

        async def progress(txt):
            now = time.monotonic()
            do.setdefault("first", now)
            if quiet_status:
                return              # đã có chấm "đang nhập…" chạy đều, không cần tin nào
            # Gom tên công cụ TRƯỚC cửa throttle. Throttle sinh ra để đỡ spam Telegram, không
            # phải để quên bớt việc đã làm: gom sau cửa thì mấy tool chạy nhanh (2 tool trong
            # cùng một giây) rụng khỏi dòng vết, và dòng vết là thứ nằm lại vĩnh viễn.
            ten = ten_tool(txt)
            if ten:
                _close_active_tool(now)
                active_tool[0], active_tool[1] = ten, now
                if ten not in tools:
                    tools.append(ten)
            elif str(txt or "").startswith(("✓", "✍")):
                _close_active_tool(now)
            if now - _last[0] < 2.5:      # throttle ~2.5s → không spam / dính rate-limit Telegram
                return
            mid_now = _mid_immediate()
            if not mid_now:
                await asyncio.sleep(0)
                mid_now = _mid_immediate()
            if not mid_now:
                return              # status message not out yet: skip this edit, the next one lands
            _last[0] = now
            await self._typing(client, chat, thread)
            raw_txt = str(txt or "")
            _has_stop_btn[0] = True
            if raw_txt.startswith("✍") and not ten:
                # Nháp trực tiếp câu trả lời đang stream (throttle 2.5s), cuối lượt thu gọn lại thành dòng vết.
                preview_msg = raw_txt[:380] + ("…" if len(raw_txt) > 380 and not raw_txt.endswith("…") else "")
                await self._edit_status(client, chat, mid_now, preview_msg, reply_markup=_stop_kb)
            else:
                _use_human = (self._resolve_trace_mode() != "all") or (self._status_delay_s() > 0)
                if _use_human:
                    display_name = ten_tool(txt, human=True)
                    _body = f"{display_name}…" if display_name else (raw_txt or "Đang xử lý…")
                else:
                    _body = f"⚙ {ten}…" if ten else (raw_txt or "Đang xử lý…")
                if len(tools) >= 2:
                    _el = max(1, int(now - t0))
                    _step_lbl = localefmt.chu(f"bước {len(tools)} · {_el}s", f"step {len(tools)} · {_el}s")
                    _body = f"{_body} ({_step_lbl})"
                await self._edit_status(client, chat, mid_now, "⏳ " + _body, reply_markup=_stop_kb)

        _turn_failed = False
        try:
            try:
                ingest_fn = (meta or {}).pop("_ingest_fn", None) if isinstance(meta, dict) else None
                if ingest_fn is not None:
                    if isinstance(meta, dict):
                        meta["has_attachments"] = True
                    text = (await ingest_fn()) or ""
                    if not text:
                        await self._edit_status(client, chat, await _await_mid(), "⚠ Không đọc được tệp đính kèm.",
                                                reply_markup=_clear_kb if _has_stop_btn[0] else None)
                        return
                    cmd_fn = getattr(self, "command_fn", None)
                    if text.startswith("/") and cmd_fn:
                        head = text.split(maxsplit=1)
                        cmd = head[0][1:].lower()
                        arg = head[1].strip() if len(head) > 1 else ""
                        res = await cmd_fn(cmd, arg, chat, meta)
                        if res and "reply" in res:
                            await self._edit_status(client, chat, await _await_mid(),
                                                     self._dong_vet(tools, time.monotonic() - t0),
                                                     reply_markup=_clear_kb if _has_stop_btn[0] else None)
                            await self._send(client, chat, res["reply"], res.get("reply_markup"),
                                             important=True, thread_id=thread)
                            sent_ok = True
                            return
                        if res and "ask" in res:
                            text = res["ask"]
                    pw_fn = getattr(self, "prewarm_fn", None)
                    if pw_fn and not text.startswith("/"):
                        try:
                            pw_fn(chat)
                        except Exception:  # noqa: BLE001
                            pass
                do["engine0"] = time.monotonic()
                reply = await self.answer_fn(text, meta, progress)
                do["engine1"] = time.monotonic()
                _close_active_tool(do["engine1"])
                if tool_durations:
                    do["tools_ms"] = sum(tool_durations.values())
                    _slow_name, _slow_ms = max(tool_durations.items(), key=lambda kv: kv[1])
                    do["slow_tool"] = f"{str(_slow_name).replace(' ', '_')}:{_slow_ms}ms"
            except asyncio.CancelledError:
                _turn_done[0] = True
                # /stop: if status bubble was already sent, update it so it doesn't stay stuck on "Đang xử lý".
                _stop_mid = await _await_mid()
                if _stop_mid is not None:
                    await self._edit_status(client, chat, _stop_mid, "⏹ Đã dừng.",
                                            reply_markup=_clear_kb if _has_stop_btn[0] else None)
                return   # /stop sẽ tự báo, không gửi trùng
            except Exception as e:
                _turn_done[0] = True
                _turn_failed = True
                print(f"[telegram lượt hỏng] {type(e).__name__}: {e}", file=sys.stderr)
                # Chế độ người thật: trục trặc kỹ thuật không gửi gì cho khách (chủ repo 15/10/2026).
                # Lỗi đã vào stderr; chủ và người trực được báo ở tầng chatbot_runtime.
                if self.giau_trang_thai:
                    reply = _im_khi_hong()
                elif isinstance(e, (TimeoutError, asyncio.TimeoutError, httpx.TransportError, OSError)):
                    reply = build_human_tg_error(f"{type(e).__name__}: {e}")
                else:
                    reply = f"⚠ Gặp sự cố kỹ thuật ({type(e).__name__}). Bấm Thử lại hoặc gửi lại sau."
            _turn_done[0] = True
            im_lang = False
            reply_markup = None
            if isinstance(reply, dict):
                files = reply.get("files") or []
                reply_markup = reply.get("reply_markup")
                im_lang = bool(reply.get("im_lang"))
                reply = reply.get("text") or ""
            _is_error_reply = _turn_failed or str(reply or "").lstrip().startswith("⚠")
            if not self.giau_trang_thai and not im_lang and _is_error_reply:
                reply = build_human_tg_error(reply)
                if reply_markup is None:
                    reply_markup = _retry_markup(reply)

            _mid_fin = await _await_mid()
            _trace_lvl = self._resolve_trace_mode()
            _elapsed_fin = time.monotonic() - t0
            if _trace_lvl == "off":
                _final_line = localefmt.chu("⚠ Lỗi.", "⚠ Failed.") if _is_error_reply else localefmt.chu("✓ Xong.", "✓ Done.")
            elif _trace_lvl == "tools" and not tools:
                _final_line = localefmt.chu("✓ Đã trả lời.", "✓ Answered.")
            else:
                _final_line = self._dong_vet(tools, _elapsed_fin)

            _chat_type = str((meta or {}).get("chat_type") or "") if isinstance(meta, dict) else ""
            _is_burst = isinstance(meta, dict) and bool(meta.get("_burst"))
            # The owner's status bubble (when sent) already quotes the group question; quote the answer
            # only in human mode, when no status bubble went out (e.g. status_delay_s > 0), or on a burst.
            _reply_mid = (
                int(meta["message_id"])
                if (isinstance(meta, dict) and meta.get("message_id")
                    and ((self.giau_trang_thai or _mid_fin is None)
                         and _chat_type in ("group", "supergroup")
                         or _is_burst))
                else None
            )
            where = {"thread_id": thread} if thread else {}

            async def _vet_timed():
                if _mid_fin is None:
                    return
                await self._edit_status(client, chat, _mid_fin, _final_line,
                                        reply_markup=_clear_kb if _has_stop_btn[0] else None)
                do["edit_end"] = time.monotonic()

            # Human texting: a chatty answer goes out as short bubbles, a lone "❤️" as a reaction.
            _bubbles = [reply]
            _reaction = None
            if not _is_error_reply and not im_lang:
                if human_split_enabled():
                    _bubbles = split_human_bubbles(reply)
                if not files and reply_markup is None and isinstance(meta, dict) and meta.get("message_id"):
                    _reaction = reaction_only_emoji(reply)
            _reacted = bool(_reaction) and await self._react_any(client, chat, meta["message_id"], _reaction)

            async def _reply_timed(txt):
                if len(_bubbles) > 1:
                    fb = await self._send_bubbles(
                        client, chat, _bubbles, reply_markup=reply_markup,
                        reply_to_message_id=_reply_mid, thread_id=thread,
                    )
                else:
                    fb = await self._send(
                        client, chat, txt, reply_markup=reply_markup,
                        important=True, reply_to_message_id=_reply_mid, **where,
                    )
                do["reply_end"] = time.monotonic()
                do["fmt_fallback"] = bool(fb)

            if im_lang and not str(reply or "").strip() and not files:
                await _vet_timed()
                return
            if self._has_continue_btn(reply_markup):
                self._continue_meta[chat] = {
                    k: v for k, v in meta.items() if k not in ("_ingest_fn", "_timing", "message_id")
                }
            # B1: for quick no-tool plain answers under 10s, edit the status message in-place
            # instead of emitting two round trips (edit trace + sendMessage). Error replies
            # keep a separate audible sendMessage so technical errors are never silent.
            _edit_cfg = getattr(self, "edit_in_place", None)
            _edit_on = self._edit_in_place_enabled() if _edit_cfg is None else bool(_edit_cfg)
            _can_edit_in_place = (
                not self.giau_trang_thai
                and _edit_on
                and not _reacted
                and len(_bubbles) == 1
                and not _is_error_reply
                and not tools
                and not files
                and reply_markup is None
                and _reply_mid is None
                and not quote
                and _elapsed_fin < 10.0
                and isinstance(_mid_fin, int)
                and 0 < len(str(reply or "").strip()) <= 3500
            )
            _in_place_ok = False
            if _can_edit_in_place:
                _in_place_ok, _in_place_fb = await self._edit_reply_in_place(
                    client, chat, _mid_fin, reply, clear_markup=_has_stop_btn[0]
                )
                if _in_place_ok:
                    _fin_t = time.monotonic()
                    do["edit_end"] = _fin_t
                    do["reply_end"] = _fin_t
                    do["fmt_fallback"] = bool(_in_place_fb)
            if _reacted:
                await _vet_timed()
                do["reply_end"] = time.monotonic()
            elif not _in_place_ok:
                if str(reply or "").strip() or not files:
                    await asyncio.gather(_reply_timed(reply), _vet_timed())
                else:
                    await _vet_timed()
            sent_ok = True
            # Gửi file SAU câu trả lời để thứ tự đọc tự nhiên (text trước, đính kèm sau)
            for f in files:
                fpath, fcap = (f.get("path"), f.get("caption", "")) if isinstance(f, dict) else (f, "")
                ok, err = await self.send_file(fpath, fcap, chat=chat, **where)
                if not ok:
                    print(f"[telegram gửi file] {fpath}: {err}", file=sys.stderr)
                    if not self.giau_trang_thai:
                        await self._send(client, chat,
                                         f"⚠ Không gửi được file {Path(str(fpath)).name}: {err}", **where)
            if (
                not self.giau_trang_thai
                and self._voice_reply_enabled()
                and isinstance(meta, dict)
                and meta.get("is_voice")
                and self.tts_fn
                and not _is_error_reply
                and not im_lang
                and not _reacted
                and 0 < len(str(reply or "").strip()) < 600
            ):
                try:
                    audio = await self.tts_fn(str(reply))
                    if audio:
                        await self.send_voice(client, chat, audio, reply_to_message_id=_reply_mid, **where)
                except Exception as e:
                    print(f"[telegram voice reply] {type(e).__name__}", file=sys.stderr)
            do["sent"] = time.monotonic()
        finally:
            if mid is not None and self._running_mid.get(chat) == mid:
                self._running_mid.pop(chat, None)
            if sent_ok and mid is not None:
                ans_q = self._answered.setdefault(chat, collections.deque(maxlen=200))
                if mid not in ans_q:
                    ans_q.append(mid)
            if react_task is not None and not react_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(react_task), timeout=0.05)
                except Exception:
                    react_task.cancel()
            if giu:
                giu.cancel()
            if status_task is not None and not status_task.done():
                status_task.cancel()
            self._print_timing(chat, received, do, tools, meta)

    @staticmethod
    def _has_continue_btn(rm):
        if not isinstance(rm, dict):
            return False
        for row in rm.get("inline_keyboard") or ():
            for btn in row or ():
                if isinstance(btn, dict) and btn.get("callback_data") == CONTINUE_CB:
                    return True
        return False

    def _print_timing(self, chat, received, do, tools, meta=None):
        """Print the [tg timing] line. Missing parts show as '-' (cancelled turn, failed engine)."""
        def ms(a, b):
            return str(int((do[b] - do[a]) * 1000)) if a in do and b in do else "-"
        try:
            if not self.giau_trang_thai:
                import telegram_control
                metrics = {}
                for name, start, end in (("queue_ms", "received", "t0"), ("before_engine_ms", "t0", "engine0"),
                                         ("first_event_ms", "engine0", "first"), ("engine_ms", "engine0", "engine1"),
                                         ("send_ms", "engine1", "sent"), ("total_ms", "t0", "sent")):
                    start_time = received[2] if start == "received" and received else do.get(start)
                    if start_time is not None and end in do:
                        metrics[name] = max(0, (do[end] - start_time) * 1000)
                if received and received[0]:
                    metrics["delivery_ms"] = max(0, (received[1] - received[0]) * 1000)
                metrics["tools_ms"] = do.get("tools_ms")
                kind = "transfer" if ((meta or {}).get("_timing") or {}).get("engine") == "transfer" else "turn"
                telegram_control.timing(chat, kind, **metrics)
            delay = queue_wait = "-"
            if received:
                date, wall, mono = received
                if date:
                    delay = str(max(0, int(wall - date)))
                queue_wait = str(int((do["t0"] - mono) * 1000))
            print(f"[tg timing] chat={chat} tg_delivery_s={delay} queue_ms={queue_wait} before_engine_ms={ms('t0', 'engine0')} "
                  f"first_event_ms={ms('engine0', 'first')} engine_ms={ms('engine0', 'engine1')} "
                  f"send_ms={ms('engine1', 'sent')} total_ms={ms('t0', 'sent')} tools={len(tools)} "
                  f"{self._timing_fields(do, meta, ms)}",
                  file=sys.stderr)
        except Exception:  # noqa: BLE001 - a timing note must never break a turn
            pass

    @staticmethod
    def _timing_fields(do, meta, ms):
        """G0 (telegram-v2): engine/model/warm/fast_path/effort from the engine's note in meta["_timing"], plus
        fmt_fallback and the split of send_ms into edit_ms (trace edit) and reply_ms (answer). '-' = unknown."""
        t = (meta or {}).get("_timing") if isinstance(meta, dict) else None
        t = t if isinstance(t, dict) else {}

        def f(k):
            v = t.get(k)
            return "-" if v is None or v == "" else str(v).replace(" ", "_")
        fb = do.get("fmt_fallback")
        tools_ms = t.get("tools_ms") if t.get("tools_ms") is not None else do.get("tools_ms")
        slow_tool = t.get("slow_tool") or do.get("slow_tool")
        return (f"engine={f('engine')} model={f('model')} warm={f('warm')} fast_path={f('fast_path')} "
                f"effort={f('effort')} fmt_fallback={'-' if fb is None else fb} "
                f"edit_ms={ms('engine1', 'edit_end')} reply_ms={ms('engine1', 'reply_end')} "
                f"tools_ms={'-' if tools_ms is None else tools_ms} slow_tool={slow_tool or '-'}")

    # ---- A2 durable offset + catchup, A1 lanes, A6 poll health & supervision ----
    def _offset_path(self):
        sd = getattr(self, "state_dir", None)
        if not sd or not getattr(self, "token", None):
            return None
        digest = hashlib.sha256(str(self.token).encode("utf-8")).hexdigest()[:16]
        return Path(sd) / f"tg_offset_{digest}.json"

    def _load_offset(self):
        p = self._offset_path()
        if not p or not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            off = int(data.get("offset") or 0)
            return off if off > 0 else None
        except Exception:  # noqa: BLE001
            return None

    def _save_offset(self, offset=None):
        val = self.offset if offset is None else offset
        p = self._offset_path()
        if not p or not val or int(val) <= 0:
            return
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"offset": int(val)}), encoding="utf-8")
            os.replace(tmp, p)
        except Exception as e:  # noqa: BLE001
            print(f"[telegram offset] {type(e).__name__}", file=sys.stderr)

    def errors_last_hour(self):
        self._ensure_v2_state()
        cutoff = time.time() - 3600
        while self._poll_errors and self._poll_errors[0] < cutoff:
            self._poll_errors.popleft()
        return len(self._poll_errors)

    def _note_poll_error(self, *, rebuild_eligible=True):
        self._ensure_v2_state()
        now = time.time()
        self._poll_errors.append(now)
        if rebuild_eligible and not self._error_since:
            self._error_since = now

    def _enqueue_lane(self, chat, coro_fn):
        """Run one coroutine factory in order per chat without blocking other chats or the poll loop."""
        self._ensure_v2_state()
        prev = self._lanes.get(chat)

        async def _runner():
            if prev is not None and not prev.done():
                try:
                    await prev
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    pass
            return await coro_fn()

        task = asyncio.create_task(_runner())
        self._lanes[chat] = task
        self._lane_tasks.add(task)

        def _done(t):
            self._lane_tasks.discard(t)
            if self._lanes.get(chat) is t:
                self._lanes.pop(chat, None)
            if not t.cancelled():
                exc = t.exception()
                if exc is not None:
                    print(f"[telegram lane] chat={chat} {type(exc).__name__}", file=sys.stderr)

        task.add_done_callback(_done)
        return task

    async def _startup_catchup(self, client):
        """Drain backlog queued while Javis was offline using durable offset + JAVIS_TG_CATCHUP_MIN (A2)."""
        self._ensure_v2_state()
        win_min = catchup_minutes()
        sd = getattr(self, "state_dir", None)
        au = json.dumps(ALLOWED_UPDATES)
        if not sd or win_min <= 0:
            try:
                r = await client.get(self._url("getUpdates"),
                                     params={"offset": -1, "timeout": 0, "allowed_updates": au})
                res = (r.json() or {}).get("result", [])
                if res:
                    self.offset = res[-1]["update_id"] + 1
                    self._save_offset()
            except Exception:
                pass
            return

        saved = self._load_offset()
        cur = saved if saved is not None else 0
        backlog = []
        for _ in range(20):
            try:
                r = await client.get(
                    self._url("getUpdates"),
                    params={"offset": cur, "timeout": 0, "limit": 100, "allowed_updates": au},
                )
                d = r.json() or {}
            except Exception as e:  # noqa: BLE001
                print(f"[telegram catchup] {type(e).__name__}", file=sys.stderr)
                break
            if not d.get("ok"):
                break
            batch = d.get("result") or []
            if not batch:
                break
            backlog.extend(batch)
            cur = batch[-1]["update_id"] + 1
            if len(batch) < 100:
                break

        if cur > self.offset:
            self.offset = cur
            self._save_offset(cur)
        elif saved is not None and not self.offset:
            self.offset = saved

        if not backlog:
            return
        self.last_update_at = time.time()
        cutoff = time.time() - win_min * 60
        stale_by_chat = {}
        for upd in backlog:
            if self._stop:
                break
            cq = upd.get("callback_query")
            if cq:
                msg = cq.get("message") or {}
                ts = float(msg.get("date") or 0)
                if ts == 0 or ts >= cutoff:
                    await self._handle_update(client, upd, save_offset=False)
                continue
            msg = upd.get("message") or upd.get("edited_message") or {}
            if not msg:
                continue
            ts = float(msg.get("edit_date") or msg.get("date") or 0)
            if ts == 0 or ts >= cutoff:
                await self._handle_update(client, upd, save_offset=False)
                continue
            await self._bao_su_kien(msg)
            chat = str((msg.get("chat") or {}).get("id", ""))
            if not chat or self.giau_trang_thai or (self.chat_ids and chat not in self.chat_ids):
                continue
            snippet = (msg.get("text") or msg.get("caption") or "").strip()
            if not snippet and any(msg.get(k) for k in ("document", "photo", "voice", "audio", "video", "video_note")):
                snippet = localefmt.chu("[Đính kèm]", "[Attachment]")
            if snippet:
                stale_by_chat.setdefault(chat, []).append(snippet[:120].replace("\n", " "))

        for chat, items in stale_by_chat.items():
            shown = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(items[:5]))
            extra = (localefmt.chu(f"\n(+{len(items) - 5} tin cũ hơn)", f"\n(+{len(items) - 5} older)")
                     if len(items) > 5 else "")
            note = localefmt.chu(
                f"Lúc mình offline bạn có gửi {len(items)} tin, cần mình làm tin nào?\n{shown}{extra}",
                f"While I was offline you sent {len(items)} messages, which one should I handle?\n{shown}{extra}")
            await self._send(client, chat, note, important=True)

    async def _loop(self):
        self._ensure_v2_state()
        client = _poll_client()
        try:
            await self._startup_catchup(client)
            # Webhook bật thì getUpdates trả 409 -> xoá webhook trước khi long-poll (no-op nếu không có).
            await self._tg_call(client, "deleteWebhook")
            await self._hoi_danh_tinh(client)
            await self._day_menu_lenh(client)
            print(f"[telegram] bot started (chat_id={','.join(self.chat_ids) or 'mọi người'})", file=sys.stderr)
            self.status = "polling"
            connect_fails = 0
            while not self._stop:
                try:
                    if self._error_since and time.time() - self._error_since >= ERROR_REBUILD_S:
                        try:
                            await client.aclose()
                        except Exception:
                            pass
                        client = _poll_client()
                        self._error_since = time.time()
                        print("[telegram] rebuilding HTTP client after sustained polling errors", file=sys.stderr)
                    r = await client.get(
                        self._url("getUpdates"),
                        params={"offset": self.offset, "timeout": 25,
                                "allowed_updates": json.dumps(ALLOWED_UPDATES)},
                    )
                    data = r.json()
                    if not data.get("ok"):
                        if data.get("error_code") == 409:
                            self.status = "conflict"
                            self.last_error = data.get("description") or localefmt.chu(
                                "409 - token bị poll nơi khác hoặc còn webhook.",
                                "409 - the token is being polled elsewhere or a webhook is still set.")
                            self._note_poll_error(rebuild_eligible=False)
                            print("[telegram] 409 CONFLICT - cùng token đang poll ở nơi khác. Chỉ chạy 1 nơi.",
                                  file=sys.stderr)
                            await asyncio.sleep(20)
                        else:
                            self.status = "error"
                            self.last_error = data.get("description") or localefmt.chu("getUpdates lỗi",
                                                                                      "getUpdates failed")
                            self._note_poll_error(rebuild_eligible=True)
                            print(f"[telegram] getUpdates lỗi: {data.get('description')}", file=sys.stderr)
                            await asyncio.sleep(10)
                        continue
                    self.status = "polling"; self.last_error = ""
                    self._error_since = 0.0
                    connect_fails = 0
                    results = data.get("result") or []
                    if results:
                        self.last_update_at = time.time()
                    await self._flush_outbox(client)
                    # Danh tính hỏng lúc khởi động thì hỏi lại mỗi phút. Mạng rớt đúng giây
                    # khởi động là chuyện thường, và không có nhánh này thì bot điếc trong nhóm
                    # cho tới khi có người nghĩ ra việc tắt bật lại nó.
                    if not self.bot_id and time.monotonic() - self._lan_hoi_danh_tinh > 60:
                        await self._hoi_danh_tinh(client, lan=1)
                    for upd in results:
                        await self._handle_update(client, upd)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    # A live polling task is not proof of a healthy connection.
                    # Exception URLs may contain the bot token; log only the type.
                    self.status = "error"
                    self.last_error = localefmt.chu(
                        "Vòng nhận tin Telegram gặp lỗi: ",
                        "Telegram polling failed: ") + type(e).__name__
                    self._note_poll_error(rebuild_eligible=True)
                    timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    print(f"[telegram loop] {timestamp} {type(e).__name__}", file=sys.stderr)
                    # A dropped long-poll read is routine: retry at once instead of leaving the owner's next
                    # message waiting 5 s; other failures keep the longer back-off.
                    # A refused/reset connect fails instantly: back off 1, 2, 4... up to 10 s so a long ISP outage
                    # does not write a log line every second, and reset on the first good poll.
                    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                        connect_fails += 1
                        await asyncio.sleep(min(10, 2 ** (connect_fails - 1)))
                    else:
                        await asyncio.sleep(1 if isinstance(e, (httpx.ReadTimeout, httpx.ReadError,
                                                                httpx.ConnectTimeout)) else 5)
            print("[telegram] bot stopped", file=sys.stderr)
        finally:
            try:
                await client.aclose()
            except Exception:
                pass

    def _album_window_s(self) -> float:
        self._ensure_v2_state()
        if self.album_wait_s is not None:
            try:
                return max(0.0, float(self.album_wait_s))
            except (TypeError, ValueError):
                pass
        try:
            return max(0.0, float(os.getenv("JAVIS_TG_ALBUM_WAIT_S", "1.3")))
        except ValueError:
            return 1.3

    def _enqueue_album_msg(self, client, chat: str, msg: dict, meta: dict) -> None:
        """Batch rapid Telegram media_group_id items into a single non-blocking turn (Stage F2)."""
        self._ensure_v2_state()
        mgid = str(msg.get("media_group_id") or "").strip()
        key = (chat, mgid)
        bucket = self._albums.get(key)
        if bucket is None:
            bucket = {"msgs": [], "meta": dict(meta), "task": None}
            self._albums[key] = bucket
        bucket["msgs"].append(msg)
        if not bucket["meta"].get("reply_to_text") and meta.get("reply_to_text"):
            bucket["meta"]["reply_to_text"] = meta["reply_to_text"]
        if not bucket["meta"].get("forwarded_from") and meta.get("forwarded_from"):
            bucket["meta"]["forwarded_from"] = meta["forwarded_from"]
        if bucket["task"] is not None:
            return

        async def _flush_album():
            try:
                await asyncio.sleep(self._album_window_s())
                b = self._albums.pop(key, None)
                if not b or self._stop:
                    return
                msgs = b["msgs"]
                b_meta = dict(b["meta"])
                b_meta["has_attachments"] = True
                b_meta["media_group_count"] = len(msgs)
                captions = []
                for m_item in msgs:
                    c = str(m_item.get("caption") or "").strip()
                    if c and c not in captions:
                        captions.append(c)
                cap_joined = "\n".join(captions)
                fwd = str(b_meta.get("forwarded_from") or "").strip()

                async def _nap_album(_msgs=msgs, _cap=cap_joined, _fwd=fwd):
                    parts = []
                    seen_lines = set()
                    for m_item in _msgs:
                        m_copy = dict(m_item)
                        m_copy["caption"] = ""
                        ing = await self._ingest_attachment(client, m_copy) or ""
                        if m_copy.get("_video_path") and not b_meta.get("video_path"):
                            b_meta["video_path"] = m_copy["_video_path"]
                        for ln in ing.splitlines():
                            s = ln.strip()
                            if s and s not in seen_lines:
                                seen_lines.add(s)
                                parts.append(s)
                    if parts:
                        markers = "\n".join(parts)
                        cap_clean = str(_cap or "").strip()
                        if cap_clean.startswith("/"):
                            body = f"{cap_clean}\n{markers}"
                        elif cap_clean:
                            body = f"{markers}\n{cap_clean}"
                        else:
                            body = markers
                    else:
                        body = _cap
                    if len(_msgs) > 1 and body and not body.startswith("/"):
                        body = f"[Album {len(_msgs)} tệp qua Telegram]\n{body}"
                    if _fwd and body and not body.startswith("/"):
                        body = f"[Chuyển tiếp từ {_fwd}]\n{body}"
                    return body

                b_meta["_ingest_fn"] = _nap_album
                preview_txt = cap_joined or f"[Album {len(msgs)} tệp Telegram]"
                await self._dispatch(client, chat, preview_txt, b_meta)
            except asyncio.CancelledError:
                self._albums.pop(key, None)
            except Exception as e:
                self._albums.pop(key, None)
                print(f"[telegram album] {type(e).__name__}", file=sys.stderr)

        bucket["task"] = asyncio.create_task(_flush_album())

    async def _handle_update(self, client, upd, *, save_offset=True):
        """Route one Telegram update (message, edited_message, callback_query) without blocking polling."""
        self._ensure_v2_state()
        if save_offset and "update_id" in upd:
            self.offset = upd["update_id"] + 1
            self._save_offset(self.offset)
        cq = upd.get("callback_query")
        if cq:
            cb_chat = str(((cq.get("message") or {}).get("chat") or {}).get("id", "")) or "__cb__"
            self._enqueue_lane(cb_chat, lambda _c=cq: self._handle_callback(client, _c))
            return
        if "message_reaction" in upd and "message" not in upd:
            self.last_update_at = time.time()
            return
        is_edit = "edited_message" in upd and "message" not in upd
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        if not chat:
            return
        if is_edit and msg.get("location"):
            return    # a live location moving: dozens of edits, none of them a new question
        # Tin dịch vụ đi TRƯỚC whitelist: "bot vừa bị thả vào nhóm nào" là
        # chuyện phải biết kể cả (nhất là) khi nhóm đó chưa được cho phép.
        await self._bao_su_kien(msg)
        if self.chat_ids and chat not in self.chat_ids:
            if not is_edit:
                await self._send(client, chat, "Bạn không có quyền dùng bot Javis này.")
            return
        if msg.get("is_topic_message") and msg.get("message_thread_id"):
            self._topic[chat] = msg["message_thread_id"]
        else:
            self._topic.pop(chat, None)
        mid = msg.get("message_id")
        if is_edit:
            edit_txt = (msg.get("text") or msg.get("caption") or "").strip()
            if self._busy(chat) and mid is not None and self._running_mid.get(chat) == mid:
                if not self.giau_trang_thai and edit_txt:
                    meta = self._build_meta(msg)
                    await self._steer(client, chat, f"[Người dùng sửa lại câu hỏi]: {edit_txt}", meta)
                return
            if mid is not None and mid in self._answered.get(chat, ()):
                return
            edit_date = msg.get("edit_date") or 0
            orig_date = msg.get("date") or 0
            try:
                within = bool(edit_date and orig_date and (float(edit_date) - float(orig_date)) < EDIT_ACCEPT_S)
            except (TypeError, ValueError):
                within = False
            if not within:
                return

        text = (msg.get("text") or "").strip()
        meta = self._build_meta(msg)
        mgid = str(msg.get("media_group_id") or "").strip()
        cap_raw = (msg.get("caption") or "").strip()
        if mgid and not is_edit and not (cap_raw.startswith("/") and cap_raw.split(maxsplit=1)[0][1:].lower() == "stop"):
            self._record_receipt(msg)
            self._enqueue_album_msg(client, chat, msg, meta)
            return
        if not text:
            # Tin không có chữ → ảnh/file/thoại hoặc vị trí/danh bạ/bình chọn/sticker. Tách việc tải file / STT
            # khỏi vòng _loop (chạy trong task của chat sau khi hiện trạng thái)
            # để getUpdates không bị nghẽn và /stop luôn ăn ngay lập tức.
            co_media = bool(msg.get("document") or msg.get("photo") or msg.get("voice")
                            or msg.get("audio") or msg.get("video") or msg.get("video_note")
                            or msg.get("animation"))
            special_desc = "" if co_media else self._describe_special_message(msg)
            if not co_media and not special_desc:
                return
            if special_desc:
                text = special_desc
            else:
                cap = cap_raw
                if cap.startswith("/") and cap.split(maxsplit=1)[0][1:].lower() == "stop":
                    await self._dispatch(client, chat, "/stop", meta)
                    return

                _fwd = str(meta.get("forwarded_from") or "").strip()

                async def _nap_media(_m=msg, _f=_fwd, _meta=meta):
                    ing = await self._ingest_attachment(client, _m) or ""
                    if _m.get("_video_path") and not _meta.get("video_path"):
                        _meta["video_path"] = _m["_video_path"]
                    out_txt = _caption_command_text(ing, _m.get("caption"))
                    if _f and out_txt and not out_txt.startswith("/"):
                        out_txt = f"[Chuyển tiếp từ {_f}]\n{out_txt}"
                    return out_txt

                meta["_ingest_fn"] = _nap_media
                text = cap or "[Đính kèm Telegram]"
        else:
            # Trả lời vào một ẢNH hoặc TỆP rồi gọi bot ("@bot xem giúp ảnh/file này", 0.81.0):
            # tải đúng tệp được trả lời về trong task của lượt.
            media_rep = self._anh_cua_tin_duoc_tra_loi(msg) or self._file_of_replied_message(msg)
            if media_rep and not (text.startswith("/") and text.split(maxsplit=1)[0][1:].lower() == "stop"):
                _original_text = text
                _fwd = str(meta.get("forwarded_from") or "").strip()

                async def _ingest_reply_media(_ar=media_rep, _tg=_original_text, _f=_fwd, _meta=meta):
                    phu = await self._ingest_attachment(client, _ar) or ""
                    if _ar.get("_video_path") and not _meta.get("video_path"):
                        _meta["video_path"] = _ar["_video_path"]
                    combined = (_tg + "\n" + phu) if phu else _tg
                    if _f and not combined.startswith("/"):
                        combined = f"[Chuyển tiếp từ {_f}]\n{combined}"
                    return combined

                meta["_ingest_fn"] = _ingest_reply_media
        if not text:
            return
        if meta.get("forwarded_from") and not meta.get("_ingest_fn") and not text.startswith("/"):
            text = f"[Chuyển tiếp từ {meta['forwarded_from']}]\n{text}"
        self._record_receipt(msg)
        if text.startswith("/"):
            head = text.split(maxsplit=1)
            cmd = head[0][1:].lower()
            if cmd == "stop":
                await self._dispatch(client, chat, text, meta)
                return
            self._enqueue_lane(chat, lambda _t=text, _m=meta: self._dispatch(client, chat, _t, _m))
            return
        # Start the owner's engine beside the status message and prompt build (never awaited).
        if self.prewarm_fn and not meta.get("_ingest_fn"):
            try:
                self.prewarm_fn(chat)
            except Exception:  # noqa: BLE001 - a warm-up must never cost the message
                pass
        lane = self._lanes.get(chat)
        if lane is not None and not lane.done():
            self._enqueue_lane(chat, lambda _t=text, _m=meta: self._dispatch(client, chat, _t, _m))
        else:
            await self._dispatch(client, chat, text, meta)

    async def _run_supervised(self):
        """Run `_loop` under automatic crash supervision with exponential backoff (A6)."""
        self._ensure_v2_state()
        delay = 2.0
        while not self._stop:
            try:
                await self._loop()
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - unexpected crash outside poll try
                if self._stop:
                    return
                self._ensure_v2_state()
                self.loop_restarts += 1
                self.status = "error"
                self.last_error = type(e).__name__
                print(f"[telegram supervise] restart #{self.loop_restarts}: {type(e).__name__}", file=sys.stderr)
                self._notify(localefmt.chu(
                    f"Vòng polling Telegram tự khởi động lại (lần {self.loop_restarts}, lỗi {type(e).__name__}).",
                    f"Telegram polling restarted automatically (#{self.loop_restarts}, {type(e).__name__})."),
                    dedup=f"tg-supervise:{time.strftime('%Y-%m-%d-%H')}")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)

    # ---- Albums: several photos sent at once arrive as separate messages (2026-11-20) ----
    def _album_add(self, client, chat, msg):
        gid = str(msg.get("media_group_id"))
        entry = self._albums.setdefault(gid, {"msgs": [], "task": None})
        entry["msgs"].append(msg)
        if entry["task"] and not entry["task"].done():
            entry["task"].cancel()
        entry["task"] = asyncio.create_task(self._album_flush(client, chat, gid))

    async def _album_flush(self, client, chat, gid):
        """ALBUM_WAIT seconds after the last part arrived, every part becomes ONE turn: all the download lines, the
        caption once (Telegram puts it on one part), the meta of the part that carries it."""
        try:
            await asyncio.sleep(ALBUM_WAIT)
        except asyncio.CancelledError:
            return
        entry = self._albums.pop(gid, None) or {}
        msgs = entry.get("msgs") or []
        if not msgs or self._stop:
            return
        try:
            cap_msg = next((m for m in msgs if (m.get("caption") or "").strip()), msgs[0])
            cap = (cap_msg.get("caption") or "").strip()
            parts = []
            for m in msgs:
                m_no_cap = {k: v for k, v in m.items() if k != "caption"}
                t = await self._ingest_attachment(client, m_no_cap)
                if t:
                    parts.append(t)
                vp = m_no_cap.get("_video_path") or m.get("_video_path")
                if vp and not cap_msg.get("_video_path"):
                    cap_msg["_video_path"] = vp
            ingested = "\n".join(parts)
            if cap.startswith("/"):
                text = cap + ("\n" + ingested if ingested else "")
            else:
                text = (ingested + ("\n" + cap if cap else "")).strip()
            if text:
                await self._dispatch(client, chat, text, self._build_meta(cap_msg))
        except Exception as e:
            print(f"[telegram album] {type(e).__name__}: {e}", file=sys.stderr)

    async def _handle_callback(self, client, cq):
        """Xử lý bấm nút inline: trả lời callback (tắt spinner) + sửa tin để hiện bước kế."""
        self._ensure_v2_state()
        cq_id = cq.get("id")
        data = cq.get("data") or ""
        msg = cq.get("message") or {}
        chat_obj = msg.get("chat") or {}
        chat = str(chat_obj.get("id", ""))
        chat_type = str(chat_obj.get("type") or "").strip().lower()
        frm_id = str((cq.get("from") or {}).get("id") or "").strip()
        mid = msg.get("message_id")
        if self.chat_ids and chat not in self.chat_ids:
            await self._tg_call(client, "answerCallbackQuery",
                                {"callback_query_id": cq_id, "text": "Không có quyền"}, retry_connect=True)
            return
        if not self.giau_trang_thai:
            is_group = chat.startswith("-") or chat_type in ("group", "supergroup")
            owners = self._owner_user_ids_set()
            if is_group:
                if not frm_id or frm_id not in owners:
                    self._audit_cb_denied(chat, frm_id, data)
                    await self._tg_call(client, "answerCallbackQuery", {
                        "callback_query_id": cq_id,
                        "text": localefmt.chu("Chỉ chủ mới bấm được nút điều khiển.", "Owner only."),
                    }, retry_connect=True)
                    return
            elif frm_id and owners and frm_id not in owners and (self._has_explicit_owners() or frm_id != chat):
                self._audit_cb_denied(chat, frm_id, data)
                await self._tg_call(client, "answerCallbackQuery", {
                    "callback_query_id": cq_id,
                    "text": localefmt.chu("Chỉ chủ mới bấm được nút điều khiển.", "Owner only."),
                }, retry_connect=True)
                return
        if data == STOP_CB:
            await self._tg_call(client, "answerCallbackQuery", {
                "callback_query_id": cq_id,
                "text": localefmt.chu("Đang dừng…", "Stopping…"),
            }, retry_connect=True)
            if mid:
                await self._tg_call(client, "editMessageReplyMarkup", {
                    "chat_id": chat, "message_id": mid,
                    "reply_markup": {"inline_keyboard": []},
                }, retry_connect=True)
            frm = cq.get("from") or {}
            stop_meta = {
                "platform": "telegram",
                "chat_id": chat,
                "chat_type": chat_type or "private",
                "user_id": str(frm.get("id") or ""),
                "bot_username": getattr(self, "bot_username", ""),
            }
            await self._dispatch(client, chat, "/stop", stop_meta)
            return
        if data == CONTINUE_CB:
            await self._tg_call(client, "answerCallbackQuery", {
                "callback_query_id": cq_id,
                "text": localefmt.chu("Đang làm tiếp…", "Continuing…"),
            }, retry_connect=True)
            if mid:
                await self._tg_call(client, "editMessageReplyMarkup", {
                    "chat_id": chat, "message_id": mid,
                    "reply_markup": {"inline_keyboard": []},
                }, retry_connect=True)
            cont_meta = dict(self._continue_meta.pop(chat, None) or {})
            cont_meta.setdefault("platform", "telegram")
            cont_meta["chat_id"] = chat
            if "chat_type" not in cont_meta:
                cont_meta["chat_type"] = str((msg.get("chat") or {}).get("type") or "private")
            cont_meta.pop("message_id", None)
            await self._dispatch(client, chat, localefmt.chu("làm tiếp", "continue"), cont_meta)
            return
        if data == RETRY_CB:
            await self._tg_call(client, "answerCallbackQuery", {
                "callback_query_id": cq_id,
                "text": localefmt.chu("Đang thử lại…", "Retrying…"),
            }, retry_connect=True)
            if mid:
                await self._tg_call(client, "editMessageReplyMarkup", {
                    "chat_id": chat, "message_id": mid,
                    "reply_markup": {"inline_keyboard": []},
                }, retry_connect=True)
            frm = cq.get("from") or {}
            retry_meta = {
                "platform": "telegram",
                "chat_id": chat,
                "chat_type": str((msg.get("chat") or {}).get("type") or "private"),
                "user_id": str(frm.get("id") or ""),
                "bot_username": getattr(self, "bot_username", ""),
            }
            if self.command_fn:
                res = await self.command_fn("retry", "", chat, retry_meta)
                if res and "ask" in res:
                    await self._dispatch(client, chat, res["ask"], retry_meta)
                    return
                if res and "reply" in res:
                    await self._send(client, chat, res["reply"], res.get("reply_markup"), important=True)
                    return
            await self._send(client, chat, localefmt.chu("Chưa có câu nào để thử lại.", "Nothing earlier to retry."))
            return
        try:
            res = await self.callback_fn(data, chat) if self.callback_fn else None
        except Exception as e:
            print(f"[telegram callback] {type(e).__name__}", file=sys.stderr)
            res = {"alert": f"Lỗi: {type(e).__name__}"}
        # luôn answer để Telegram tắt vòng xoay; alert hiện toast nếu có
        await self._tg_call(client, "answerCallbackQuery",
                            {"callback_query_id": cq_id, "text": (res or {}).get("alert", "")},
                            retry_connect=True)
        if res and res.get("send_file"):
            ok_f, err_f = await self.send_file(res["send_file"], res.get("caption", ""), chat=chat)
            if not ok_f and err_f:
                await self._send(client, chat, f"⚠ {err_f}")
        if not res or "text" not in res:
            if res and res.get("ask"):
                frm = cq.get("from") or {}
                ask_meta = {
                    "platform": "telegram",
                    "chat_id": chat,
                    "chat_type": chat_type or "private",
                    "user_id": str(frm.get("id") or ""),
                    "bot_username": getattr(self, "bot_username", ""),
                }
                await self._dispatch(client, chat, str(res["ask"]), ask_meta)
            return
        out_text = str(res["text"] or "")
        if res.get("keep_original_text"):
            orig_txt = str(msg.get("text") or "").strip()
            if orig_txt:
                budget = max(200, 3900 - len(out_text) - 4)
                head = orig_txt if len(orig_txt) <= budget else orig_txt[: budget - 1] + "…"
                out_text = f"{head}\n\n{out_text}"
        rm = res.get("reply_markup")
        await self._edit_formatted(client, chat, mid, out_text, reply_markup=rm, retry_connect=True)
        if res.get("ask"):
            frm = cq.get("from") or {}
            ask_meta = {
                "platform": "telegram",
                "chat_id": chat,
                "chat_type": chat_type or "private",
                "user_id": str(frm.get("id") or ""),
                "bot_username": getattr(self, "bot_username", ""),
            }
            await self._dispatch(client, chat, str(res["ask"]), ask_meta)

    def start(self):
        self._ensure_v2_state()
        self._stop = False
        self.status = "starting"
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._run_supervised())

    def stop(self):
        self._ensure_v2_state()
        self._stop = True
        self.status = "stopped"
        for t in list(self._current.values()):
            if t and not t.done():
                t.cancel()
        for bucket in list(getattr(self, "_ingest_tasks", {}).values()):
            for t in list(bucket):
                if t and not t.done():
                    t.cancel()
        for alb in list(getattr(self, "_albums", {}).values()):
            t = alb.get("task") if isinstance(alb, dict) else None
            if t and not t.done():
                t.cancel()
        getattr(self, "_albums", {}).clear()
        for t in list(self._lane_tasks):
            if t and not t.done():
                t.cancel()
        self._lane_tasks.clear()
        self._lanes.clear()
        self._current.clear()
        getattr(self, "_ingest_tasks", {}).clear()
        self._cho.clear()
        if self._task:
            self._task.cancel()
            self._task = None
