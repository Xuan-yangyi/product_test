"""required 失败后仍执行 cleanup/set_interface_flag 记录的回归测试。"""
import pytest

from backend.models.test_case import TestStep
from backend.services.test_executor import TestExecutor


def _steps(fail_name: str, fail_step):
    return [
        fail_step,
        TestStep("audio_check", "音频检查", lambda c: True, timeout=5, required=False),
        TestStep("set_interface_flag", "设置接口标志",
                 lambda c: c.setdefault("flag_ran", True), timeout=5, required=False),
        TestStep("remove_test_files", "清理测试文件",
                 lambda c: c.setdefault("cleaned", True), timeout=5, required=False),
    ]


@pytest.mark.asyncio
async def test_parallel_required_failure_still_cleans_up():
    ex = TestExecutor(max_workers=2)
    ctx = {}
    steps = _steps(
        "ddr_size_check",
        TestStep("ddr_size_check", "DDR容量检查", lambda c: False,
                 timeout=5, required=True),
    )

    await ex.run("t-par", steps, ctx)

    status = ex.get_status("t-par")
    by_name = {r["step_name"]: r for r in status["results"]}
    assert status["status"] == "failed"
    assert len(status["results"]) == 4
    assert by_name["set_interface_flag"]["result"] == "skip"
    assert by_name["remove_test_files"]["result"] == "pass"
    assert "flag_ran" not in ctx
    assert ctx.get("cleaned") is True
    ex.shutdown()


@pytest.mark.asyncio
async def test_serial_required_failure_still_cleans_up():
    ex = TestExecutor(max_workers=2)
    ctx = {}
    steps = _steps(
        "upload_test_files",
        TestStep("upload_test_files", "上传测试文件", lambda c: False,
                 timeout=5, required=True),
    )

    await ex.run("t-ser", steps, ctx)

    status = ex.get_status("t-ser")
    by_name = {r["step_name"]: r for r in status["results"]}
    assert status["status"] == "failed"
    assert len(status["results"]) == 4
    assert by_name["set_interface_flag"]["result"] == "skip"
    assert by_name["remove_test_files"]["result"] == "pass"
    assert "flag_ran" not in ctx
    assert ctx.get("cleaned") is True
    ex.shutdown()


@pytest.mark.asyncio
async def test_stop_wakes_pending_interaction():
    import asyncio

    ex = TestExecutor(max_workers=1)
    step = TestStep(
        "led_check", "LED检查", lambda c: True, timeout=900, required=False,
        interaction={"message": "请检查 LED", "dialog_type": "confirm",
                     "timeout": 900},
    )
    task = asyncio.create_task(ex.run("t-int", [step], {}))
    await asyncio.sleep(0.1)      # 等到 interaction future 建立
    ex.stop("t-int")
    await asyncio.wait_for(task, timeout=2)

    status = ex.get_status("t-int")
    assert status["status"] == "stopped"
    ex.shutdown()
