"""Telegram, Claude Code: tự hạ mức suy luận không được giết tiến trình `claude` chạy sẵn.

    python tests/run.py telegram_claude_warm_effort      (KHÔNG mạng)

Đo 16/11/2026: lượt Claude trên Telegram chạy warm=False, ~10 s mới ra sự kiện đầu, log có
`config changed (effort)`. Mức suy luận nằm trong dấu vân tay của slot warm, nên cơ chế tự hạ mức
(high -> low cho câu ngắn) làm mở lại tiến trình. Luật mới: mức thấp hơn slot thì giữ mức của slot,
mức cao hơn thì vẫn mở lại như cũ. Không có slot thì cơ chế tự hạ/nâng chạy y như trước.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import os
import sys
import tempfile

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgwarmeff-"))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import main  # noqa: E402
import warm_pool  # noqa: E402

_fails = []


def check(name, cond, them=""):
    print(("ok   " if cond else "FAIL ") + name
          + (("  [" + str(them) + "]") if them and not cond else ""))
    if not cond:
        _fails.append(name)


class _Cli:
    def __init__(self, effort, session_id="s-1"):
        self.effort = effort
        self.session_id = session_id


class _Handle:
    def __init__(self, effort):
        self.parts = {"effort": effort}


class _Slot:
    def __init__(self, effort, kind="claude"):
        self.kind = kind
        self.handle = _Handle(effort)


_slots = {}
_peek_cu = warm_pool.POOL.peek
warm_pool.POOL.peek = lambda key: _slots.get(key)
try:
    _slots["k"] = _Slot("high")
    c = _Cli("low")
    r = main._tg_claude_keep_warm_effort(c, "k")
    check("slot high, lượt tự hạ xuống low: giữ high", r == ("low", "high") and c.effort == "high", (r, c.effort))

    c = _Cli("xhigh")
    r = main._tg_claude_keep_warm_effort(c, "k")
    check("slot high, lượt nâng lên xhigh: không can thiệp (mở lại)", r is None and c.effort == "xhigh", (r, c.effort))

    c = _Cli("high")
    check("cùng mức: không can thiệp", main._tg_claude_keep_warm_effort(c, "k") is None and c.effort == "high")

    c = _Cli("low")
    check("không có slot: tự hạ chạy như cũ",
          main._tg_claude_keep_warm_effort(c, "khac") is None and c.effort == "low")

    c = _Cli("low", session_id=None)
    check("chưa có mạch native (lượt lạnh dù sao): không can thiệp",
          main._tg_claude_keep_warm_effort(c, "k") is None and c.effort == "low")

    _slots["max"] = _Slot("max")
    c = _Cli("xhigh")
    check("thang Claude Code có max (Javis ultra): vẫn so được",
          main._tg_claude_keep_warm_effort(c, "max") == ("xhigh", "max") and c.effort == "max")

    _slots["la"] = _Slot(None)
    c = _Cli("low")
    check("slot không ghi mức: không đoán", main._tg_claude_keep_warm_effort(c, "la") is None and c.effort == "low")

    _slots["cx"] = _Slot("high", kind="codex")
    c = _Cli("low")
    check("slot của engine khác: không đụng", main._tg_claude_keep_warm_effort(c, "cx") is None and c.effort == "low")

    c = _Cli(None)
    check("CLI cũ không có --effort: không đụng", main._tg_claude_keep_warm_effort(c, "k") is None and c.effort is None)
finally:
    warm_pool.POOL.peek = _peek_cu

_src = (ROOT / "server" / "main.py").read_text(encoding="utf-8")
check("nhánh Claude Telegram gọi luật giữ mức trước khi chạy engine",
      _src.index("_tg_claude_keep_warm_effort(cli, _claude_warm_key)") < _src.index("claude_warm.query(cli, prompt, _claude_warm_key)"))
check("nhánh Claude Telegram ghi engine.first_output",
      '{"engine": "claude", "ms": int((time.time() - t0) * 1000)' in _src)

print()
if _fails:
    print(f"{len(_fails)} test HỎNG: " + ", ".join(_fails))
    sys.exit(1)
print("Tất cả test telegram_claude_warm_effort đã qua.")
