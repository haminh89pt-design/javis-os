"""Lượt Telegram chạy Codex mà Codex mở lượt rồi im hẳn: huỷ và chạy lại đúng một lần, cùng model.

    python tests/run.py tg_codex_treo      (KHÔNG mạng, Codex giả)

12/11/2026 bot Telegram của chủ có lượt "Alo" chờ 255 s và lượt bị bỏ sau 900 s: Codex đã mở lượt
nhưng không phát sự kiện nào (không chữ, không tool, không báo kết nối lại). Không có trần nào nên người
dùng chỉ thấy bot im. Điều được ghim:
  - im quá trần sau sự kiện "session" -> huỷ tiến trình, chạy lại một lần, câu trả lời lần hai về đủ;
  - treo cả hai lần -> trả chuỗi lỗi nói rõ, không chạy lần ba;
  - Codex chậm mà vẫn có tiếng trước trần -> không bị cắt;
  - không có em dash trong câu báo.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import main  # noqa: E402
from claude_cli import CodexCLI  # noqa: E402

_fails = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{detail!r}]"))
    if not cond:
        _fails.append(name)


main.openai_oauth.write_codex_auth = lambda *a, **kw: None
main._apply_codex_hub = lambda *a, **kw: None
main._plan_account_apply = lambda *a, **kw: None
main._codex_safe_model = lambda m: m
os.environ["JAVIS_TG_CODEX_FIRST_OUTPUT_S"] = "1"


class CodexGia(CodexCLI):
    """Mỗi lần gọi lấy một kịch bản: "treo" = mở lượt rồi im mãi; số = chờ bấy nhiêu giây rồi trả lời."""

    def __init__(self, kich_ban):
        super().__init__(cwd=str(ROOT))
        self.kich_ban = list(kich_ban)
        self.goi = 0
        self.dong = 0

    def is_available(self):
        return True

    async def query(self, prompt):
        self.goi += 1
        kb = self.kich_ban.pop(0)
        try:
            yield {"type": "session", "session_id": "t1", "warm": False}
            if kb == "treo":
                await asyncio.sleep(3600)
            await asyncio.sleep(kb)
            yield {"type": "text", "content": "Kết quả kiểm tra xong."}
            yield {"type": "final", "content": "Kết quả kiểm tra xong.", "tokens_in": 1, "tokens_out": 1}
        finally:
            self.dong += 1


def chay(cli):
    sess = {"last": None, "sent": set(), "codex": cli}
    return asyncio.run(main._tg_answer_engine(
        "kiểm tra giúp mình tiến trình đang chạy ở các brain", {"chat_id": "9", "chat_type": "private"}, None,
        chat_id="9", sess=sess, brain="brain", mcfg={}, prov="openai-oauth", kind="oauth",
        api_key="", api_model="gpt-test"))


cli = CodexGia(["treo", 0])
r = chay(cli)
check("treo một lần -> chạy lại và trả lời", isinstance(r, dict) and "Kết quả" in (r.get("text") or ""), r)
check("gọi đúng hai lần", cli.goi == 2, cli.goi)
check("lần treo đã được đóng (không bỏ tiến trình chạy ngầm)", cli.dong == 2, cli.dong)

cli = CodexGia(["treo", "treo", 0])
r = chay(cli)
check("treo hai lần -> báo lỗi rõ", isinstance(r, str) and "không phản hồi" in r, r)
check("không chạy lần ba", cli.goi == 2, cli.goi)
check("không có em dash", "—" not in (r if isinstance(r, str) else ""))

cli = CodexGia([0.5])
r = chay(cli)
check("có tiếng trước trần -> không bị cắt", isinstance(r, dict) and cli.goi == 1, (r, cli.goi))

print()
if _fails:
    print(f"ĐỎ {len(_fails)} mục: " + ", ".join(_fails))
    sys.exit(1)
print("Tất cả xanh.")
