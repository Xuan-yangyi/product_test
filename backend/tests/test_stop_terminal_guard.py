"""P1：已完成测试再点停止不能把 completed 覆盖成 stopped/aborted。"""
from datetime import datetime

import pytest

from backend.services.test_manager import TestManager


def _tm(mocker, task):
    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._tests = {"t1": task}
    tm._test_leases = {}
    tm._pending_interactions = {}
    tm._settle_identity_claim = mocker.Mock()
    tm._release_test_lease = mocker.Mock()
    tm.result_service = mocker.Mock()
    return tm


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["completed", "failed", "stopped",
                                    "interrupted"])
async def test_stop_noop_for_terminal_task(mocker, status):
    finished = datetime(2026, 12, 28, 10, 26, 33)
    task = {
        "status": status,
        "stop_reason": "",
        "finished_at": finished,
        "_context": {},
        "serial_port": None,
    }
    tm = _tm(mocker, task)

    await tm.stop_test("t1", reason="aborted")

    assert tm._tests["t1"]["status"] == status
    assert tm._tests["t1"]["stop_reason"] == ""
    assert tm._tests["t1"]["finished_at"] is finished
    tm.executor.stop.assert_not_called()
    tm.result_service.save_test_result.assert_not_called()
    tm._settle_identity_claim.assert_not_called()


@pytest.mark.asyncio
async def test_completed_stop_does_not_overwrite_pass_record(mocker):
    """复现接口循环 PASS → waiting_unplug 后点停止：记录保持 PASS/completed。"""
    task = {
        "test_id": "t-pass",
        "status": "completed",
        "passed": 1,
        "failed": 0,
        "stop_reason": "",
        "finished_at": datetime(2026, 12, 28, 10, 26, 33),
        "_context": {},
        "serial_port": None,
    }
    tm = _tm(mocker, task)
    tm._tests = {"t-pass": task}

    await tm.stop_test("t-pass", reason="aborted")

    assert task["status"] == "completed"
    assert task["passed"] == 1
    assert task["stop_reason"] == ""


@pytest.mark.asyncio
async def test_running_task_stop_still_works(mocker):
    task = {
        "status": "running",
        "stop_reason": "",
        "_context": {},
        "serial_port": None,
    }
    tm = _tm(mocker, task)
    tm.executor.get_status.return_value = {"status": "stopped", "results": []}

    await tm.stop_test("t1", reason="aborted")

    assert tm._tests["t1"]["status"] == "stopped"
    assert tm._tests["t1"]["stop_reason"] == "aborted"
    tm.executor.stop.assert_called_once_with("t1")
    tm.result_service.save_test_result.assert_called_once()


@pytest.mark.asyncio
async def test_stop_endpoint_returns_current_status_for_completed(mocker, client):
    from backend.main import app
    from backend.api.dependencies import get_test_manager

    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._tests = {"t-done": {"status": "completed", "stop_reason": "",
                            "finished_at": datetime(2026, 12, 28, 10, 26, 33),
                            "_context": {}, "serial_port": None}}
    tm._test_leases = {}
    tm._pending_interactions = {}
    tm._settle_identity_claim = mocker.Mock()
    tm._release_test_lease = mocker.Mock()
    tm.result_service = mocker.Mock()
    tm.get_test = lambda tid: tm._tests.get(tid)
    app.dependency_overrides[get_test_manager] = lambda: tm
    try:
        r = client.post("/api/v1/tests/t-done/stop?reason=aborted")
    finally:
        app.dependency_overrides.pop(get_test_manager, None)
    assert r.status_code == 200
    assert r.json()["status"] == "completed"
    assert tm._tests["t-done"]["status"] == "completed"
