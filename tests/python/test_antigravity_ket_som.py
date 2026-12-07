"""agy's successful `result` event ends the turn without waiting for the process to exit."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import antigravity_cli as A  # noqa: E402


def test_success_result_ends_turn():
    ev = {"event": "result", "result": {"status": "SUCCESS", "response": "Chào bạn"}}
    assert A._is_success_result(ev)


def test_other_events_wait_for_eof():
    assert not A._is_success_result({"event": "result", "result": {"status": "ERROR"}})
    assert not A._is_success_result({"event": "result", "result": {}})
    assert not A._is_success_result({"event": "step_update", "step_update": {"state": "DONE"}})
    assert not A._is_success_result({"_raw": "SUCCESS"})
    assert not A._is_success_result("result")
