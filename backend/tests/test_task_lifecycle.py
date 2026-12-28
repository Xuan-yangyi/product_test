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


@pytest.mark.parametrize("ips", [[], [" "], ["192.0.2.5", " 192.0.2.5"]])
async def test_cluster_rejects_empty_or_duplicate_devices(manager, ips):
    clusters = ClusterManager(manager)
    with pytest.raises(ValueError):
        await clusters.create_cluster("sm13_aging_test", "SM13", [{"ip": ip} for ip in ips])
    assert manager._tests == {}


async def test_cluster_repeated_start_and_stop(manager):
    clusters = ClusterManager(manager)
    cluster = await clusters.create_cluster("sm13_aging_test", "SM13", [{"ip": "192.0.2.5"}])
    cid = cluster["cluster_id"]
    tid = cluster["sub_tests"][0]["test_id"]
    assert clusters.get_cluster_status(cid)["summary"]["running"] == 0
    await clusters.start_cluster(cid)
    runner = manager._tasks[tid]
    with pytest.raises(ValueError):
        await clusters.start_cluster(cid)
    await clusters.stop_cluster(cid)
    await runner
    assert clusters.get_cluster_status(cid)["status"] == "stopped"
    assert clusters.get_cluster_status(cid)["summary"]["failed"] == 0


async def test_restart_recovers_only_interrupted_monitors(manager):
    clusters = ClusterManager(manager)
    cluster = await clusters.create_cluster("sm13_aging_test", "SM13", [
        {"ip": "192.0.2.5"}, {"ip": "192.0.2.6"}], write_oem=True)
    cid = cluster["cluster_id"]
    cluster["status"] = "running"
    old, done = [n["test_id"] for n in cluster["sub_tests"]]
    for tid in (old, done):
        task = manager._tests[tid]
        task["status"] = "running" if tid == old else "completed"
        assert manager.result_service.save_test_result(task)
        assert manager.result_service.save_step_result(tid, 0, "run_aging_test", "pass", "启动", 1)
    clusters._save_to_disk()
    manager._tests.clear()
    restarted = ClusterManager(manager)
    view = restarted.get_cluster_status(cid)
    assert view["status"] == "interrupted"
    assert [n["status"] for n in view["nodes"]] == ["interrupted", "completed"]
    calls = []
    manager.config_service.build_test_steps.return_value = [
        Step(name, name, lambda ctx, name=name: calls.append(name) or True)
        for name in ("burn_oem", "run_aging_test", "monitor_aging", "remove_aging_files")]
    await restarted.resume_cluster(cid)
    await asyncio.gather(*manager._tasks.values())
    assert calls == ["monitor_aging"]
    assert restarted.get_cluster_status(cid)["status"] == "completed"
    assert restarted.get_cluster(cid)["sub_tests"][1]["test_id"] == done


async def test_aging_restore_requires_recorded_launch(manager):
    clusters = ClusterManager(manager)
    cluster = await clusters.create_cluster("sm13_aging_test", "SM13", [{"ip": "192.0.2.5"}])
    manager._tests.clear()
    restarted = ClusterManager(manager)
    with pytest.raises(ValueError, match="老化"):
        await restarted.resume_cluster(cluster["cluster_id"])
    assert not manager._tasks


async def test_event_loop_shutdown_interrupts_monitor_without_marking_operator_stop(manager):
    clusters = ClusterManager(manager)
    cluster = await clusters.create_cluster("sm13_aging_test", "SM13", [{"ip": "192.0.2.5"}])
    cid = cluster["cluster_id"]
    tid = cluster["sub_tests"][0]["test_id"]
    loop = asyncio.get_running_loop()
    monitoring = asyncio.Event()

    def monitor(ctx):
        loop.call_soon_threadsafe(monitoring.set)
        assert ctx["_stop_event"].wait(3)
        return False

    manager.config_service.build_test_steps.return_value = [
        Step("run_aging_test", "launch", lambda ctx: True),
        Step("monitor_aging", "watch", monitor)]
    await clusters.start_cluster(cid)
    task = manager._tasks[tid]
    await asyncio.wait_for(monitoring.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(asyncio.shield(task), 1)
    assert manager.result_service.get_test_detail(tid)["status"] == "interrupted"
    assert not manager.executor._submitted
    manager._tests.clear()
    restored = ClusterManager(manager)
    assert restored.get_cluster_status(cid)["status"] == "interrupted"
    assert restored.get_cluster(cid)["sub_tests"][0]["monitor_source"] == tid


async def test_failed_start_is_not_reported_as_running(manager, mocker):
    clusters = ClusterManager(manager)
    cluster = await clusters.create_cluster("sm13_interface_test", "SM13", [{"ip": "192.0.2.5"}])
    mocker.patch.object(manager, "start_test", side_effect=ValueError("offline"))
    await clusters.start_cluster(cluster["cluster_id"])
    assert clusters.get_cluster_status(cluster["cluster_id"])["status"] == "failed"


async def test_cluster_without_polling_releases_device_after_completion(manager):
    clusters = ClusterManager(manager)
    devices = [{"ip": "192.0.2.5"}]
    cluster = await clusters.create_cluster("sm13_interface_test", "SM13", devices)
    await clusters.start_cluster(cluster["cluster_id"])
    await asyncio.gather(*manager._tasks.values())
    other = await clusters.create_cluster("sm13_interface_test", "SM13", devices)
    assert other["status"] == "pending"


async def test_aging_progress_is_derived_from_live_log(manager, tmp_path, monkeypatch):
    from backend.config import Config

    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    clusters = ClusterManager(manager)
    cluster = await clusters.create_cluster("se9_aging_test", "SE9", [
        {"ip": "192.0.2.5", "params": {"loop": 4}}])
    tid = cluster["sub_tests"][0]["test_id"]
    (tmp_path / f"aging_{tid}.log").write_text("soc aging test loop 2 pass\nchip temp: 45100;\n")
    node = clusters.get_cluster_status(cluster["cluster_id"])["nodes"][0]
    assert (node["loop_completed"], node["loop_progress"], node["current_temp"]) == (2, 50, 45.1)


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


async def test_stale_interaction_cannot_resolve_next_step(manager):
    manager.config_service.build_test_steps.return_value = [
        Step(name, name, lambda ctx: True, interaction={"message": name}) for name in ("led", "hdmi")]
    task = await manager.create_test("sm13_interface_test", "SM13")
    tid = task["test_id"]
    await manager.start_test(tid)
    runner = manager._tasks[tid]

    async def pending():
        for _ in range(100):
            if manager.get_pending_interactions():
                snapshot = Info(**manager._clean_task(manager.get_test(tid)))
                return snapshot.pending_interaction["request_id"]
            await asyncio.sleep(0.01)
        pytest.fail("人工检查请求未到达")

    try:
        first = await pending()
        await manager.resolve_interaction(tid, {"action": "confirm", "request_id": first})
        second = await pending()
        assert first != second
        with pytest.raises(ValueError):
            await manager.resolve_interaction(tid, {"action": "confirm", "request_id": first})
        assert await pending() == second
        # 旧客户端未带 request_id 仍可回答当前请求。
        await manager.resolve_interaction(tid, {"action": "skip"})
        await asyncio.wait_for(runner, 2)
        assert task["passed"] == 1 and task["skipped"] == 1
    finally:
        await manager.stop_test(tid)
        await runner


async def test_terminal_counts_visible_before_websocket_notification(manager, monkeypatch):
    from backend.api import ws

    counts = []

    async def observe(tid, typ, payload):
        if typ == "status_change" and payload["new"] == "completed":
            counts.append(manager.get_test(tid).get("passed"))

    monkeypatch.setattr(ws, "broadcast_to_test", observe)
    task = await manager.create_test("sm13_interface_test", "SM13")
    await manager.start_test(task["test_id"])
    await manager._tasks[task["test_id"]]
    assert counts == [1]
