"""停止时立即中止 SSH/串口，避免等长脚本结束。"""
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


@pytest.mark.asyncio
async def test_stop_test_aborts_active_ssh(mocker):
    tm = object.__new__(TestManager)
    tm.executor = mocker.Mock()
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
