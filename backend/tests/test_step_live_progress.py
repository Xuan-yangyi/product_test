"""/tests/{id} 运行中必须能看到「已完 + 进行中 + 待执行」的完整步骤进展。

现场问题：步骤只在结束后才进入 results，详情页/当前步骤看不到正在跑的测试项，
上传测试文件一阻塞就表现为「卡住、没有进展」。
"""
import asyncio

import pytest

from backend.models.test_case import TestStep
from backend.services.test_executor import TestExecutor
from backend.services.test_manager import TestManager


def _slow_step(seconds: float = 0.4, name="upload_test_files", label="上传测试文件"):
    def _run(_ctx):
        import time
        time.sleep(seconds)
        return True

    return TestStep(name, label, _run, timeout=10, required=True)


@pytest.mark.asyncio
async def test_running_step_is_visible_in_all_steps():
    ex = TestExecutor(max_workers=1)
    steps = [
        TestStep("chip_type_check", "芯片型号检查", lambda c: True,
                 timeout=5, required=True),
        _slow_step(),
        TestStep("emmc_check", "eMMC检查", lambda c: True,
                 timeout=5, required=True),
    ]
    task = asyncio.create_task(ex.run("t-live", steps, {}))
    # 等第一个步骤结束、进行到慢步骤
    for _ in range(100):
        await asyncio.sleep(0.02)
        st = ex.get_status("t-live") or {}
        if any(s.get("result") == "running" for s in st.get("all_steps") or []):
            break

    st = ex.get_status("t-live")
    all_steps = st["all_steps"]
    assert [s["result"] for s in all_steps[:3]] == ["pass", "running", "pending"]
    assert all_steps[1]["step_name"] == "upload_test_files"
    assert all_steps[1]["step_label"] == "上传测试文件"
    # 当前步骤名/展示名同步可见
    assert st["current_step_name"] == "upload_test_files"
    assert st["current_step_label"] == "上传测试文件"
    # results 仍只含已落结果的步骤（兼容旧调用方）
    assert [s["step_name"] for s in st["results"]] == ["chip_type_check"]

    await asyncio.wait_for(task, timeout=5)
    st = ex.get_status("t-live")
    assert st["status"] == "completed"
    assert all(s["result"] == "pass" for s in st["all_steps"])
    assert not any(s["result"] in ("running", "pending") for s in st["all_steps"])
    ex.shutdown()


@pytest.mark.asyncio
async def test_parallel_group_exposes_inflight_steps():
    ex = TestExecutor(max_workers=2)
    # 用非独占步骤才能同时进入并行车道（audio_check/usb_check 是独占步骤）
    steps = [
        _slow_step(0.4, "chip_type_check", "芯片型号检查"),
        _slow_step(0.4, "firmware_version_check", "固件版本检查"),
        TestStep("emmc_check", "eMMC检查", lambda c: True, timeout=5),
    ]
    task = asyncio.create_task(ex.run("t-par", steps, {}))
    for _ in range(100):
        await asyncio.sleep(0.02)
        st = ex.get_status("t-par") or {}
        running = [s for s in st.get("all_steps") or [] if s.get("result") == "running"]
        if len(running) >= 2:
            break
    st = ex.get_status("t-par")
    running = [s for s in st["all_steps"] if s["result"] == "running"]
    assert len(running) == 2
    assert {s["step_name"] for s in running} == {"chip_type_check",
                                                 "firmware_version_check"}
    await asyncio.wait_for(task, timeout=5)
    ex.shutdown()


def test_manager_get_test_passes_all_steps_through():
    tm = object.__new__(TestManager)
    tm._tests = {"t1": {"test_id": "t1", "test_type": "sm13_interface_test",
                        "product_model": "SM13", "serial_port": None,
                        "device_ip": "192.168.1.10", "status": "running",
                        "created_at": __import__("datetime").datetime.now(),
                        "total_steps": 2}}
    tm.executor = type("E", (), {
        "get_status": lambda self, tid: {
            "status": "running", "current_step": 2, "results": [
                {"step_index": 0, "step_name": "upload_test_files",
                 "step_label": "上传测试文件", "result": "pass"}],
            "all_steps": [
                {"step_index": 0, "step_name": "upload_test_files",
                 "step_label": "上传测试文件", "result": "pass"},
                {"step_index": 1, "step_name": "chip_type_check",
                 "step_label": "芯片型号检查", "result": "running"}],
            "current_step_name": "chip_type_check",
            "current_step_label": "芯片型号检查",
        }})()

    out = tm.get_test("t1")
    assert [s["result"] for s in out["all_steps"]] == ["pass", "running"]
    assert out["current_step_label"] == "芯片型号检查"
    # 汇总只按已落结果统计，不能把进行中算成通过/失败
    assert out["passed"] == 1
    assert out["failed"] == 0
