"""测试结束恢复 netplan 备份（不执行 apply）。"""
import asyncio
from unittest.mock import AsyncMock

from backend.services.test_manager import TestManager


def test_needs_netplan_restore_for_target_tests():
    assert TestManager._needs_netplan_restore(
        {"test_type": "se13_interface_test"})
    assert TestManager._needs_netplan_restore(
        {"test_type": "sm13_interface_test"})
    assert not TestManager._needs_netplan_restore(
        {"test_type": "se13_aging_test"})
    assert not TestManager._needs_netplan_restore(
        {"test_type": "se9_interface_test"})


def test_restore_uses_bak_without_netplan_apply(mocker):
    tm = object.__new__(TestManager)
    tm._on_log = AsyncMock()
    ssh = mocker.Mock()
    ssh.exec_cmd.return_value = ("ok", "", 0)

    asyncio.run(tm._restore_netplan_backup(
        {"device_ip": "1.2.3.4", "test_type": "se13_interface_test"},
        "t1", ssh))

    cmd = ssh.exec_cmd.call_args[0][0]
    assert ".bak" in cmd
    assert "cp -a" in cmd
    assert cmd.startswith("bash -c ")
    assert "netplan apply" not in cmd
    ssh.exec_cmd.assert_called_once()
    tm._on_log.assert_awaited()
