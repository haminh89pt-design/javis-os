"""Telegram /model: mức suy luận theo từng chat và lối tắt model.

    python tests/run.py telegram_model_effort      (KHÔNG mạng)

Chủ repo 2026-11-16: "/model chọn model xong chọn tiếp mức suy luận; đưa Opus 5.5, Sonnet 5.5, Astra 6,
Terra 6.1, Hydrogen ra ngoài". Mức nằm trong ô ghim riêng của chat (model.telegram_chats[chat]), là mức NỀN:
cơ chế tự hạ/nâng của lượt Telegram vẫn chạy sau nó.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import os
import sys
import tempfile

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgeffort-"))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import model_routing as mr  # noqa: E402

_fails = []


def check(name, cond, them=""):
    print(("ok   " if cond else "FAIL ") + name
          + (("  [" + str(them) + "]") if them and not cond else ""))
    if not cond:
        _fails.append(name)


def chay(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ============================================================
# 1. Kho lưu mức theo từng chat
# ============================================================
m = {}
mr.set_telegram_pin(m, "1", "openai-oauth", "gpt-6.1-terra")
check("đặt mức cho chat đã ghim trả True", mr.set_telegram_reasoning(m, "1", "high") is True)
check("đọc lại được mức", mr.telegram_reasoning(m, "1") == "high", mr.telegram_reasoning(m, "1"))
check("telegram_pin vẫn chỉ trả provider và model",
      mr.telegram_pin(m, "1") == {"provider": "openai-oauth", "model": "gpt-6.1-terra"}, mr.telegram_pin(m, "1"))
mr.set_telegram_pin(m, "1", "openai-oauth", "gpt-6.1-terra")
check("ghim lại ĐÚNG cặp cũ thì giữ mức", mr.telegram_reasoning(m, "1") == "high")
mr.set_telegram_pin(m, "1", "openai-oauth", "gpt-6-astra")
check("đổi sang model khác thì BỎ mức cũ (model mới có thể không hỗ trợ)", mr.telegram_reasoning(m, "1") == "",
      mr.telegram_reasoning(m, "1"))

m2 = {}
check("chat chưa ghim: không ghi gì", mr.set_telegram_reasoning(m2, "2", "high") is False
      and "2" not in (m2.get("telegram_chats") or {}), m2)
mr.set_telegram_pin(m2, "1", "anthropic-cli", "opus")
mr.set_telegram_reasoning(m2, "1", "medium")
check("mức không hợp lệ (ultra, off) bị từ chối và giữ mức cũ",
      mr.set_telegram_reasoning(m2, "1", "ultra") is False
      and mr.set_telegram_reasoning(m2, "1", "off") is False
      and mr.telegram_reasoning(m2, "1") == "medium", mr.telegram_reasoning(m2, "1"))
check("level rỗng thì xóa mức", mr.set_telegram_reasoning(m2, "1", "") is True
      and mr.telegram_reasoning(m2, "1") == "")

m3 = {}
mr.set_telegram_pin(m3, "1", "anthropic-cli", "opus")
mr.set_telegram_reasoning(m3, "1", "high")
mr.set_telegram_pin(m3, "3", "anthropic-cli", "sonnet")
mr.set_telegram_reasoning(m3, "3", "medium")
mr.set_telegram_pin(m3, "1", "", "")
check("bỏ ghim chat 1 xóa luôn mức của nó", mr.telegram_reasoning(m3, "1") == "")
check("chat 3 không bị ảnh hưởng", mr.telegram_reasoning(m3, "3") == "medium")

import main  # noqa: E402
import codex_models  # noqa: E402

_LISTS = {"anthropic-cli": ["opus", "sonnet"],
          "openai-oauth": ["gpt-6-astra", "gpt-6.1-terra"],
          "antigravity-cli": ["gemini-4-hydrogen-low", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-high"]}
_DEEPSEEK_OLD = "chuitv1907/deepseek-v4.1-flash-1017-uncensored"
_DEEPSEEK_ULTRAFAST = "bamzdwi/deepseek-v4.1-flash-1017-ultrafast"
_LISTS["openai-compat"] = [_DEEPSEEK_OLD, _DEEPSEEK_ULTRAFAST]


async def _models_gia(pid):
    ids = _LISTS.get(pid, [])
    main._TG_MODEL_LISTS[pid] = ids
    return ids


def _nut_cua(kb):
    return [b["callback_data"] for hang in kb["inline_keyboard"] for b in hang]


# ============================================================
# 2. Mức nào được hiện, bàn phím mức, lối tắt
# ============================================================
check("Antigravity: mức nằm trong tên model nên không có bước chọn mức",
      main._tg_levels_for("antigravity-cli", "gemini-4-hydrogen-low") == [])
check("Claude Code: đủ bốn mức", main._tg_levels_for("anthropic-cli", "opus") == ["low", "medium", "high", "xhigh"])
_old_eff = dict(codex_models._EFFORTS)
codex_models._EFFORTS["gpt-6.1-terra"] = ["low", "medium", "high"]
try:
    check("Codex: chỉ hiện mức model khai (không có xhigh thì không có nút xhigh)",
          main._tg_levels_for("openai-oauth", "gpt-6.1-terra") == ["low", "medium", "high"],
          main._tg_levels_for("openai-oauth", "gpt-6.1-terra"))
finally:
    codex_models._EFFORTS.clear()
    codex_models._EFFORTS.update(_old_eff)
check("Codex chưa biết thang: rơi về bốn mức chung",
      main._tg_levels_for("openai-oauth", "model-la") == ["low", "medium", "high", "xhigh"])

_kb = main._model_level_kb("openai-oauth", "gpt-6.1-terra", "high")
_nut = _nut_cua(_kb)
check("bàn phím mức: nút mr:high có dấu ✓", any(b["callback_data"] == "mr:high" and b["text"].startswith("✓")
      for hang in _kb["inline_keyboard"] for b in hang))
check("bàn phím mức: có nút Tự động (mr:-) và nút Đóng", "mr:-" in _nut and "mx" in _nut, _nut)
check("callback_data không quá 64 byte", all(len(c.encode()) <= 64 for c in _nut))
_kbh = main._model_hydrogen_kb("gemini-4-hydrogen-medium")
check("Hydrogen: ba nút mh:low|medium|high, nút đang dùng có ✓",
      {"mh:low", "mh:medium", "mh:high"} <= set(_nut_cua(_kbh))
      and any(b["callback_data"] == "mh:medium" and b["text"].startswith("✓")
              for hang in _kbh["inline_keyboard"] for b in hang))

_that_models_for, _that_ready, _that_read = main._tg_models_for, main._tg_prov_ready, main.cfgmod.read_settings
main._tg_models_for = _models_gia
main._tg_prov_ready = lambda pid, m: True
main.cfgmod.read_settings = lambda: {"model": {"main": {"provider": "anthropic-cli", "model": "opus"}}}
try:
    main._TG_MODEL_LISTS.clear()
    main._TG_MODEL_LISTS.update(_LISTS)
    check("lối tắt: lấy đúng id từ danh sách của nhà (astra, terra)",
          chay(main._tg_shortcut_model("openai-oauth", "terra")) == "gpt-6.1-terra"
          and chay(main._tg_shortcut_model("openai-oauth", "astra")) == "gpt-6-astra")
    check("lối tắt: không model nào khớp thì trả rỗng", chay(main._tg_shortcut_model("openai-oauth", "luna")) == "")
    main.cfgmod.read_settings = lambda: {"model": {"defaults": {"openai-oauth": {"model": "gpt-6.1-terra-fast"}}}}
    check("lối tắt: ưu tiên model mặc định của nhà nếu khớp tên",
          chay(main._tg_shortcut_model("openai-oauth", "terra")) == "gpt-6.1-terra-fast")
    main.cfgmod.read_settings = lambda: {"model": {"main": {"provider": "anthropic-cli", "model": "opus"}}}
    _kb = chay(main._model_provider_kb())
    _nut = _nut_cua(_kb)
    _mk = ["mk:opus", "mk:sonnet", "mk:astra", "mk:terra", "mk:hydrogen", f"mk:{_DEEPSEEK_ULTRAFAST}"]
    check("màn đầu /model có đủ 6 lối tắt", all(x in _nut for x in _mk), _nut)
    check("lối tắt DeepSeek hiển thị Ultrafast và chọn đúng model",
          any(b["text"] == "DeepSeek V4.1 Flash 1017 Ultrafast" and b["callback_data"] == f"mk:{_DEEPSEEK_ULTRAFAST}"
              for row in _kb["inline_keyboard"] for b in row)
          and chay(main._tg_shortcut_model("openai-compat", _DEEPSEEK_ULTRAFAST)) == _DEEPSEEK_ULTRAFAST
          and not any("uncensored" in c for c in _nut if c.startswith("mk:")))
    check("lối tắt nằm TRƯỚC danh sách nhà cung cấp",
          max(_nut.index(x) for x in _mk) < min(i for i, c in enumerate(_nut) if c.startswith("mp:")), _nut)
    main._tg_prov_ready = lambda pid, m: pid != "anthropic-cli"
    _nut2 = _nut_cua(chay(main._model_provider_kb()))
    check("nhà chưa kết nối thì ẩn lối tắt của nó", "mk:opus" not in _nut2 and "mk:sonnet" not in _nut2
          and "mk:terra" in _nut2, _nut2)
finally:
    main._tg_models_for, main._tg_prov_ready, main.cfgmod.read_settings = _that_models_for, _that_ready, _that_read


# ============================================================
# 3. Nút bấm: ms / mk / mh / mr và /model theo, /model ghim
# ============================================================
from unittest.mock import patch  # noqa: E402

_S = {}
_ghi = []


def _cau_hinh_moi():
    _S.clear()
    _S["model"] = {"main": {"provider": "anthropic-cli", "model": "opus"}}
    _ghi.clear()


def _bam(data, chat):
    with patch.object(main.cfgmod, "read_settings", lambda: _S), \
            patch.object(main.cfgmod, "write_settings", lambda s: _ghi.append(1)), \
            patch.object(main, "_tg_brain", lambda k: "brain"), \
            patch.object(main, "_tg_prov_ready", lambda pid, m: True), \
            patch.object(main, "_tg_models_for", _models_gia):
        main._TG_MODEL_LISTS.clear()
        main._TG_MODEL_LISTS.update(_LISTS)
        return chay(main._tg_callback(data, chat))


def _lenh(cmd, arg, chat):
    with patch.object(main.cfgmod, "read_settings", lambda: _S), \
            patch.object(main.cfgmod, "write_settings", lambda s: _ghi.append(1)), \
            patch.object(main, "_tg_brain", lambda k: "brain"), \
            patch.object(main, "_tg_owner_cmd_allowed", lambda *a, **k: True), \
            patch.object(main.telegram_control, "pin", lambda *a, **k: None):
        return chay(main._tg_command(cmd, arg, chat))


_cau_hinh_moi()
_r = _bam("mk:terra", "1")
check("mk:terra ghim đúng model cho chat 1 và hiện bàn phím mức",
      mr.telegram_pin(_S["model"], "1") == {"provider": "openai-oauth", "model": "gpt-6.1-terra"}
      and "mr:high" in _nut_cua(_r["reply_markup"]), (_S, _r))
check("chat khác không bị ghim theo", mr.telegram_pin(_S["model"], "2") == {})
_r = _bam("mr:high", "1")
check("mr:high lưu mức cho chat 1", mr.telegram_reasoning(_S["model"], "1") == "high", _S)
_n = len(_ghi)
_r2 = _bam("mr:high", "2")
check("mr:high ở chat chưa ghim: báo lỗi, KHÔNG ghi", "alert" in _r2 and len(_ghi) == _n
      and mr.telegram_reasoning(_S["model"], "2") == "", (_r2, len(_ghi), _n))
_r = _bam("mr:-", "1")
check("mr:- xóa mức (Tự động)", mr.telegram_reasoning(_S["model"], "1") == "")

_bam("mr:high", "1")
_bam("ms:openai-oauth:0", "1")
check("chọn model khác bằng danh sách thì mức cũ bị bỏ",
      mr.telegram_reasoning(_S["model"], "1") == "" and mr.telegram_pin(_S["model"], "1")["model"] == "gpt-6-astra", _S)

_r = _bam("mh:medium", "1")
check("mh:medium ghim gemini-4-hydrogen-medium trên Antigravity, không còn bước chọn mức",
      mr.telegram_pin(_S["model"], "1") == {"provider": "antigravity-cli", "model": "gemini-4-hydrogen-medium"}
      and mr.telegram_reasoning(_S["model"], "1") == "" and "reply_markup" not in _r, (_S, _r))
_r = _bam("mk:hydrogen", "1")
check("mk:hydrogen hiện ba biến thể", {"mh:low", "mh:medium", "mh:high"} <= set(_nut_cua(_r["reply_markup"])), _r)

_n = len(_ghi)
_r = _bam("mk:zzz", "1")
check("lối tắt lạ: báo lỗi, không ghi", "alert" in _r and len(_ghi) == _n, _r)
_r = _bam("mh:ultra", "1")
check("mh với mức lạ: báo lỗi, không ghi", "alert" in _r and len(_ghi) == _n, _r)

_cau_hinh_moi()
_bam("mk:terra", "1"); _bam("mr:high", "1")
_bam("mk:sonnet", "3"); _bam("mr:medium", "3")
_lenh("model", "ghim", "1")
check("/model ghim giữ mức đã chọn", mr.telegram_reasoning(_S["model"], "1") == "high", _S)
_lenh("model", "theo", "1")
check("/model theo xóa ghim và mức của chat 1", mr.telegram_pin(_S["model"], "1") == {}
      and mr.telegram_reasoning(_S["model"], "1") == "", _S)
check("chat 3 giữ nguyên mức", mr.telegram_reasoning(_S["model"], "3") == "medium", _S)


# ============================================================
# 4. Lượt chat bắt đầu từ mức đã chọn của chat
# ============================================================
_mc = {"telegram_chats": {"1": {"provider": "openai-oauth", "model": "gpt-6.1-terra", "reasoning": "high"}},
       "telegram": {"reasoning": "low"}}
check("mức riêng của chat thắng", main._tg_base_level(_mc, "1", "medium") == "high")
check("chat chưa chọn thì rơi về mức chung của Telegram", main._tg_base_level(_mc, "2", "medium") == "low")
check("không có gì thì giữ mức của thẻ", main._tg_base_level({}, "2", "medium") == "medium")
check("chat_id kiểu số vẫn khớp", main._tg_base_level(_mc, 1, "medium") == "high")
check("_tg_answer_engine đọc mức qua _tg_base_level, adaptive vẫn chạy sau nó",
      "_tg_base_level(" in (ROOT / "server" / "main.py").read_text(encoding="utf-8")
      and "_tg_effort_adaptive(text, reasoning," in (ROOT / "server" / "main.py").read_text(encoding="utf-8"))

print()
if _fails:
    print(f"{len(_fails)} test HỎNG: " + ", ".join(_fails))
    sys.exit(1)
print("Tất cả test telegram_model_effort đã qua.")
