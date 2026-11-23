"""Owner Telegram turns: warm Codex after a shell command, low effort for a plain photo.

    python tests/run.py telegram_turn_speed

Measured 13/11/2026 from runtime_events: every owner Telegram turn that ran a shell command made the next
turn cold (warm=False, 6 to 10 s to first word, up to 33 s), because codex_steer dropped the warm process
after ANY command. A bill photo with no caption also ran at the card's effort. Pinned here:
  1. `_descendants` sees a live child and forgets it once it exits; `_commands_left` keeps the process only
     when no new child is left (unknown tree = careful, drop it);
  2. the keep rule asks `_commands_left` instead of a blanket `not ran_command`;
  3. a downloaded photo is judged by its caption: none or a short plain one = low, an action word keeps
     the effort, a file or a failed download keeps it too.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import os
import subprocess
import sys
import tempfile
import time

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgturnspeed-"))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import codex_steer  # noqa: E402

_fails = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{detail!r}]"))
    if not cond:
        _fails.append(name)


# ---- 1. the process tree ----
me = os.getpid()
before = codex_steer._descendants(me)
check("descendants: listable on this platform", before is not None, before)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"])
try:
    time.sleep(0.2)
    during = codex_steer._descendants(me) or set()
    check("descendants: a live child is seen", child.pid in during, during)
    check("commands_left: a child still running -> True",
          asyncio.run(codex_steer._commands_left(me, before)) is True)
finally:
    child.kill()
    child.wait()
time.sleep(0.2)
check("commands_left: the child exited -> False", asyncio.run(codex_steer._commands_left(me, before)) is False)
check("commands_left: unknown tree before the turn -> True (stay careful)",
      asyncio.run(codex_steer._commands_left(me, None)) is True)

# ---- 2. wiring ----
src = (SERVER / "codex_steer.py").read_text(encoding="utf-8")
check("keep rule: no blanket `not ran_command`", "and not ran_command)" not in src)
check("keep rule: asks _commands_left after a command", "keep = not await _commands_left(proc.pid, before)" in src)
check("tree snapshot taken at turn start, only for a warm-capable turn",
      "tree_before = asyncio.ensure_future(asyncio.to_thread(_descendants, proc.pid)) if warm_key else None" in src)

# ---- 3. effort for a photo ----
import main  # noqa: E402

ANH = "[Người dùng gửi ảnh qua Telegram, gateway đã tải về: C:\\x\\inbox\\a b.jpg]"
os.environ.pop("JAVIS_TG_ADAPTIVE_EFFORT", None)
check("photo with no caption -> low", main._tg_effort_adaptive(ANH, "high") == "low")
check("photo with a short plain caption -> low", main._tg_effort_adaptive(ANH + "\nbill cô Hà", "xhigh") == "low")
check("photo with an action caption keeps the effort",
      main._tg_effort_adaptive(ANH + "\nghi vào sổ thu giúp anh", "high") is None)
check("photo at low already -> unchanged", main._tg_effort_adaptive(ANH, "low") is None)
check("a file keeps the effort",
      main._tg_effort_adaptive("[Người dùng gửi file qua Telegram, gateway đã tải về: C:\\x\\a.pdf]", "high") is None)
check("a failed photo download keeps the effort",
      main._tg_effort_adaptive("[Người dùng gửi ảnh qua Telegram nhưng tải về lỗi: Timeout]", "high") is None)
check("plain short question still -> low", main._tg_effort_adaptive("E khỏe k", "high") == "low")
os.environ["JAVIS_TG_ADAPTIVE_EFFORT"] = "0"
check("switch off -> photo keeps the effort", main._tg_effort_adaptive(ANH, "high") is None)
os.environ.pop("JAVIS_TG_ADAPTIVE_EFFORT", None)

print("\nAll green." if not _fails else f"\n{len(_fails)} FAIL: {_fails}")
sys.exit(1 if _fails else 0)
