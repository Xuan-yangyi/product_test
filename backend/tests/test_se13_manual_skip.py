"""人工交互的 SKIP / 超时语义回归测试。

PM 决策（2026-12-26）：
- 只有 confirm 记 PASS；
- skip 记 SKIP（可见，不计 passed，也不判整机失败）；
- cancel / 空 / 未知 action / 超时一律 FAIL；
- 人工兜底等待时间取 min(900, step.timeout)；
- SE13/SM13 接口循环无人值守都实际执行 HDMI 相机检查。
"""
import pytest

from backend.config import Config
from backend.models.test_case import TestStep
from backend.services import hdmi_camera_service
from backend.services.config_service import ConfigService
from backend.services.test_executor import TestExecutor


async def _run_one(ex, action, *, manual_confirm=False, timeout=5,
                   sentinel_timeout=900):
    seen = {}

    async def fake_interaction(test_id, step_name, message, dialog_type, itimeout):
        seen["timeout"] = itimeout
        return action

    ex._request_interaction = fake_interaction
    if manual_confirm:
        step = TestStep(
            "hdmi_camera_check", "HDMI相机检查",
            lambda ctx: {"_manual_confirm": True, "message": "请确认屏幕",
                         "timeout": sentinel_timeout},
            timeout=timeout, required=False,
        )
    else:
        step = TestStep(
            "led_check", "LED检查", lambda ctx: True,
            timeout=timeout, required=False,
            interaction={"message": "请确认 LED", "dialog_type": "confirm",
                         "timeout": 900},
        )
    await ex.run("t", [step], {})
    status = ex.get_status("t")
    return status, status["results"][0], seen


@pytest.mark.asyncio
async def test_interaction_confirm_records_pass():
    ex = TestExecutor(max_workers=1)
    status, entry, _ = await _run_one(ex, {"action": "confirm", "value": None})
    assert entry["result"] == "pass"
    assert status["status"] == "completed"
    ex.shutdown()


@pytest.mark.asyncio
async def test_interaction_skip_records_skip_not_pass():
    ex = TestExecutor(max_workers=1)
    status, entry, _ = await _run_one(ex, {"action": "skip", "value": None})
    assert entry["result"] == "skip"
    assert "跳过" in entry["message"]
    # 跳过不判整机失败，但必须能在结果里看到
    assert status["status"] == "completed"
    ex.shutdown()


@pytest.mark.asyncio
async def test_interaction_cancel_records_fail():
    ex = TestExecutor(max_workers=1)
    status, entry, _ = await _run_one(ex, {"action": "cancel", "value": None})
    assert entry["result"] == "fail"
    assert status["status"] == "failed"
    ex.shutdown()


@pytest.mark.asyncio
async def test_interaction_timeout_records_fail_with_reason():
    ex = TestExecutor(max_workers=1)
    status, entry, _ = await _run_one(
        ex, {"action": "cancel", "value": None, "_timeout": True})
    assert entry["result"] == "fail"
    assert "超时" in entry["message"]
    assert status["status"] == "failed"
    ex.shutdown()


@pytest.mark.asyncio
async def test_interaction_unknown_action_records_fail():
    ex = TestExecutor(max_workers=1)
    status, entry, _ = await _run_one(ex, {"action": "whatever", "value": None})
    assert entry["result"] == "fail"
    assert status["status"] == "failed"
    ex.shutdown()


@pytest.mark.asyncio
async def test_manual_confirm_skip_records_skip():
    ex = TestExecutor(max_workers=1)
    status, entry, _ = await _run_one(
        ex, {"action": "skip", "value": None}, manual_confirm=True)
    assert entry["result"] == "skip"
    assert status["status"] == "completed"
    ex.shutdown()


@pytest.mark.asyncio
async def test_manual_confirm_wait_capped_by_step_timeout():
    ex = TestExecutor(max_workers=1)
    _, entry, seen = await _run_one(
        ex, {"action": "confirm", "value": None}, manual_confirm=True,
        timeout=5, sentinel_timeout=900)
    # PM 决策：等待时间不能超过步骤超时（900s 是上限，不是固定值）
    assert seen["timeout"] == 5
    assert entry["result"] == "pass"
    ex.shutdown()


def test_sm13_interface_loop_executes_hdmi_camera_check(monkeypatch, tmp_path):
    """SM13 接口循环无人值守也要实际 ping/抓帧，不弹人工确认。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    called = {"probe": 0, "check": 0}

    def _probe(rtsp, attempts=5):
        called["probe"] += 1
        return True

    def _check():
        called["check"] += 1
        return {"pass": True, "max": 200, "bright_ratio": 0.7}

    monkeypatch.setattr(hdmi_camera_service, "probe_camera", _probe)
    monkeypatch.setattr(hdmi_camera_service, "check_once", _check)

    cs = ConfigService()
    steps = cs.build_test_steps(
        "se13_interface_test", "SM13", {"params": {"source": "interface_loop"}})
    step = next(s for s in steps if s.name == "hdmi_camera_check")
    ctx = {"test_id": "t", "params": {"source": "interface_loop"}}

    result = step.execute(ctx)

    assert result is True
    assert called == {"probe": 1, "check": 1}
