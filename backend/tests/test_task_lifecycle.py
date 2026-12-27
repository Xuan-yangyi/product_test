"""TestManager, SQLite and cluster lifecycle regression checks."""
import asyncio
import threading
from unittest.mock import Mock

import pytest

from backend.models.schemas import TestInfo as Info
from backend.models.test_case import TestStep as Step
from backend.services.cluster_manager import ClusterManager
from backend.services.resource_pool import ResourcePool
from backend.services.result_service import ResultService
from backend.services.test_manager import TestManager as Manager

pytestmark = pytest.mark.asyncio


@pytest.fixture
def manager(tmp_path, monkeypatch, mocker):
    from backend.config import Config
    from backend.services import cluster_manager

    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(cluster_manager, "RUNTIME_DIR", tmp_path / "runtime")
    mocker.patch("backend.services.oem_service.get_oem_service")
    mocker.patch("backend.services.idh_service.auto_fill_on_complete")
    mocker.patch("backend.services.result_export.save_test_result")
    mocker.patch("backend.engine.ssh_client.SSHClient.connect", return_value=True)
    service = Manager(ResourcePool(), Mock(), ResultService())
    service.config_service.build_test_steps.return_value = [Step("check", "check", lambda ctx: True)]
    mocker.patch.object(service, "_collect_device_info")
    mocker.patch.object(service, "_start_syslog_monitor")
    yield service
    service.executor.shutdown()


async def test_preparation_claims_device_before_first_await(manager):
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()

    def block(*args):
        loop.call_soon_threadsafe(entered.set)
        release.wait(3)

    manager._collect_device_info.side_effect = block
    first, other = [await manager.create_test("sm13_interface_test", "SM13", device_ip="192.0.2.50")
                    for _ in range(2)]
    tid = first["test_id"]
    starting = asyncio.create_task(manager.start_test(tid))
    await asyncio.wait_for(entered.wait(), 2)
    try:
        for duplicate in (tid, other["test_id"]):
            with pytest.raises(ValueError):
                await manager.start_test(duplicate)
        await manager.stop_test(tid)
    finally:
        release.set()
        await asyncio.gather(starting, return_exceptions=True)
    assert not manager._tasks
    assert manager.get_test(tid)["status"] == "stopped"
    assert manager.result_service.get_test_detail(tid)["status"] == "stopped"


async def test_empty_test_rejected_before_connecting(manager):
    manager.config_service.build_test_steps.return_value = []
    tid = (await manager.create_test("unknown", "SM13"))["test_id"]
    with pytest.raises(ValueError, match="测试步骤"):
        await manager.start_test(tid)
    assert not manager._tasks


async def test_delete_cluster_keeps_finished_results(manager):
    cm = ClusterManager(manager)
    cluster = await cm.create_cluster("sm13_interface_test", "SM13", [{"ip": "192.0.2.1"}])
    tid = cluster["sub_tests"][0]["test_id"]
    await cm.start_cluster(cluster["cluster_id"])
    await manager._tasks[tid]
    await cm.delete_cluster(cluster["cluster_id"])
    assert manager.get_test(tid)["status"] == "completed"
    record = manager.result_service.get_test_detail(tid)
    assert (record["status"], record["passed"]) == ("completed", 1)
    assert "_context" not in manager._tests[tid]


async def test_pause_resume_stop_and_pending_interaction(manager):
    manager.config_service.build_test_steps.return_value = [
        Step("led", "LED", lambda ctx: True, interaction={"message": "LED?"})]
    tid = (await manager.create_test("sm13_interface_test", "SM13"))["test_id"]
    await manager.start_test(tid)
    task = manager._tasks[tid]
    try:
        for _ in range(20):
            if manager.get_pending_interactions():
                break
            await asyncio.sleep(0)
        assert manager.get_pending_interactions()[0]["test_id"] == tid
        await manager.pause_test(tid)
        assert Info(**manager.get_test(tid)).status == "paused"
        await manager.resume_test(tid)
        assert manager._tests[tid]["status"] == "running"
        await manager.stop_test(tid)
        assert manager.get_test(tid)["status"] == "stopped"
    finally:
        await manager.stop_test(tid)
        await asyncio.wait_for(task, 2)
    assert manager.get_pending_interactions() == []
    assert manager.result_service.get_test_detail(tid)["status"] == "stopped"


async def test_expired_interaction_is_not_returned(manager):
    manager.config_service.build_test_steps.return_value = [
        Step("led", "LED", lambda ctx: True, interaction={"message": "LED?", "timeout": 0})]
    tid = (await manager.create_test("sm13_interface_test", "SM13"))["test_id"]
    await manager.start_test(tid)
    await manager._tasks[tid]
    assert manager.get_pending_interactions() == []
    assert manager.get_test(tid)["status"] == "failed"
