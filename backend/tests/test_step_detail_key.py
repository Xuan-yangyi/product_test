"""失败详情必须按当前步骤名写入 _step_details，不能挂到循环最后一个用例。"""
from backend.config import Config
from backend.engine.script_runner import ScriptRunner
from backend.services.config_service import ConfigService


def _fail_output(self, ssh, case_name, timeout=None):
    return {"result": "fail", "output": f"QA_FAIL_{case_name}: bad",
            "duration": 0.1}


def test_failure_detail_uses_current_case_key(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(ScriptRunner, "run_ssh", _fail_output)

    cs = ConfigService()
    steps = cs.build_test_steps(
        "se13_interface_test", "SE13", {"params": {}})
    by_name = {s.name: s for s in steps}
    assert "usb_check" in by_name and "sdcard_check" in by_name

    context = {"test_id": "t", "ssh_client": object(), "params": {}}
    assert by_name["usb_check"].execute(context) is False
    assert by_name["sdcard_check"].execute(context) is False

    details = context["_step_details"]
    assert details["usb_check"] == "QA_FAIL_usb_check: bad"
    assert details["sdcard_check"] == "QA_FAIL_sdcard_check: bad"
    # 旧实现会把两个详情都写到循环结束后的最后一个 name 下
    assert len(details) == 2
