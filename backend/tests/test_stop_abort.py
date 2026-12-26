"""停止时立即中止 SSH/串口，避免等长脚本结束。"""
import time

import pytest

from backend.engine.ssh_client import SSHClient
from backend.services.test_manager import TestManager


def test_ssh_abort_blocks_exec_and_reconnect():
    ssh = SSHClient()
    ssh.abort()
    assert ssh.is_aborted is True
    assert ssh._try_reconnect() is False
    with pytest.raises(RuntimeError, match="已中止"):
        ssh.exec_cmd("echo x", timeout=1)


def test_step_budget_shortens_command_timeout():
    ssh = SSHClient()
    ssh.begin_step_budget(1.0)
    try:
        timeout, expired = ssh._effective_timeout(30)
        assert not expired
        assert 0 < timeout <= 1.0

        ss = SSHClient()
        ss.begin_step_budget(0.01)
        time.sleep(0.02)
        assert ss.exec_cmd("echo x", timeout=30) == (
            "", "步骤执行超时，命令未执行", -1)
    finally:
        ssh.end_step_budget()
        assert ssh._effective_timeout(30)[0] == 30


def test_serial_step_budget():
    from backend.engine.serial_client import SerialClient

    serial = SerialClient("dummy")
    serial.begin_step_budget(0.01)
    time.sleep(0.02)
    assert serial._effective_timeout(30) == 0
    serial.end_step_budget()
    assert serial._effective_timeout(30) == 30


@pytest.mark.asyncio
async def test_stop_test_aborts_active_ssh(mocker):
    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._test_leases = {}
    tm._pending_interactions = {}
    ssh = mocker.Mock()
    serial = mocker.Mock()
    tm._tests = {
        "t1": {
            "_context": {"ssh_client": ssh, "serial_client": serial},
            "serial_port": None,
        }
    }
    tm._settle_identity_claim = mocker.Mock()
    tm.result_service = mocker.Mock()

    await tm.stop_test("t1")

    ssh.abort.assert_called_once()
    serial.close.assert_called_once()
    assert tm._tests["t1"]["status"] == "stopped"


@pytest.mark.asyncio
async def test_stop_timeout_records_reason(mocker):
    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
    tm._test_leases = {}
    tm._pending_interactions = {}
    tm._tests = {"t1": {"_context": {}, "serial_port": None}}
    tm._settle_identity_claim = mocker.Mock()
    tm.result_service = mocker.Mock()

    await tm.stop_test("t1", reason="timeout")

    task = tm._tests["t1"]
    assert task["status"] == "stopped"
    assert task["stop_reason"] == "timeout"
    assert "超时" in task["error_message"]
