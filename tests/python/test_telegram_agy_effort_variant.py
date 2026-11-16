"""Telegram, Antigravity: tự hạ mức suy luận phải tới được model (mức nằm trong tên model).

    python tests/run.py telegram_agy_effort_variant      (KHÔNG mạng)

Đo 16/11/2026: lượt `gemini-4-hydrogen-xhigh` trên Telegram mất 1 đến 4 phút, 20k đến 100k token
ra, kể cả câu ngắn. Cơ chế tự hạ mức chỉ thêm câu nhắc vào prompt, model vẫn chạy xhigh. Luật mới:
lượt được tự hạ thì đổi đuôi tên xuống đúng mức, chỉ khi biến thể đó có trong catalog, không bao
giờ nâng quá biến thể chủ đã chọn.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import os
import sys
import tempfile

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgagyeff-"))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import main  # noqa: E402

_fails = []


def check(name, cond, them=""):
    print(("ok   " if cond else "FAIL ") + name
          + (("  [" + str(them) + "]") if them and not cond else ""))
    if not cond:
        _fails.append(name)


CAT = ["gemini-4-hydrogen-low", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-high",
       "gemini-4-hydrogen-xhigh", "gemini-4-argon-medium", "gemini-4-argon-high"]
f = main._tg_agy_model_theo_muc

check("xhigh hạ xuống low", f("gemini-4-hydrogen-xhigh", "low", CAT) == "gemini-4-hydrogen-low")
check("xhigh hạ xuống medium", f("gemini-4-hydrogen-xhigh", "medium", CAT) == "gemini-4-hydrogen-medium")
check("không nâng medium lên high", f("gemini-4-hydrogen-medium", "high", CAT) == "gemini-4-hydrogen-medium")
check("cùng mức giữ nguyên", f("gemini-4-hydrogen-high", "high", CAT) == "gemini-4-hydrogen-high")
check("biến thể không có trong catalog thì giữ", f("gemini-4-argon-high", "low", CAT) == "gemini-4-argon-high")
check("model không mang mức trong tên thì giữ", f("gemini-4-hydrogen", "low", CAT) == "gemini-4-hydrogen")
check("mức lạ thì giữ", f("gemini-4-hydrogen-xhigh", "off", CAT) == "gemini-4-hydrogen-xhigh")
check("model rỗng", f("", "low", CAT) == "")

src = open(os.path.join(SERVER, "main.py"), encoding="utf-8").read()
check("chỉ đổi khi tự hạ thật sự chạy", "if actual_model and _ad_fired:" in src)
check("ghi sự kiện effort.agy_variant", '"effort.agy_variant"' in src)
check("Antigravity ghi engine.first_output", '{"engine": "antigravity", "ms"' in src)

print("\n" + ("PASS" if not _fails else f"FAIL ({len(_fails)})"))
sys.exit(1 if _fails else 0)
