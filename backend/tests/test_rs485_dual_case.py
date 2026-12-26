"""RS485 双板可选用例 + phoenix SKIP 可见性 + HDMI 手动超时。"""
from pathlib import Path

from backend.config import Config
from backend.services.config_service import ConfigService

ROOT = Path(__file__).resolve().parent.parent.parent


def _build(params):
    cs = ConfigService()
    return cs.build_test_steps("se13_interface_test", "SE13",
                               {"params": params})


def test_rs485_dual_board_case_is_optional_and_not_merged(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    steps = _build({"test_options": {
        "phoenix_check": False,
        "rs485_dual_board_check": True,
    }})
    names = [s.name for s in steps]

    assert "rs485_dual_board_check" in names
    # 不能被 phoenix 合并掉，否则又变成 SKIP
    assert "phoenix_check" not in names


def test_rs485_dual_board_case_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    names = [s.name for s in _build({})]
    assert "rs485_dual_board_check" not in names


def test_phoenix_skip_message_mentions_board_rs485_uncovered():
    script = (ROOT / "data" / "SE13_test_files" / "test_phoenix.sh").read_text(
        encoding="utf-8")
    assert "板端 ttyS2 未覆盖" in script
    assert "仅测到" in script


def test_se13_readme_documents_dual_board_rs485():
    readme = (ROOT / "data" / "SE13_test_files" / "README.md").read_text(
        encoding="utf-8")
    assert "rs485_dual_board_check" in readme
    assert "A↔A" in readme or "A<->A" in readme or "A-A" in readme


def test_hdmi_camera_manual_timeout_is_900(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    steps = _build({"source": ""})
    step = next(s for s in steps if s.name == "hdmi_camera_check")
    assert step.timeout == 900


def test_phoenix_pass_with_skip_writes_step_note(tmp_path, monkeypatch):
    """phoenix PASS 但脚本里有 [SKIP] 时，必须把原因带进步骤详情。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    from backend.engine import script_runner

    monkeypatch.setattr(
        script_runner.ScriptRunner, "run_ssh",
        lambda self, ssh, case_name, timeout=None: {
            "result": "pass", "duration": 1.0,
            "output": ("[PASS] RS232 自回环\n"
                       "[SKIP]  RS485: 板端 ttyS2 未覆盖（单板无 local echo，"
                       "仅测到 CAN/RS485 转换器侧）\n"
                       "QA_PASS_PHOENIX"),
        })
    steps = _build({"test_options": {"phoenix_check": True}})
    step = next(s for s in steps if s.name == "phoenix_check")
    ctx = {"test_id": "t", "test_type": "se13_interface_test",
           "ssh_client": object()}

    assert step.execute(ctx) is True
    assert "板端 ttyS2 未覆盖" in ctx["_step_details"]["phoenix_check"]


def test_phoenix_skip_note_is_truncated(tmp_path, monkeypatch):
    """步骤详情不能无限长：多条/超长 [SKIP] 输出截到 500 字以内。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    from backend.engine import script_runner

    long_line = "[SKIP]  " + "X" * 800
    monkeypatch.setattr(
        script_runner.ScriptRunner, "run_ssh",
        lambda self, ssh, case_name, timeout=None: {
            "result": "pass", "duration": 1.0,
            "output": f"{long_line}\nQA_PASS_PHOENIX",
        })
    steps = _build({"test_options": {"phoenix_check": True}})
    step = next(s for s in steps if s.name == "phoenix_check")
    ctx = {"test_id": "t", "test_type": "se13_interface_test",
           "ssh_client": object()}

    assert step.execute(ctx) is True
    assert len(ctx["_step_details"]["phoenix_check"]) <= 501
