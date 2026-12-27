"""Real INI definitions with stubbed serial and SSH transports."""
from unittest.mock import Mock

import pytest

from backend.config import Config
from backend.engine.script_runner import ScriptRunner
from backend.services.config_service import ConfigService


@pytest.mark.parametrize("output,code,expected", [
    ("QA_PASS_USB", 0, "pass"),
    ("QA_PASS_USB\nQA_FAIL_USB", 0, "fail"),
    ("QA_PASS_USB", 1, "fail"),
    ("", 0, "fail"),
])
def test_ssh_checks_exit_status_and_both_markers(output, code, expected):
    client = Mock()
    client.exec_cmd.return_value = (output, "", code)
    result = ScriptRunner("sm13_interface_test").run_ssh(client, "usb_check")
    assert result["result"] == expected
    assert client.exec_cmd.call_args.kwargs["timeout"] == 180


def test_serial_rejects_mixed_markers_and_ignores_command_echo():
    client = Mock()
    runner = ScriptRunner("sm13_interface_test")
    client.send_cmd.return_value = "QA_PASS_USB\nQA_FAIL_USB"
    assert runner.run_serial(client, "usb_check")["result"] == "fail"
    client.send_cmd.side_effect = lambda cmd, **kw: f"{cmd}\r\nQA_PASS_CHIP\r\n"
    assert runner.run_serial(client, "chip_type_check")["result"] == "pass"
    client.send_cmd.side_effect = lambda cmd, **kw: f"{cmd}\r\n"
    assert runner.run_serial(client, "chip_type_check")["result"] == "fail"


def test_preserves_quoted_shell_argument():
    case = ScriptRunner("se9_aging_test").get_test_cases()["set_aging_flag"]
    assert case["cmd"] == 'sh -c "cd /data/soc_aging/ && ./set_aging_flag.sh"'


def test_step_uses_configured_timeout_and_records_failure_by_name(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    steps = ConfigService().build_test_steps("sm13_interface_test", "SM13", {})
    step = next(s for s in steps if s.name == "emmc_check")
    assert step.timeout >= 120
    client = Mock()
    client.exec_cmd.return_value = ("QA_FAIL_EMMC", "", 1)
    context = {"ssh_client": client}
    assert not step.execute(context)
    assert context["_step_details"] == {"emmc_check": "QA_FAIL_EMMC"}


def test_custom_product_uses_own_commands_and_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path)
    cfg = ConfigService()
    key = "demo_x_interface_test"
    cfg.create_product_model({
        "product_name": "DEMO_X", "display_label": "demo",
        "test_types": [{"type_key": key, "category": "test", "label": "example",
                        "test_cases": [{"name": "custom_check", "script_cmd": {
                            "exec_cmd": "./custom.sh 25%", "pass_flag": "OK", "fail_flag": "NO",
                            "case_timeout": 90}}]}]})
    assert "CUSTOM_CHECK" in cfg.get_script_cmd_config(key)
    client = Mock()
    client.exec_cmd.return_value = ("OK", "", 0)
    assert ScriptRunner(key).run_ssh(client, "custom_check")["result"] == "pass"
    assert client.exec_cmd.call_args.args[0] == "cd /data/DEMO_X_test_files && ./custom.sh 25%"
    assert client.exec_cmd.call_args.kwargs["timeout"] == 90


@pytest.mark.parametrize("typ", ["sm13_aging_test", "se9_aging_test", "se12_mac_check"])
def test_no_interface_upload_for_builtin_commands(typ):
    steps = ConfigService().build_test_steps(typ, "", {})
    assert steps and "upload_test_files" not in [s.name for s in steps]
