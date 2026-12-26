"""HDMI 相机自动识别失败时必须转人工确认，不能直接判失败。"""
import pytest

from backend.config import Config
from backend.models.test_case import TestStep
from backend.services import hdmi_camera_service
from backend.services.config_service import ConfigService
from backend.services.test_executor import TestExecutor


def _hdmi_step(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(hdmi_camera_service, "load_config", lambda: {
        "screen": {"rtsp": "rtsp://192.0.2.10/live", "timeout_seconds": 1}
    })
    monkeypatch.setattr(hdmi_camera_service, "camera_host",
                        lambda rtsp: "192.0.2.10")
    cs = ConfigService()
    steps = cs.build_test_steps("se13_interface_test", "SE13", {"params": {}})
    return next(s for s in steps if s.name == "hdmi_camera_check")


def test_camera_unreachable_returns_manual_confirm(monkeypatch, tmp_path):
    step = _hdmi_step(monkeypatch, tmp_path)
    monkeypatch.setattr(hdmi_camera_service, "probe_camera",
                        lambda rtsp, attempts=5: False)

    ctx = {"test_id": "t", "params": {}}
    result = step.execute(ctx)

    assert result["_manual_confirm"] is True
    assert "ping 5 次不可达" in result["message"]
    assert result["timeout"] == 900
    assert "ping 5 次不可达" in ctx["_step_details"]["hdmi_camera_check"]


def test_auto_detect_timeout_returns_manual_confirm(monkeypatch, tmp_path):
    step = _hdmi_step(monkeypatch, tmp_path)
    monkeypatch.setattr(hdmi_camera_service, "probe_camera",
                        lambda rtsp, attempts=5: True)
    monkeypatch.setattr(hdmi_camera_service, "check_once", lambda: {
        "pass": False, "max": 8, "bright_ratio": 0.01
    })
    monkeypatch.setattr(hdmi_camera_service, "wait_for_screen",
                        lambda **kw: {
                            "pass": False, "attempts": 10,
                            "reason": "max_attempts", "max": 8,
                            "bright_ratio": 0.01,
                        })

    result = step.execute({"test_id": "t", "params": {}})

    assert result["_manual_confirm"] is True
    assert "连续检测次数已达上限" in result["message"]
    assert "未检测到画面" in result["message"]


def test_camera_ok_still_auto_passes(monkeypatch, tmp_path):
    step = _hdmi_step(monkeypatch, tmp_path)
    monkeypatch.setattr(hdmi_camera_service, "probe_camera",
                        lambda rtsp, attempts=5: True)
    monkeypatch.setattr(hdmi_camera_service, "check_once", lambda: {
        "pass": True, "max": 200, "bright_ratio": 0.8
    })

    assert step.execute({"test_id": "t", "params": {}}) is True


def test_interface_loop_skips_without_waiting_manual(monkeypatch, tmp_path):
    """无人值守接口循环不能弹人工确认等 900 秒，也不应探测相机。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)

    def _boom(*a, **kw):
        raise AssertionError("interface_loop 不应探测相机")

    monkeypatch.setattr(hdmi_camera_service, "probe_camera", _boom)
    monkeypatch.setattr(hdmi_camera_service, "check_once", _boom)
    monkeypatch.setattr(hdmi_camera_service, "wait_for_screen", _boom)
    cs = ConfigService()
    steps = cs.build_test_steps(
        "se13_interface_test", "SE13",
        {"params": {"source": "interface_loop"}})
    step = next(s for s in steps if s.name == "hdmi_camera_check")

    ctx = {"test_id": "t", "params": {"source": "interface_loop"}}
    result = step.execute(ctx)

    assert isinstance(result, dict) and result.get("_skip") is True
    assert "接口循环" in result.get("message", "")


@pytest.mark.asyncio
async def test_executor_turns_manual_confirm_into_interaction(mocker):
    ex = TestExecutor(max_workers=1)
    seen = {}

    async def fake_interaction(test_id, step_name, message, dialog_type, timeout):
        seen.update(step_name=step_name, message=message, timeout=timeout)
        return {"action": "cancel", "value": None}

    ex._request_interaction = fake_interaction
    step = TestStep(
        "hdmi_camera_check", "HDMI相机检查",
        lambda ctx: {"_manual_confirm": True,
                     "message": "请人工确认屏幕", "timeout": 42},
        timeout=60, required=True,
    )

    await ex.run("t-manual", [step], {})

    assert ex.get_status("t-manual")["status"] == "failed"
    assert seen == {"step_name": "hdmi_camera_check",
                    "message": "请人工确认屏幕", "timeout": 42}
    ex.shutdown()


@pytest.mark.asyncio
async def test_executor_unknown_action_is_not_pass(mocker):
    ex = TestExecutor(max_workers=1)

    async def fake_interaction(test_id, step_name, message, dialog_type, timeout):
        return {"action": "weird", "value": None}

    ex._request_interaction = fake_interaction
    step = TestStep(
        "rtc_cell_check", "RTC电池", lambda ctx: True, timeout=5, required=False,
        interaction={"message": "请确认 RTC", "dialog_type": "confirm",
                     "timeout": 5},
    )

    await ex.run("t-unknown", [step], {})

    status = ex.get_status("t-unknown")
    assert status["status"] == "failed"
    assert "未知交互响应" in status["results"][0]["message"]
    ex.shutdown()
