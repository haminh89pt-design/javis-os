"""telegram-v2 G0: the [tg timing] line names the engine and splits the send time. Run by hand / CI:

    python tests/python/test_tg_timing_v2.py

No pytest, no network (fake HTTP client), no database.

What this pins:
  1. the bot line carries engine/model/warm/fast_path/effort from the engine's note in meta["_timing"];
  2. fmt_fallback says whether the answer went out as plain text after MarkdownV2 failed;
  3. send_ms stays (old log lines keep parsing) and edit_ms / reply_ms split it;
  4. an engine that left no note (error string, customer bot) prints '-' and the turn still ends;
  5. every engine branch of `_tg_answer_engine` writes the note, and never a key or token.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import contextlib
import io
import re
import sys
from pathlib import Path

from telegram_bot import TelegramBot

loi = []


def check(ten, dieu_kien, them=""):
    print(("ok   " if dieu_kien else "FAIL ") + ten + (("  [" + repr(them) + "]") if them and not dieu_kien else ""))
    if not dieu_kien:
        loi.append(ten)


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.content = data, status, b"{}"
        self.text = str(data)

    def json(self):
        return self._d


class FakeClient:
    def __init__(self, md_fails=False):
        self.calls = []
        self._mid = 100
        self.md_fails = md_fails

    async def post(self, url, json=None, data=None, files=None):
        method = url.rsplit("/", 1)[-1]
        payload = json or data or {}
        self.calls.append((method, payload))
        if method in ("sendMessage", "editMessageText"):
            if self.md_fails and payload.get("parse_mode") in ("MarkdownV2", "HTML"):
                return FakeResp({"ok": False, "description": "can't parse entities"}, 400)
            if method == "sendMessage":
                self._mid += 1
                return FakeResp({"ok": True, "result": {"message_id": self._mid}})
        return FakeResp({"ok": True, "result": {}})


def chay_luot(answer_fn, md_fails=False, meta=None):
    bot = TelegramBot.__new__(TelegramBot)
    bot.token, bot.chat_ids, bot.giau_trang_thai = "t", ["7"], False
    bot.answer_fn = answer_fn
    c = FakeClient(md_fails)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        asyncio.run(bot._handle_turn(c, "7", "hello", meta))
    lines = [ln for ln in err.getvalue().splitlines() if ln.startswith("[tg timing]")]
    return c, (lines[-1] if lines else "")


def fields(line):
    return dict(re.findall(r"(\w+)=(\S+)", line))


# ---- 1. engine note flows from meta to the bot line ----

async def _answer_codex(text, meta, progress):
    meta["_timing"] = {"engine": "codex", "model": "gpt-6.1-terra", "warm": True,
                       "fast_path": False, "effort": "low"}
    return {"text": "Doanh thu *12,4 triệu*."}


c, line = chay_luot(_answer_codex)
f = fields(line)
check("timing line printed", bool(line), line)
check("engine from meta", f.get("engine") == "codex", line)
check("model from meta", f.get("model") == "gpt-6.1-terra", line)
check("warm from meta", f.get("warm") == "True", line)
check("fast_path from meta", f.get("fast_path") == "False", line)
check("effort from meta", f.get("effort") == "low", line)
check("MarkdownV2 accepted -> fmt_fallback=False", f.get("fmt_fallback") == "False", line)
for k in ("send_ms", "edit_ms", "reply_ms", "total_ms", "engine_ms", "tools", "tg_delivery_s"):
    check(f"field {k} present", k in f, line)
check("edit_ms is a number", f.get("edit_ms", "-").isdigit(), line)
check("reply_ms is a number", f.get("reply_ms", "-").isdigit(), line)


# ---- 2. MarkdownV2 rejected -> plain text, flagged ----

c2, line2 = chay_luot(_answer_codex, md_fails=True)
check("MarkdownV2 rejected -> fmt_fallback=True", fields(line2).get("fmt_fallback") == "True", line2)
check("answer still delivered as plain text",
      any(m in ("sendMessage", "editMessageText") and "parse_mode" not in p and "12,4" in (p.get("text") or "")
          for m, p in c2.calls))


# ---- 3. no note (error string) -> '-' and nothing breaks ----

async def _answer_loi(text, meta, progress):
    return "⚠ Codex không trả về nội dung nào."


c3, line3 = chay_luot(_answer_loi)
f3 = fields(line3)
check("no note -> engine=-", f3.get("engine") == "-", line3)
check("no note -> model=-", f3.get("model") == "-", line3)
check("error string still sent",
      any("Codex không trả" in (p.get("text") or "") for m, p in c3.calls if m in ("sendMessage", "editMessageText")))

# model names with spaces stay one token
async def _answer_space(text, meta, progress):
    meta["_timing"] = {"engine": "claude", "model": "mặc định"}
    return {"text": "ok"}


_, line4 = chay_luot(_answer_space, meta={"chat_id": "7"})
check("model with a space stays one field", fields(line4).get("model") == "mặc_định", line4)


# ---- 4. _send returns the fallback flag ----

bot = TelegramBot.__new__(TelegramBot)
bot.token, bot.giau_trang_thai = "t", False
check("_send -> False when MarkdownV2 works", asyncio.run(bot._send(FakeClient(), "7", "a")) is False)
with contextlib.redirect_stderr(io.StringIO()):
    check("_send -> True when it fell back", asyncio.run(bot._send(FakeClient(True), "7", "a")) is True)


# ---- 5. every engine branch writes the note (source check, main.py is too heavy to import here) ----

src = (Path(SERVER) / "main.py").read_text(encoding="utf-8")
start = src.index("async def _tg_answer_engine(")
end = src.index("\nasync def ", start + 10)
body = src[start:end]
for engine in ('engine="grok"', 'engine="antigravity"', 'engine="codex"', 'engine="claude"', "engine=prov, model=actual_model"):
    check(f"branch notes {engine}", f"_tg_mark_timing(meta, {engine}" in body)
check("fast path notes fast_path=True", "_tg_mark_timing(meta, fast_path=True" in body)
check("codex notes warm", "_tg_mark_timing(meta, warm=" in body)
check("turn start resets the note", "_tg_mark_timing(meta, reset=True" in body)
check("note never carries a key or token",
      not re.search(r"_tg_mark_timing\([^)]*(api_key|token|conv_sid)", body))
check("no em dash in this test", chr(0x2014) not in Path(__file__).read_text(encoding="utf-8"))

print()
if loi:
    print(f"FAIL: {len(loi)} check(s): {loi}")
    sys.exit(1)
print("All green.")
