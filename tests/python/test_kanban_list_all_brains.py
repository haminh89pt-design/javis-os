"""javis_task op=list scope=all: một lệnh đọc việc còn mở của MỌI brain, để bot Telegram theo dõi.

Trước đây op=list chỉ đọc brain hiện tại, nên hỏi bot Telegram "các brain đang chạy việc gì" thì
nó chỉ thấy một brain. Việc đã xong bị bỏ khỏi danh sách: nhiều brain cộng lại, phần lịch sử đó
che mất việc đang cần nhìn.
"""
from _paths import ROOT, SERVER  # noqa: E402,F401  - nạp server/ vào sys.path
import importlib.util
from pathlib import Path

from fastapi import FastAPI  # noqa: F401  - giữ cùng môi trường nạp với các test Kanban khác

import tasks as tasks_mod
from tasks import TasksDeps, TasksFeature


def _atomic(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


async def _workflow(*_args, **_kwargs):
    if False:
        yield {}


async def _report(*_args, **_kwargs):
    return True


def _feature(tmp_path):
    brains = [tmp_path / "Brain A", tmp_path / "Brain B", tmp_path / "Brain C"]
    for b in brains:
        b.mkdir()
    deps = TasksDeps(
        brain_root=lambda value: str(value),
        atomic_write_text=_atomic,
        execute_workflow=_workflow,
        workflows_dir=lambda b: Path(b) / "workflows",
        build_system_prompt=lambda b: "system",
        aux_model=lambda: None,
        safe_tools=["Read", "Write"],
        state_dir=tmp_path / "state",
        scheduler_brains=lambda: [str(b) for b in brains],
        report=_report,
    )
    return TasksFeature(deps), brains


def _plugin():
    spec = importlib.util.spec_from_file_location(
        "javis_task_plugin_list_all", ROOT / "system" / "plugins" / "javis-task" / "plugin.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_list_all_brains_shows_open_work_only(tmp_path, monkeypatch):
    feature, (a, b, c) = _feature(tmp_path)
    monkeypatch.setattr(tasks_mod, "current", lambda: feature)
    m = _plugin()

    store = feature.store
    store.enqueue(feature._ensure(str(a)), "Quét nhóm FB", "quét", capability="files", status="ready")
    tid = store.enqueue(feature._ensure(str(b)), "Báo cáo cũ", "cũ", capability="files", status="ready")
    store.claim(tid, "w")
    store.complete(tid, "w", "xong")
    store.enqueue(feature._ensure(str(b)), "Nhập hóa đơn", "nhập", capability="files", status="ready")

    views = feature.all_board_views()
    assert {Path(v["brain_root"]).name for v in views} == {"Brain A", "Brain B", "Brain C"}

    class Ctx:
        vault_root = str(c)

    out = m._liet_ke({"op": "list", "scope": "all"}, Ctx())
    assert "[Brain A]" in out and "Quét nhóm FB" in out
    assert "[Brain B]" in out and "Nhập hóa đơn" in out
    assert "Báo cáo cũ" not in out
    assert "[Brain C]" not in out
    # Mặc định vẫn chỉ đọc brain hiện tại.
    assert "Chưa có việc nào" in m._liet_ke({"op": "list"}, Ctx())
    store.close()


def test_list_all_brains_empty(tmp_path, monkeypatch):
    feature, (a, _b, _c) = _feature(tmp_path)
    monkeypatch.setattr(tasks_mod, "current", lambda: feature)
    m = _plugin()

    class Ctx:
        vault_root = str(a)

    assert "Không có việc nào" in m._liet_ke({"op": "list", "scope": "all"}, Ctx())
    feature.store.close()
