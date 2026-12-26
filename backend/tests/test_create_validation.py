"""E-07 创建层校验 + E-02 启动失败自动失败/释放。"""
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from backend.api.test_execution import _validate_create_request
from backend.config import Config
from backend.models.schemas import TestRunRequest
from backend.services import station_lease
from backend.services.test_manager import TestManager


def _req(**kw):
    base = {"test_type": "se13_interface_test", "product_model": "SE13",
            "device_ip": "192.168.1.9", "params": {}}
    base.update(kw)
    return TestRunRequest(**base)


def test_valid_create_passes():
    _validate_create_request(_req())


def test_unknown_test_type_rejected():
    with pytest.raises(HTTPException) as ei:
        _validate_create_request(_req(test_type="bogus_test"))
    assert ei.value.status_code == 400


def test_interface_empty_ip_rejected():
    with pytest.raises(HTTPException) as ei:
        _validate_create_request(_req(device_ip=""))
    assert ei.value.status_code == 400


def test_invalid_profile_rejected():
    with pytest.raises(HTTPException) as ei:
        _validate_create_request(_req(params={"profile": "NOT_A_PROFILE"}))
    assert ei.value.status_code == 400


def test_known_profile_passes():
    _validate_create_request(
        _req(params={"profile": "SE13 S64-A0-A3-10"}))


def test_mac_check_needs_ip_or_serial():
    with pytest.raises(HTTPException):
        _validate_create_request(
            _req(test_type="se9_mac_check", product_model="SE9",
                 device_ip=None, serial_port=None))
    _validate_create_request(
        _req(test_type="se9_mac_check", product_model="SE9",
             device_ip=None, serial_port="/dev/ttyUSB0"))


@pytest.mark.asyncio
async def test_fail_start_marks_failed_and_releases_lease(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.9", params={})
    assert station_lease.list_leases()

    tm.fail_start(task["test_id"], "无法连接到设备 192.168.1.9")

    assert tm._tests[task["test_id"]]["status"] == "failed"
    assert station_lease.list_leases() == []


@pytest.mark.asyncio
async def test_fail_start_ignores_running_duplicate(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.9", params={})
    tm._tests[task["test_id"]]["status"] = "completed"
    tm.fail_start(task["test_id"], "测试已在运行")
    assert tm._tests[task["test_id"]]["status"] == "completed"


@pytest.mark.asyncio
async def test_terminal_task_repeat_start_rejected(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.90", params={})
    tm.fail_start(task["test_id"], "无法连接到设备 192.168.1.90")
    assert tm._tests[task["test_id"]]["status"] == "failed"
    assert station_lease.list_leases() == []

    with pytest.raises(ValueError, match="测试已结束"):
        await tm.start_test(task["test_id"])
    assert station_lease.list_leases() == []


@pytest.mark.asyncio
async def test_fail_start_releases_lease_for_terminal_task(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.90", params={})
    owner = f"manual:{task['test_id']}"
    station_lease.acquire(["station:192.168.1.90"], "manual", owner)
    tm._tests[task["test_id"]]["status"] = "failed"
    tm.fail_start(task["test_id"], "repeat")
    assert station_lease.list_leases() == []


def test_e03_serial_port_error_messages():
    """E-03：不存在/被占用给精确文案。"""
    from backend.services.resource_pool import ResourcePool
    rp = ResourcePool()
    assert rp.serial_port_error("/dev/ttyUSB99") == "串口不存在: /dev/ttyUSB99"
    rp._clients["/dev/ttyUSB0"] = object()
    assert rp.serial_port_error("/dev/ttyUSB0") == "串口被占用: /dev/ttyUSB0"


def test_e03_serial_port_busy_by_process(tmp_path, mocker):
    """/proc/*/fd 持有该设备时判占用（ttyS0 被 sh/getty 持有的场景）。"""
    from backend.services.resource_pool import ResourcePool
    port = tmp_path / "ttyUSB0"
    port.write_text("")
    rp = ResourcePool()
    mocker.patch.object(ResourcePool, "_serial_process_holders",
                        return_value=[123])
    assert rp.serial_port_error(str(port)) == f"串口被占用: {port}"


def test_e03_serial_port_kernel_console_busy(tmp_path, mocker):
    """/proc/consoles 中的 ttyS0 即使 root 可打开也判占用。"""
    from backend.services.resource_pool import ResourcePool
    port = tmp_path / "ttyS0"
    port.write_text("")
    rp = ResourcePool()
    mocker.patch.object(ResourcePool, "_kernel_console_devices",
                        return_value={"ttyS0"})
    assert rp.serial_port_error(str(port)) == f"串口被占用: {port}"


def test_e03_serial_port_available_when_no_holder(tmp_path, mocker):
    from backend.services.resource_pool import ResourcePool
    port = tmp_path / "ttyUSB1"
    port.write_text("")
    rp = ResourcePool()
    mocker.patch.object(ResourcePool, "_serial_process_holders",
                        return_value=[])
    mocker.patch.object(ResourcePool, "_kernel_console_devices",
                        return_value=set())
    assert rp.serial_port_error(str(port)) == ""


@pytest.mark.asyncio
async def test_e03_start_endpoint_serial_not_exist_409(tmp_path, mocker, client):
    """E-03：start 接口对不存在串口返回 409 + 精确 detail。"""
    from backend.main import app
    from backend.api.dependencies import get_test_manager
    from backend.services.resource_pool import ResourcePool
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    tm.resource_pool = ResourcePool()
    task = await tm.create_test("se9_mac_check", "SE9", device_ip="192.0.2.50",
                                serial_port="/dev/ttyUSB99", params={})
    assert station_lease.list_leases()  # 创建时已占 station 租约
    app.dependency_overrides[get_test_manager] = lambda: tm
    try:
        r = client.post(f"/api/v1/tests/{task['test_id']}/start")
    finally:
        app.dependency_overrides.pop(get_test_manager, None)
    assert r.status_code == 409
    assert r.json()["detail"] == "串口不存在: /dev/ttyUSB99"
    assert tm.resource_pool._clients == {}
    # 409 后任务不能残留 pending，station 租约必须释放
    assert tm._tests[task["test_id"]]["status"] == "failed"
    assert station_lease.list_leases() == []


@pytest.mark.asyncio
async def test_e03_start_endpoint_serial_busy_409(tmp_path, mocker, client):
    """E-03：ttyS0 被 console/进程占用时同样 409 + failed + 释放租约。"""
    from backend.main import app
    from backend.api.dependencies import get_test_manager
    from backend.services.resource_pool import ResourcePool
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(ResourcePool, "_kernel_console_devices",
                        return_value={"ttyS0"})
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    tm.resource_pool = ResourcePool()
    task = await tm.create_test("se9_mac_check", "SE9", device_ip="192.0.2.51",
                                serial_port="/dev/ttyS0", params={})
    assert station_lease.list_leases()
    app.dependency_overrides[get_test_manager] = lambda: tm
    try:
        r = client.post(f"/api/v1/tests/{task['test_id']}/start")
    finally:
        app.dependency_overrides.pop(get_test_manager, None)
    assert r.status_code == 409
    assert r.json()["detail"] == "串口被占用: /dev/ttyS0"
    assert tm._tests[task["test_id"]]["status"] == "failed"
    assert station_lease.list_leases() == []


@pytest.mark.asyncio
async def test_start_guard_blocks_duplicate_during_startup_window(tmp_path, mocker):
    """启动窗口内（SSH/身份校验未完成）第二个 start 必须立即 409。"""
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    tm = TestManager(MagicMock(), MagicMock(), MagicMock())
    tm._tests["t-starting"] = {"status": "pending"}
    tm._starting.add("t-starting")
    with pytest.raises(ValueError, match="测试已在运行"):
        await tm.start_test("t-starting")
