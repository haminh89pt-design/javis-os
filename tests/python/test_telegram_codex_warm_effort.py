"""Telegram, Codex: tự hạ mức suy luận không được giết `codex app-server` chạy sẵn.

    python tests/run.py telegram_codex_warm_effort      (KHÔNG mạng)

Đo 16/11/2026 (runtime.db): 17% lượt Codex trên Telegram chạy lạnh, ~6 s mới ra chữ đầu so với ~3 s
khi warm. `model_reasoning_effort` là một `-c` của app-server nên nằm trong dấu vân tay slot warm;
tự hạ mức (high -> low) làm mở lại tiến trình. Luật giống nhánh Claude: thấp hơn slot thì giữ mức
của slot, cao hơn thì mở lại như cũ.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import os
import sys
import tempfile

os.environ.setdefault("JAVIS_STATE_DIR", tempfile.mkdtemp(prefix="javis-tgcodexwarm-"))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import main  # noqa: E402
import warm_pool  # noqa: E402
import codex_steer  # noqa: E402

_fails = []


def check(name, cond, them=""):
    print(("ok   " if cond else "FAIL ") + name
          + (("  [" + str(them) + "]") if them and not cond else ""))
    if not cond:
        _fails.append(name)


class _Cli:
    def __init__(self, effort, session_id="t-1"):
        self.warm_key = "k"
        self.session_id = session_id
        self.cli_path = sys.executable
        self.profile = None
        self.extra_config = ["service_tier=fast"] + ([f"model_reasoning_effort={effort}"] if effort else [])
        self.sandbox = "danger-full-access"
        self.transport = "stdio"
        self.hub_turn = False
        self.cwd = str(ROOT)
        self.model = "gpt-6.1-terra"
        self.codex_home = tempfile.gettempdir()


def _fp(effort, **kw):
    c = _Cli(effort, **kw)
    return codex_steer._fingerprint(c, codex_steer._args(c, None))


class _Slot:
    def __init__(self, fp, kind="codex", busy=False):
        self.kind, self.fingerprint, self.busy = kind, fp, busy


def _eff(c):
    return [x for x in c.extra_config if x.startswith("model_reasoning_effort=")]


_slots = {}
_peek_cu = warm_pool.POOL.peek
warm_pool.POOL.peek = lambda key: _slots.get(key)
try:
    _slots["k"] = _Slot(_fp("high"))
    c = _Cli("low")
    r = main._tg_codex_keep_warm_effort(c)
    check("slot high, lượt tự hạ low: giữ high", r == ("low", "high") and _eff(c) == ["model_reasoning_effort=high"], (r, c.extra_config))
    check("giữ mức không làm mất -c khác", "service_tier=fast" in c.extra_config, c.extra_config)
    check("sau khi giữ, dấu vân tay khớp slot", codex_steer._fingerprint(c, codex_steer._args(c, None)) == _slots["k"].fingerprint)

    c = _Cli("xhigh")
    check("lượt nâng lên cao hơn slot: không đụng", main._tg_codex_keep_warm_effort(c) is None and _eff(c) == ["model_reasoning_effort=xhigh"])

    c = _Cli("high")
    check("cùng mức: không đụng", main._tg_codex_keep_warm_effort(c) is None and _eff(c) == ["model_reasoning_effort=high"])

    _slots["k"] = _Slot(_fp("high", session_id="khac"))
    c = _Cli("low")
    check("slot của thread khác: giữ mức tự hạ", main._tg_codex_keep_warm_effort(c) is None and _eff(c) == ["model_reasoning_effort=low"], c.extra_config)

    _slots["k"] = _Slot(_fp("high"), busy=True)
    c = _Cli("low")
    check("slot đang bận: không đụng", main._tg_codex_keep_warm_effort(c) is None and _eff(c) == ["model_reasoning_effort=low"])

    _slots["k"] = _Slot(_fp("high"), kind="claude")
    check("slot của engine khác: không đụng", main._tg_codex_keep_warm_effort(_Cli("low")) is None)

    _slots.clear()
    c = _Cli("low")
    check("không có slot: tự hạ chạy như cũ", main._tg_codex_keep_warm_effort(c) is None and _eff(c) == ["model_reasoning_effort=low"])

    _slots["k"] = _Slot(_fp("high"))
    check("chưa có thread (lượt đầu): không đụng", main._tg_codex_keep_warm_effort(_Cli("low", session_id=None)) is None)
    check("không có mức -c: không đụng", main._tg_codex_keep_warm_effort(_Cli(None)) is None)

    # Thứ tự thật trong production (`_codex_do_sau` trước `_codex_fast`) + `hub_turn=True` có `turn_key`:
    # trước bản vá 2026-11-21, `_fingerprint` để sót `-c` trần của `turn_key` và helper đẩy
    # `model_reasoning_effort=` xuống sau `service_tier=` khiến mọi lượt Telegram đều lệch vân tay.
    c_prod_hi = _Cli("medium")
    c_prod_hi.hub_turn = True
    c_prod_hi.extra_config = ["model_reasoning_effort=medium", "service_tier=default"]
    fp_hub = codex_steer._fingerprint(
        c_prod_hi,
        codex_steer._args(c_prod_hi, 'mcp_servers.javis.http_headers.X-Javis-Turn="lane-abc"'),
    )
    fp_no_key = codex_steer._fingerprint(c_prod_hi, codex_steer._args(c_prod_hi, None))
    check("hub turn_key: _fingerprint bỏ trọn cặp -c + turn_key nên khớp _args(cli, None)",
          fp_hub == fp_no_key, (fp_hub[:12], fp_no_key[:12]))

    _slots["k"] = _Slot(fp_hub)
    c_prod_lo = _Cli("low")
    c_prod_lo.hub_turn = True
    c_prod_lo.extra_config = ["model_reasoning_effort=low", "service_tier=default"]
    r_prod = main._tg_codex_keep_warm_effort(c_prod_lo)
    check("thứ tự production (effort trước service_tier) + hub turn_key: giữ được warm slot",
          r_prod == ("low", "medium")
          and c_prod_lo.extra_config == ["model_reasoning_effort=medium", "service_tier=default"],
          (r_prod, c_prod_lo.extra_config))
finally:
    warm_pool.POOL.peek = _peek_cu

src = open(os.path.join(SERVER, "main.py"), encoding="utf-8").read()
check("nhánh Codex Telegram gọi helper sau _codex_fast",
      "_codex_fast(ccli)\n        _eff_giu = None if bot else _tg_codex_keep_warm_effort(ccli)" in src)

print("\n" + ("PASS" if not _fails else f"{len(_fails)} FAIL"))
sys.exit(1 if _fails else 0)
