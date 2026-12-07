"""Kiểm thử toàn diện 4 giai đoạn tối ưu Bot Telegram (tốc độ, chống treo, thông minh, điều khiển Javis).

    python tests/run.py telegram_toi_uu
"""
from _paths import ROOT, SERVER  # noqa: E402,F401
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

os.environ["JAVIS_STATE_DIR"] = tempfile.mkdtemp(prefix="tg-toiuu-state-")
os.environ["BRAINS_DIR"] = tempfile.mkdtemp(prefix="tg-toiuu-brains-")
os.environ["JAVIS_API_STREAM_TOOLS"] = "0"

import bot_gateway
import channel_context
import chat_bridge as CB
import chat_transfer as CT
import lenh_he_thong
import luot_dang_chay as LD
import main
import telegram_bot
import warm_pool
from chat_runtime import ChatRuntime
from telegram_bot import TelegramBot

_fails = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  [{detail!r}]"))
    if not cond:
        _fails.append(name)


# ============================================================
# GIAI ĐOẠN 1: TỐC ĐỘ & CHỐNG TREO
# ============================================================

# 1.1: Tách _ingest_attachment / _nghe_tin_thoai khỏi vòng _loop
_src_tg = (SERVER / "telegram_bot.py").read_text(encoding="utf-8")
_loop_part = _src_tg.split("async def _loop", 1)[1].split("async def _handle_callback", 1)[0]
check("GĐ1.1: _loop không còn await _ingest_attachment ở thân chính (chỉ nằm trong closure _nap_media/_ingest_reply_media)",
      "async def _nap_media" in _loop_part and "async def _ingest_reply_media" in _loop_part)
check("GĐ1.1: _loop đóng gói _ingest_fn vào meta để chạy trong task của lượt",
      'meta["_ingest_fn"] = _nap_media' in _loop_part and 'meta["_ingest_fn"] = _ingest_reply_media' in _loop_part)


class _FakeResp:
    def __init__(self, data):
        self._d, self.status_code, self.content = data, 200, b"{}"
        self.text = str(data)

    def json(self):
        return self._d


class _FakeClient:
    def __init__(self):
        self.calls = []
        self._mid = 200

    async def post(self, url, json=None, data=None, files=None):
        method = url.rsplit("/", 1)[-1]
        self.calls.append((method, json or data or {}, time.monotonic()))
        if method == "sendMessage":
            self._mid += 1
            return _FakeResp({"ok": True, "result": {"message_id": self._mid}})
        return _FakeResp({"ok": True, "result": {}})

    def goi(self, method):
        return [p for m, p, _ in self.calls if m == method]


async def _test_stage1_nonblocking_and_preview():
    # Kiểm chứng _dispatch không bị chặn bởi _ingest_fn chậm và /stop huỷ được ngay
    ingest_started = asyncio.Event()
    ingest_release = asyncio.Event()
    answer_called = []

    async def slow_ingest():
        ingest_started.set()
        await ingest_release.wait()
        return "[Đã tải ảnh xong]\nchào bạn"

    async def fake_answer(text, meta, progress):
        answer_called.append(text)
        await progress("⚙ Đang gọi: Read")
        await progress(main._tg_nhap_preview("Bản nháp câu trả lời đang được gõ trực tiếp"))
        return {"text": "Câu trả lời hoàn chỉnh."}

    bot = TelegramBot("tok", "100,200", answer_fn=fake_answer)
    client = _FakeClient()

    t0 = time.monotonic()
    await bot._dispatch(client, "100", "", {"chat_id": "100", "_ingest_fn": slow_ingest})
    elapsed_dispatch = time.monotonic() - t0
    check("GĐ1.1: _dispatch trả về tức thì (<0.05s) dù media đang tải", elapsed_dispatch < 0.05, elapsed_dispatch)

    await asyncio.wait_for(ingest_started.wait(), timeout=1.0)
    # Tin trạng thái "🤔 Javis đang xử lý…" phải được gửi ngay trong khi _ingest_fn vẫn đang chạy
    gui_som = client.goi("sendMessage")
    check("GĐ1.1: gửi tin trạng thái ngay trước khi tải xong media",
          len(gui_som) == 1 and "đang xử lý" in (gui_som[0].get("text") or "").lower(), gui_som)

    ingest_release.set()
    task_100 = bot._current.get("100")
    if task_100:
        await asyncio.wait_for(task_100, timeout=2.0)
    check("GĐ1.1: sau khi _ingest_fn xong, nội dung được đưa vào answer_fn",
          answer_called == ["[Đã tải ảnh xong]\nchào bạn"], answer_called)

    # Kiểm thử huỷ bằng /stop khi _ingest_fn đang chạy ở nền (chat đang bận)
    bg_cancelled = False

    async def stuck_ingest():
        nonlocal bg_cancelled
        try:
            await asyncio.sleep(10)
            return "không bao giờ tới"
        except asyncio.CancelledError:
            bg_cancelled = True
            raise

    # Giữ chat 200 bận để tin kế tiếp có media đi vào nhánh _bg_ingest
    hold_200 = asyncio.Event()

    async def hold_answer(text, meta, progress):
        await hold_200.wait()
        return {"text": "xong"}

    bot2 = TelegramBot("tok", "200", answer_fn=hold_answer)
    await bot2._dispatch(client, "200", "tin 1", {"chat_id": "200"})
    await asyncio.sleep(0.02)
    await bot2._dispatch(client, "200", "", {"chat_id": "200", "_ingest_fn": stuck_ingest})
    await asyncio.sleep(0.02)
    check("GĐ1.1: có task _ingest_tasks khi chat đang bận", bool(bot2._ingest_tasks.get("200")))
    await bot2._dispatch(client, "200", "/stop", {"chat_id": "200"})
    await asyncio.sleep(0.05)
    check("GĐ1.1: /stop huỷ ngay cả tiến trình tải media đang chạy", bg_cancelled is True)

    # Kiểm chứng chế độ giau_trang_thai=True (chatbot khách hàng) hoàn toàn không bị ảnh hưởng
    client_khach = _FakeClient()

    async def fast_ingest():
        await asyncio.sleep(0.02)
        return "Khách gửi ảnh"

    async def khach_answer(text, meta, progress):
        await progress("⚙ Đang gọi: pos_product")
        await progress("✍ Đang gõ nháp...")
        return {"text": "Dạ shop nhận được ảnh rồi ạ."}

    bot_khach = TelegramBot("tok", "", answer_fn=khach_answer, giau_trang_thai=True)
    await bot_khach._handle_turn(client_khach, "999", "", {"chat_id": "999", "_ingest_fn": fast_ingest})
    check("GĐ1.1 & 1.2 (giau_trang_thai=True): chỉ gửi đúng 1 tin trả lời, không tin trạng thái",
          len(client_khach.goi("sendMessage")) == 1, client_khach.goi("sendMessage"))
    check("GĐ1.1 & 1.2 (giau_trang_thai=True): không gọi editMessageText",
          not client_khach.goi("editMessageText"))
    check("GĐ1.1 & 1.2 (giau_trang_thai=True): vẫn gửi sendChatAction typing",
          len(client_khach.goi("sendChatAction")) >= 1)

    # 1.2: Kiểm chứng cập nhật nháp trực tiếp (streaming preview) và thu gọn về dòng vết công cụ
    client_preview = _FakeClient()

    async def stream_answer(text, meta, progress):
        # Đợi nhẹ hoặc lùi mốc throttle thông qua progress đầu tiên (last_edit khởi tạo = 0.0 nên lần gọi đầu luôn qua)
        await progress(main._tg_nhap_preview("Xin chào, đây là nội dung đang stream trực tiếp"))
        await progress("⚙ Đang gọi: Read")
        return {"text": "Xin chào, đây là nội dung hoàn chỉnh."}

    bot_prev = TelegramBot("tok", "100", answer_fn=stream_answer)
    await bot_prev._handle_turn(client_preview, "100", "hỏi", {"chat_id": "100"})
    edits = [e.get("text") or "" for e in client_preview.goi("editMessageText")]
    check("GĐ1.2: bản nháp '✍ <preview>…' xuất hiện trên tin trạng thái khi đang stream",
          any(t.startswith("✍ Xin chào, đây là nội dung đang stream") for t in edits), edits)
    check("GĐ1.2: khi kết thúc lượt, tin trạng thái thu gọn về dòng vết công cụ '⚙ Read · Xs'",
          bool(edits) and edits[-1].startswith("⚙ Read · "), edits)


asyncio.run(_test_stage1_nonblocking_and_preview())


# 1.3: Watchdog chống treo thống nhất (_consume_engine_stream) cho cả 5 nhánh engine
async def _test_stage1_watchdog():
    closed_flags = []

    async def gen_hang_first():
        try:
            yield {"type": "session", "warm": True}
            await asyncio.sleep(5.0)
            yield {"type": "final", "content": "muộn"}
        finally:
            closed_flags.append("first_closed")

    caught_first = None
    try:
        async for _ in main._consume_engine_stream(gen_hang_first(), first_timeout_s=0.08, idle_timeout_s=0.5):
            pass
    except main._EngineStreamTimeout as exc:
        caught_first = exc.kind

    check("GĐ1.3: _consume_engine_stream bắt đúng timeout 'first_output' (kể cả sau sự kiện session)",
          caught_first == "first_output", caught_first)
    check("GĐ1.3: _consume_engine_stream đóng generator (aclose) khi timeout",
          "first_closed" in closed_flags, closed_flags)

    async def gen_hang_idle():
        try:
            yield {"type": "text", "content": "Đoạn đầu "}
            await asyncio.sleep(5.0)
            yield {"type": "final", "content": "Đoạn cuối"}
        finally:
            closed_flags.append("idle_closed")

    caught_idle = None
    collected = []
    try:
        async for ev in main._consume_engine_stream(gen_hang_idle(), first_timeout_s=0.5, idle_timeout_s=0.08):
            collected.append(ev)
    except main._EngineStreamTimeout as exc:
        caught_idle = exc.kind

    check("GĐ1.3: _consume_engine_stream bắt đúng timeout 'idle' khi treo giữa chừng",
          caught_idle == "idle" and len(collected) == 1, (caught_idle, collected))
    check("GĐ1.3: generator bị treo giữa chừng cũng được aclose() sạch sẽ",
          "idle_closed" in closed_flags, closed_flags)


asyncio.run(_test_stage1_watchdog())


# 1.4: Pre-populate OWNER_KEYS cho _tg_prewarm ngay khi khởi động
def _test_stage1_prewarm_owner_keys():
    old_map = dict(main._TG_SID_MAP)
    old_bot = main._TG_BOT
    old_start = TelegramBot.start
    prewarmed = []
    try:
        TelegramBot.start = lambda self: None
        s = main.cfgmod.read_settings()
        s["telegram"] = {"enabled": True, "token": "123:FAKE", "chat_id": "777888"}
        main.cfgmod.write_settings(s)
        main._TG_SID_MAP["777888"] = "sid-owner-777888"
        warm_pool.OWNER_KEYS.discard("sid-owner-777888")

        orig_prewarm = warm_pool.POOL.prewarm
        warm_pool.POOL.prewarm = lambda sid: prewarmed.append(sid)
        try:
            ok = main.restart_telegram()
            check("GĐ1.4: restart_telegram() nạp sẵn sid của chủ vào warm_pool.OWNER_KEYS",
                  ok is True and "sid-owner-777888" in warm_pool.OWNER_KEYS)
            main._TG_BOT.prewarm_fn("777888")
            check("GĐ1.4: _tg_prewarm gọi POOL.prewarm ngay từ tin nhắn đầu tiên sau khi khởi động",
                  prewarmed == ["sid-owner-777888"], prewarmed)
        finally:
            warm_pool.POOL.prewarm = orig_prewarm
    finally:
        TelegramBot.start = old_start
        main._TG_SID_MAP.clear()
        main._TG_SID_MAP.update(old_map)
        main._TG_BOT = old_bot


_test_stage1_prewarm_owner_keys()


# ============================================================
# GIAI ĐOẠN 2: THÔNG MINH & NGỮ CẢNH
# ============================================================

# 2.1: Truyền đúng turn_mode (_muc_quyen_luot_chat) cho tất cả nhánh CLI trong _tg_answer_engine
async def _test_stage2_turn_mode_and_retry():
    plan_text = lenh_he_thong.khoi_ke_hoach() + "Kiểm tra tồn kho cuối tháng"
    check("GĐ2.1: _muc_quyen_luot_chat nhận diện khối /plan là 'suggest'",
          main._muc_quyen_luot_chat(None, plan_text) == "suggest")

    recorded_modes = {}
    os.environ["JAVIS_TG_FIRST_OUTPUT_TIMEOUT_S"] = "0.08"
    os.environ["JAVIS_TG_IDLE_TIMEOUT_S"] = "0.5"

    # Nhánh Grok CLI: thử cả mode="suggest" lẫn tự thử lại 1 lần khi treo first_output
    grok_calls = 0

    class _FakeGrok:
        def __init__(self, **kw):
            self.cwd = kw.get("cwd")
            self.model = kw.get("model")
            self.instructions = kw.get("instructions")
            self.mode = "full"
            self.session_id = "g-sess"

        def is_available(self):
            return True

        async def query(self, prompt):
            nonlocal grok_calls
            grok_calls += 1
            if grok_calls == 1:
                await asyncio.sleep(1.0)
            yield {"type": "text", "content": "Kế hoạch Grok"}
            yield {"type": "final", "content": "Kế hoạch Grok hoàn tất"}

    # Nhánh Antigravity CLI
    class _FakeAgy:
        def __init__(self, **kw):
            self.cwd = kw.get("cwd")
            self.model = kw.get("model")
            self.instructions = kw.get("instructions")
            self.mode = "full"
            self.session_id = "a-sess"

        def is_available(self):
            return True

        async def query(self, prompt):
            yield {"type": "final", "content": "Kế hoạch Antigravity"}

    # Nhánh Codex CLI
    class _FakeCodex:
        def __init__(self, **kw):
            self.cwd = kw.get("cwd")
            self.model = kw.get("model")
            self.instructions = kw.get("instructions")
            self.extra_config = []
            self.session_id = "c-sess"

        def is_available(self):
            return True

        async def query(self, prompt):
            yield {"type": "session", "warm": True}
            yield {"type": "final", "content": "Kế hoạch Codex"}

    # Nhánh Claude CLI
    class _FakeClaude:
        def __init__(self):
            self.cwd = main._brain_root("brain")
            self.system_prompt = ""
            self.model = "sonnet"
            self.mode = "full"
            self.session_id = "cl-sess"
            self.tag = "telegram:1"

    orig_grok_hub = main._apply_grok_hub
    orig_agy_hub = main._apply_antigravity_hub
    orig_codex_hub = main._apply_codex_hub
    orig_mcp = main._apply_mcp
    orig_cold = main.claude_warm.cold_query
    try:
        main._apply_grok_hub = lambda cli, root=None, mode="full": recorded_modes.setdefault("grok", mode)
        main._apply_antigravity_hub = lambda cli, root=None, mode="full", **kw: recorded_modes.setdefault("agy", mode)
        main._apply_codex_hub = lambda cli, root=None, mode="full": recorded_modes.setdefault("codex", mode)
        main._apply_mcp = lambda cli, mode="full", brain=None: recorded_modes.setdefault("claude", mode)

        async def fake_cold_query(cli, prompt):
            yield {"type": "final", "content": "Kế hoạch Claude"}

        main.claude_warm.cold_query = fake_cold_query

        sess = {"grok": _FakeGrok(), "antigravity": _FakeAgy(), "codex": _FakeCodex(),
                "cli": _FakeClaude(), "or": None, "sent": set()}
        r_grok = await main._tg_answer_engine(
            plan_text, {}, None, chat_id="1", sess=sess, brain="brain", mcfg={},
            prov="grok-cli", kind="cli", api_key="", api_model="grok-3")
        check("GĐ1.3 & 2.1 (Grok): tự thử lại khi treo first_output và truyền mode='suggest' cho /plan",
              isinstance(r_grok, dict) and "Kế hoạch Grok" in r_grok["text"]
              and grok_calls == 2 and recorded_modes.get("grok") == "suggest" and sess["grok"].mode == "suggest",
              (r_grok, grok_calls, recorded_modes.get("grok"), sess["grok"].mode))

        r_agy = await main._tg_answer_engine(
            plan_text, {}, None, chat_id="1", sess=sess, brain="brain", mcfg={},
            prov="antigravity-cli", kind="cli", api_key="", api_model="gemini-2.5-pro")
        check("GĐ2.1 (Antigravity): truyền mode='suggest' cho /plan",
              isinstance(r_agy, dict) and recorded_modes.get("agy") == "suggest" and sess["antigravity"].mode == "suggest",
              (recorded_modes.get("agy"), sess["antigravity"].mode))

        r_codex = await main._tg_answer_engine(
            plan_text, {}, None, chat_id="1", sess=sess, brain="brain", mcfg={},
            prov="openai-oauth", kind="oauth", api_key="", api_model="gpt-5.4")
        check("GĐ2.1 (Codex): truyền mode='suggest' cho /plan",
              isinstance(r_codex, dict) and recorded_modes.get("codex") == "suggest",
              recorded_modes.get("codex"))

        r_claude = await main._tg_answer_engine(
            plan_text, {}, None, chat_id="1", sess=sess, brain="brain", mcfg={},
            prov="anthropic-cli", kind="cli", api_key="", api_model="sonnet")
        check("GĐ2.1 (Claude CLI): truyền mode='suggest' cho /plan",
              isinstance(r_claude, dict) and recorded_modes.get("claude") == "suggest" and sess["cli"].mode == "suggest",
              (recorded_modes.get("claude"), sess["cli"].mode))
    finally:
        main._apply_grok_hub = orig_grok_hub
        main._apply_antigravity_hub = orig_agy_hub
        main._apply_codex_hub = orig_codex_hub
        main._apply_mcp = orig_mcp
        main.claude_warm.cold_query = orig_cold
        os.environ.pop("JAVIS_TG_FIRST_OUTPUT_TIMEOUT_S", None)
        os.environ.pop("JAVIS_TG_IDLE_TIMEOUT_S", None)


asyncio.run(_test_stage2_turn_mode_and_retry())


# 2.2: _tg_effort_adaptive 2 chiều (tự hạ xuống low cho câu ngắn & tự nâng lên high cho /plan, phân tích sâu)
os.environ.pop("JAVIS_TG_ADAPTIVE_EFFORT", None)
check("GĐ2.2: câu ngắn xã giao vẫn hạ từ high -> low",
      main._tg_effort_adaptive("Chào em", "high") == "low")
check("GĐ2.2: lệnh /plan tự nâng từ low -> high",
      main._tg_effort_adaptive("/plan thiết kế lại luồng đơn hàng", "low") == "high")
check("GĐ2.2: khối kế hoạch (la_luot_ke_hoach) tự nâng từ medium -> high",
      main._tg_effort_adaptive(lenh_he_thong.khoi_ke_hoach() + "kiểm tra kho", "medium") == "high")
check("GĐ2.2: từ khoá phân tích sâu ('phân tích nguyên nhân', 'tối ưu', 'kiến trúc') nâng low -> high",
      main._tg_effort_adaptive("Hãy phân tích nguyên nhân lỗi và tối ưu kiến trúc hệ thống", "low") == "high")
check("GĐ2.2: câu hỏi dài >400 ký tự nhiều dòng có hành động nâng medium -> high",
      main._tg_effort_adaptive("Hãy kiểm tra và báo cáo:\n" + ("chi tiết từng hạng mục doanh thu " * 15), "medium") == "high")
check("GĐ2.2: khi đang ở xhigh thì không hạ xuống high cho /plan",
      main._tg_effort_adaptive("/plan tối ưu hệ thống", "xhigh") is None)

# F1: >30 mau prompt tieng Viet thuc te (xa giao, du lieu song, quote, sau tool, phan tich sau)
_F1_SAMPLES = [
    ("Chào bạn", "high", {}, False, "low"),
    ("ok em", "medium", {}, False, "low"),
    ("cảm ơn nhé", "xhigh", {}, False, "low"),
    ("ngủ ngon", "high", {}, False, "low"),
    ("hi Javis", "medium", {}, False, "low"),
    ("ừ đúng rồi", "high", {}, False, "low"),
    ("doanh thu hôm nay bao nhiêu", "high", {}, False, None),
    ("doanh thu hôm nay bao nhiêu", "low", {}, False, "medium"),
    ("kiểm tra đơn hàng shopee hôm qua", "high", {}, False, None),
    ("kiểm tra tồn kho mã A12", "low", {}, False, "medium"),
    ("báo cáo tuần này thế nào", "high", {}, False, None),
    ("check inbox xem có ai nhắn không", "high", {}, False, None),
    ("giá vàng hôm nay", "low", {}, False, "medium"),
    ("thời tiết Hà Nội chiều nay", "high", {}, False, None),
    ("lịch hẹn hôm nay có gì", "high", {}, False, None),
    ("xem lại giúp anh", "high", {"reply_to_text": "Báo cáo lỗi webhook 502 lúc 8h"}, False, None),
    ("giải thích rõ hơn?", "low", {"reply_to_text": "P95 tăng do cold start"}, False, "medium"),
    ("sao vậy?", "high", {"reply_to_message_id": 99}, False, None),
    ("còn hôm qua?", "high", {}, True, None),
    ("chi tiết hơn nữa", "low", {}, True, "medium"),
    ("làm tiếp đi", "medium", {}, True, None),
    ("tóm tắt file này", "high", {"has_attachments": True}, False, None),
    ("đọc hợp đồng đính kèm", "low", {"has_attachments": True}, False, "medium"),
    ("kiểm tra tin này đúng chưa", "high", {"forwarded_from": "Kế toán"}, False, None),
    ("/plan thiết kế lại luồng đối soát đơn hoàn cuối tháng", "low", {}, False, "high"),
    ("phân tích nguyên nhân vì sao bot bị timeout buổi tối", "medium", {}, False, "high"),
    ("tối ưu kiến trúc hàng đợi webhook cho nhiều nhóm chat", "low", {}, False, "high"),
    ("so sánh chi tiết ưu nhược điểm hai phương án lưu phiên", "medium", {}, False, "high"),
    ("rà soát lỗi mất tin khi mất mạng trên kênh Telegram", "low", {}, False, "high"),
    ("chiến lược mở rộng bộ nhớ wiki cho 5 brain cửa hàng", "medium", {}, False, "high"),
    (
        "Hãy kiểm tra và tổng hợp toàn bộ đơn hàng lỗi trong tháng này:\n" + ("phân loại theo kênh bán " * 18),
        "medium",
        {},
        False,
        "high",
    ),
]
_f1_bad = []
for _idx, (_ptxt, _prsn, _pmeta, _ptools, _pexp) in enumerate(_F1_SAMPLES, 1):
    _pgot = main._tg_effort_adaptive(_ptxt, _prsn, meta=_pmeta, prev_had_tools=_ptools)
    if _pgot != _pexp:
        _f1_bad.append((_idx, _ptxt[:40], _prsn, _pexp, _pgot))
check(f"F1: {len(_F1_SAMPLES)} mau cau hoi tieng Viet thuc te dieu chinh effort chuan", not _f1_bad, _f1_bad)

# 2.3: Tóm tắt bản đồ trạng thái Javis toàn cục trong channel_context
_glob = main._tg_global_javis_summary("brain")
_blk = channel_context.build_channel_block("telegram", {"chat_id": "123"}, telegram_running=True,
                                           port=8765, brain_root=main._brain_root("brain"), global_summary=_glob)
check("GĐ2.3: _tg_global_javis_summary sinh tóm tắt gọn (<=5 dòng) có thông tin brain và việc nền",
      "Brain đang mở" in _glob and "Việc nền toàn cục" in _glob and len(_glob.splitlines()) <= 5, _glob)
check("GĐ2.3: channel_context.build_channel_block gắn mục Bản đồ trạng thái Javis toàn cục cho Telegram",
      "## Bản đồ trạng thái Javis toàn cục" in _blk and _glob in _blk)


# ============================================================
# GIAI ĐOẠN 3: ĐIỀU KHIỂN TOÀN BỘ JAVIS TỪ TELEGRAM
# ============================================================

async def _test_stage3_commands_and_callbacks():
    base = Path(os.environ["BRAINS_DIR"])
    b_alpha = base / "AlphaShop"
    b_alpha.mkdir(exist_ok=True)
    wf_dir = b_alpha / "workflows"
    wf_dir.mkdir(exist_ok=True)
    (wf_dir / "chot-so-cuoi-ngay.md").write_text(
        "---\nname: Chốt sổ cuối ngày\nstatus: active\n---\nBước 1: Kiểm tra doanh thu.\n", encoding="utf-8"
    )
    sk_dir = b_alpha / "skills" / " viet-bai "
    sk_dir = b_alpha / "skills" / "viet-bai"
    sk_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text("---\nname: Viết bài\ndescription: Viết bài chuẩn SEO\n---\nNội dung skill", encoding="utf-8")

    main._tg_set_brain("555", str(b_alpha))

    # 3.1: /tasks, /tasks all và nút bấm inline (tk:approve, tk:cancel, tk:orch_on)
    tid = main.tasks_feature.enqueue(
        str(b_alpha), "Gửi báo cáo doanh thu", "Gửi báo cáo ra ngoài",
        route="auto", capability="external-write", execution_mode="suggest", chat_id="555"
    )
    # Đưa task vào trạng thái blocked vì thiếu quyền (capability) để test nút Cho phép & Chạy tiếp
    main.tasks_feature.store.claim(tid, "w-test", 60)
    main.tasks_feature.store.block(tid, "w-test", "capability", "Cần quyền thực thi")
    main.tasks_feature.store.set_orchestration(main.tasks_feature._ensure(str(b_alpha)), "off")

    res_tasks = await main._tg_command("tasks", "", chat="555")
    kb_tasks = (res_tasks.get("reply_markup") or {}).get("inline_keyboard") or []
    cb_list = [btn["callback_data"] for row in kb_tasks for btn in row]
    check("GĐ3.1: /tasks trả về bàn phím inline có nút tk:approve, tk:cancel, tk:orch_on",
          f"tk:approve:{tid}" in cb_list and f"tk:cancel:{tid}" in cb_list and "tk:orch_on" in cb_list,
          cb_list)

    res_all = await main._tg_command("tasks", "all", chat="555")
    check("GĐ3.1: /tasks all hiển thị tổng quan việc nền trên toàn bộ các brain",
          "toàn bộ các brain" in (res_all.get("reply") or "") and "Gửi báo cáo doanh thu" in (res_all.get("reply") or ""),
          res_all)

    cb_approve = await main._tg_callback(f"tk:approve:{tid}", chat="555")
    t_after = main.tasks_feature.store.get_task(tid)
    check("GĐ3.1: bấm nút tk:approve cấp quyền full và chuyển việc sang ready",
          t_after.get("execution_mode") == "full" and t_after.get("status") == "ready"
          and "Đã cấp quyền" in (cb_approve.get("alert") or ""), t_after)

    cb_cancel = await main._tg_callback(f"tk:cancel:{tid}", chat="555")
    t_cancelled = main.tasks_feature.store.get_task(tid)
    check("GĐ3.1: bấm nút tk:cancel huỷ việc ngay từ Telegram",
          t_cancelled.get("status") == "cancelled" and "Đã huỷ" in (cb_cancel.get("alert") or ""), t_cancelled)

    # 3.2: /workflows kèm nút chạy ngay và /workflows <slug> [ghi chú]
    res_wfs = await main._tg_command("workflows", "", chat="555")
    kb_wfs = (res_wfs.get("reply_markup") or {}).get("inline_keyboard") or []
    wf_cbs = [btn["callback_data"] for row in kb_wfs for btn in row]
    check("GĐ3.2: /workflows hiển thị nút bấm inline wf:chot-so-cuoi-ngay",
          "wf:chot-so-cuoi-ngay" in wf_cbs, wf_cbs)

    res_wf_run = await main._tg_command("workflows", "chot-so-cuoi-ngay kiểm tra kỹ ca tối", chat="555")
    check("GĐ3.2: /workflows <slug> <ghi chú> xếp hàng chạy ngay workflow và trả mã việc",
          "Đã kích hoạt workflow" in (res_wf_run.get("reply") or ""), res_wf_run)

    cb_wf = await main._tg_callback("wf:chot-so-cuoi-ngay", chat="555")
    check("GĐ3.2: bấm nút wf:<slug> kích hoạt workflow ngay",
          "Đã kích hoạt workflow" in (cb_wf.get("text") or ""), cb_wf)

    # 3.3: /tabs và mở rộng chat_transfer (create_and_send / create_if_missing + kèm tab ID khi báo về)
    st = main.get_store()
    tab_sid = st.create_session(brain=str(b_alpha), title="Báo cáo Thuế Q4", engine="openai-oauth", model="gpt-5.4")
    res_tabs = await main._tg_command("tabs", "", chat="555")
    check("GĐ3.3: /tabs liệt kê đúng tab đang mở kèm ID, trạng thái và model",
          "Báo cáo Thuế Q4" in (res_tabs.get("reply") or "") and tab_sid[:12] in (res_tabs.get("reply") or ""),
          res_tabs)

    # Kiểm thử chat_transfer tạo tab mới khi chưa có (create_and_send & create_if_missing)
    CT.FILE = Path(os.environ["JAVIS_STATE_DIR"]) / "transfers-toiuu.json"
    transfer_reports = []
    runtime = ChatRuntime()
    main._CHAT_RUNTIME = runtime

    async def fake_notify(chat, text, **kw):
        transfer_reports.append((chat, text, kw))
        return True, ""

    async def fake_chay_socket(ws):
        data = json.loads(await ws.receive_text())
        sid_ws = data.get("session_id")
        st.append_message(sid_ws, "user", data.get("message") or "")
        st.append_message(sid_ws, "assistant", "Đã xử lý xong trên tab mới!")
        await ws.send_text(json.dumps({"type": "done", "session_id": sid_ws}))

    CB.gan(fake_chay_socket, lambda: runtime)
    CT.gan(lambda: base, main._brain_keys, fake_notify)

    tok_ld = LD.bat_dau("555", str(b_alpha), user_text="Chuyển việc sang tab mới")
    try:
        raw_ct = await CT.call({
            "op": "create_and_send",
            "brain": "AlphaShop",
            "title": "Tab Phân Tích Mới",
            "message": "Làm báo cáo tuần",
            "source_chat": "telegram:555",
            "return_result": True,
        }, str(b_alpha), "full")
        d_ct = json.loads(raw_ct)
        check("GĐ3.3: chat_transfer op='create_and_send' tự tạo tab mới và gửi tin",
              d_ct.get("ok") is True and d_ct.get("created_tab") is True and d_ct.get("title") == "Tab Phân Tích Mới",
              d_ct)
        await asyncio.sleep(1.2)
        check("GĐ3.3: thông báo kết quả gửi về Telegram có kèm '(tab <id>)'",
              any(f"(tab {d_ct['id']})" in txt for _, txt, _ in transfer_reports), transfer_reports)
    finally:
        LD.ket_thuc(tok_ld)

    # 3.4: /loops (/schedule) và nút bật/tắt/chạy ngay cho loop & reminder
    main.loop_feature.save_loop(str(b_alpha), {
        "slug": "kiem-kho-sang", "name": "Kiểm kho sáng", "enabled": True,
        "goal": "custom", "mode": "suggest", "interval_min": 60,
        "workspace": "vault", "tools_profile": "vault-safe", "quiet_hours": "",
        "max_runs_per_day": 0, "owner_chat": "555", "notify": True, "body": "Kiểm kho",
    })
    rem = main.reminders_feature._create(
        str(b_alpha), "Nhắc kiểm tra đơn hoàn", delay_min=30, chat_id="555",
        mode="notify", label="Đơn hoàn", allow_no_channel=True
    )
    res_loops = await main._tg_command("loops", "", chat="555")
    kb_loops = (res_loops.get("reply_markup") or {}).get("inline_keyboard") or []
    loop_cbs = [btn["callback_data"] for row in kb_loops for btn in row]
    check("GĐ3.4: /loops liệt kê cả vòng lặp và lịch nhắc kèm nút bật/tắt/chạy ngay",
          "Kiểm kho sáng" in (res_loops.get("reply") or "")
          and "Đơn hoàn" in (res_loops.get("reply") or "")
          and "lp:toggle:kiem-kho-sang" in loop_cbs
          and f"rm:pause:{rem['id']}" in loop_cbs, (res_loops.get("reply"), loop_cbs))

    cb_lp_toggle = await main._tg_callback("lp:toggle:kiem-kho-sang", chat="555")
    lp_after = main.loop_feature.get_loop(str(b_alpha), "kiem-kho-sang")
    check("GĐ3.4: bấm nút lp:toggle tắt/bật vòng lặp ngay từ Telegram",
          lp_after.get("enabled") is False and "Đã tắt" in (cb_lp_toggle.get("alert") or ""), lp_after)

    cb_rm_pause = await main._tg_callback(f"rm:pause:{rem['id']}", chat="555")
    rems_after = main.reminders_feature.live_views(str(b_alpha))
    rm_after = next((r for r in rems_after if r["id"] == rem["id"]), {})
    check("GĐ3.4: bấm nút rm:pause tạm dừng lịch nhắc ngay từ Telegram",
          rm_after.get("status") == "paused" and "tạm dừng" in (cb_rm_pause.get("alert") or "").lower(), rm_after)

    # 3.5 & 3.6: /doctor và gỡ giới hạn cũ của /<skill> trên mọi engine (kể cả openrouter)
    res_doc = await main._tg_command("doctor", "", chat="555")
    doc_txt = res_doc.get("reply") or ""
    check("GĐ3.6: /doctor trả về đầy đủ 4 hạng mục chẩn đoán sức khoẻ",
          all(k in doc_txt for k in ("1. Kênh Telegram:", "2. Kết nối MCP:", "3. Bộ não:", "4. Việc nền:")),
          doc_txt)

    s = main.cfgmod.read_settings()
    s["model"]["engine"] = "openrouter"
    main.cfgmod.write_settings(s)
    res_skill = await main._tg_command("viet-bai", "viết bài giới thiệu sản phẩm mới", chat="555")
    check("GĐ3.5: /<skill> hoạt động trên cả OpenRouter và mọi engine, không còn chặn đòi Claude CLI",
          "ask" in res_skill and res_skill["ask"].startswith("[SKILL: viet-bai\n"), res_skill)


asyncio.run(_test_stage3_commands_and_callbacks())

print("\nAll green." if not _fails else f"\n{len(_fails)} FAIL: {_fails}")
sys.exit(1 if _fails else 0)
