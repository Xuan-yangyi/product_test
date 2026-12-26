"""P0-1：手动测试/集群老化入口也要占 station:<ip> 租约。"""
from unittest.mock import MagicMock

import pytest

from backend.config import Config
from backend.services import station_lease
from backend.services.test_manager import TestManager


def _tm(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    return TestManager(MagicMock(), MagicMock(), MagicMock())


@pytest.mark.asyncio
async def test_manual_create_acquires_station_lease(tmp_path, mocker):
    tm = _tm(tmp_path, mocker)
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.9", params={})
    rows = station_lease.list_leases()
    assert len(rows) == 1
    assert rows[0]["resource"] == "station:192.168.1.9"
    assert rows[0]["owner_id"] == f"manual:{task['test_id']}"
    assert rows[0]["kind"] == "manual"
    assert rows[0]["device_ip"] == "192.168.1.9"


@pytest.mark.asyncio
async def test_manual_create_conflicts_with_interface_loop(tmp_path, mocker):
    tm = _tm(tmp_path, mocker)
    station_lease.acquire(["station:192.168.1.9"], "interface",
                          "interface_loop:t1")
    with pytest.raises(ValueError) as ei:
        await tm.create_test("se13_interface_test", "SE13",
                             device_ip="192.168.1.9", params={})
    assert "interface_loop:t1" in str(ei.value)
    # 冲突时不留下测试任务
    assert tm._tests == {}


@pytest.mark.asyncio
async def test_cluster_create_uses_cluster_owner(tmp_path, mocker):
    tm = _tm(tmp_path, mocker)
    task = await tm.create_test("se13_aging_test", "SE13",
                                device_ip="192.168.1.9",
                                params={"aging_time": 60},
                                cluster_id="cl001")
    rows = station_lease.list_leases()
    assert rows[0]["owner_id"] == "cluster:cl001"
    assert rows[0]["kind"] == "cluster"
    assert task["cluster_id"] == "cl001"


@pytest.mark.asyncio
async def test_stop_releases_station_lease(tmp_path, mocker):
    tm = _tm(tmp_path, mocker)
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.9", params={})
    assert station_lease.list_leases()
    await tm.stop_test(task["test_id"])
    assert station_lease.list_leases() == []


@pytest.mark.asyncio
async def test_start_renews_expired_lease(tmp_path, mocker):
    tm = _tm(tmp_path, mocker)
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.9", params={})
    # 模拟 pending 期间租约过期并被接口循环抢走
    station_lease.release(["station:192.168.1.9"], "manual",
                          f"manual:{task['test_id']}")
    station_lease.acquire(["station:192.168.1.9"], "interface",
                          "interface_loop:t1")
    with pytest.raises(ValueError) as ei:
        await tm.start_test(task["test_id"])
    assert "interface_loop:t1" in str(ei.value)


@pytest.mark.asyncio
async def test_loop_child_test_does_not_steal_parent_lease(tmp_path, mocker):
    """生产/接口循环自己持有 station 租约，其子测试不能再按 manual 抢一次。"""
    tm = _tm(tmp_path, mocker)
    station_lease.acquire(["station:192.168.1.9"], "production",
                          "production:p1")
    task = await tm.create_test(
        "se13_interface_test", "SE13", device_ip="192.168.1.9",
        params={"source": "production"})
    rows = station_lease.list_leases()
    assert len(rows) == 1
    assert rows[0]["owner_id"] == "production:p1"
    assert task["test_id"] not in tm._test_leases
