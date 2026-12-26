"""整机 stop 时等待中的交互记 SKIP（不是 FAIL）；stop_reason 入历史库。"""
import asyncio
from datetime import datetime

import pytest

from backend.config import Config
from backend.models.test_case import TestStep
from backend.services.result_service import ResultService
from backend.services.test_executor import TestExecutor


@pytest.mark.asyncio
async def test_stop_during_manual_confirm_records_skip():
    ex = TestExecutor(max_workers=1)
    step = TestStep(
        "hdmi_camera_check", "HDMI自动识别",
        lambda ctx: {"_manual_confirm": True, "message": "请确认屏幕",
                     "timeout": 900},
        timeout=900, required=False,
    )
    task = asyncio.create_task(ex.run("t-stop", [step], {}))

    for _ in range(200):
        if ex._interaction_futures.get("t-stop"):
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("交互 future 未创建")

    ex.stop("t-stop")
    await asyncio.wait_for(task, timeout=5)

    status = ex.get_status("t-stop")
    entry = status["results"][0]
    assert entry["result"] == "skip"
    assert "测试已停止" in entry["message"]
    assert entry["notes"] == "测试已停止"
    assert status["status"] == "stopped"
    ex.shutdown()


@pytest.mark.asyncio
async def test_stop_during_static_interaction_records_skip():
    ex = TestExecutor(max_workers=1)
    step = TestStep(
        "led_check", "LED检查", lambda ctx: True, timeout=900, required=False,
        interaction={"message": "请确认 LED", "dialog_type": "confirm",
                     "timeout": 900},
    )
    task = asyncio.create_task(ex.run("t-stop2", [step], {}))

    for _ in range(200):
        if ex._interaction_futures.get("t-stop2"):
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("交互 future 未创建")

    ex.stop("t-stop2")
    await asyncio.wait_for(task, timeout=5)

    status = ex.get_status("t-stop2")
    entry = status["results"][0]
    assert entry["result"] == "skip"
    assert "测试已停止" in entry["message"]
    assert entry["notes"] == "测试已停止"
    assert status["status"] == "stopped"
    ex.shutdown()


def test_result_detail_includes_stop_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    svc = ResultService()
    now = datetime.now()

    svc.save_test_result({
        "test_id": "t-stop-reason",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "stopped",
        "created_at": now,
        "finished_at": now,
        "stop_reason": "timeout",
    })

    detail = svc.get_test_detail("t-stop-reason")
    assert detail["stop_reason"] == "timeout"


@pytest.mark.asyncio
async def test_stop_converts_failed_step_to_skip():
    """用户 stop 时，任意步骤（upload/monitor/run）的 False 都不能记 FAIL。"""
    import time as _time

    ex = TestExecutor(max_workers=1)

    def slow_fail(ctx):
        _time.sleep(0.3)
        return False

    step = TestStep("upload_aging_files", "Upload Aging Files", slow_fail,
                    timeout=5, required=True)
    ctx = {}
    task = asyncio.create_task(ex.run("t-up", [step], ctx))
    await asyncio.sleep(0.05)
    ctx["_stopped"] = True
    ex.stop("t-up")
    await asyncio.wait_for(task, timeout=5)

    status = ex.get_status("t-up")
    entry = status["results"][0]
    assert entry["result"] == "skip"
    assert "测试已停止" in entry["notes"]
    assert status["status"] == "stopped"
    ex.shutdown()


@pytest.mark.asyncio
async def test_stop_test_sets_context_stopped_flag(mocker):
    from backend.services.test_manager import TestManager

    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._tests = {"t": {"_context": {}, "serial_port": None}}
    tm._settle_identity_claim = mocker.Mock()
    tm.result_service = mocker.Mock()
    tm._release_test_lease = mocker.Mock()

    await tm.stop_test("t", "aborted")

    assert tm._tests["t"]["_context"].get("_stopped") is True
