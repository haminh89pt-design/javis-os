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
import tempfile

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgcodextreo-"))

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


# ---- Stage A7: preserve partial streamed draft + Continue button, never auto-retry after tools ----
class CodexPartialStall(CodexCLI):
    """Stream partial draft (or run a tool first) then hang on idle."""

    def __init__(self, with_tool=False):
        super().__init__(cwd=str(ROOT))
        self.with_tool = with_tool
        self.goi = 0

    def is_available(self):
        return True

    async def query(self, prompt):
        self.goi += 1
        yield {"type": "session", "session_id": "t-partial", "warm": False}
        if self.with_tool:
            yield {"type": "tool_call", "name": "Read", "item": {"type": "command_execution"}}
        yield {"type": "text", "content": "Partial answer step 1"}
        await asyncio.sleep(3600)


os.environ["JAVIS_TG_IDLE_TIMEOUT_S"] = "0.2"
try:
    partial_cli = CodexPartialStall(with_tool=False)
    pr = chay(partial_cli)
    pr_txt = pr.get("text") if isinstance(pr, dict) else ""
    pr_kb = pr.get("reply_markup") if isinstance(pr, dict) else None
    check("idle stall preserves partial draft in dict", isinstance(pr, dict) and "Partial answer step 1" in pr_txt, pr)
    check("idle stall draft includes Continue callback button",
          isinstance(pr_kb, dict)
          and any(btn.get("callback_data") == main.TG_CONTINUE_CB
                  for row in pr_kb.get("inline_keyboard", []) for btn in row),
          pr_kb)
    check("idle stall draft has no em dash", "—" not in pr_txt, pr_txt)

    tool_cli = CodexPartialStall(with_tool=True)
    tr = chay(tool_cli)
    check("never auto-retry after a tool ran", tool_cli.goi == 1 and isinstance(tr, dict), (tool_cli.goi, tr))
finally:
    os.environ.pop("JAVIS_TG_IDLE_TIMEOUT_S", None)


# Verify clicking CONTINUE_CB clears button markup and dispatches a follow-up turn.
import json
import httpx
from telegram_bot import CONTINUE_CB, TelegramBot

dispatched = []


async def _cont_answer(text, meta, progress):
    dispatched.append((text, dict(meta or {})))
    return {"text": "Finished remainder"}


class _MockContinueClient:
    def __init__(self):
        self.calls = []

    async def post(self, url, json=None, data=None, files=None):
        method = url.rsplit("/", 1)[-1]
        self.calls.append((method, json or {}))
        return type("_R", (), {"status_code": 200, "json": lambda s: {"ok": True, "result": {"message_id": 77}}})()


async def _test_continue_button():
    bot = TelegramBot("tok", ["9"], _cont_answer)
    bot._continue_meta["9"] = {"chat_id": "9", "chat_type": "private", "user_id": "99"}
    c = _MockContinueClient()
    await bot._handle_callback(c, {
        "id": "cq-cont",
        "data": CONTINUE_CB,
        "message": {"message_id": 55, "chat": {"id": 9, "type": "private"}},
    })
    if "9" in bot._current:
        await bot._current["9"]
    return c.calls


cb_calls = asyncio.run(_test_continue_button())
check("Continue button answers callback and clears inline keyboard",
      any(m == "answerCallbackQuery" for m, _ in cb_calls)
      and any(m == "editMessageReplyMarkup" and p.get("reply_markup") == {"inline_keyboard": []} for m, p in cb_calls),
      cb_calls)
check("Continue button runs follow-up turn with preserved meta",
      len(dispatched) == 1 and dispatched[0][1].get("user_id") == "99",
      dispatched)

print()
if _fails:
    print(f"ĐỎ {len(_fails)} mục: " + ", ".join(_fails))
    sys.exit(1)
print("Tất cả xanh.")
