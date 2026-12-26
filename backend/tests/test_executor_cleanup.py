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
async def test_failure_detail_is_merged_into_step_message():
    def fail_with_detail(ctx):
        ctx.setdefault("_step_details", {})["chip_check"] = "寄存器值不符"
        return False

    ex = TestExecutor(max_workers=1)
    step = TestStep("chip_check", "芯片检查", fail_with_detail,
                    timeout=5, required=False)
    await ex.run("t-detail", [step], {})

    entry = ex.get_status("t-detail")["results"][0]
    assert entry["result"] == "fail"
    assert "寄存器值不符" in entry["message"]
    ex.shutdown()


@pytest.mark.asyncio
async def test_step_timeout_budget_wraps_step_execution():
    """执行步骤时必须把步骤超时写入 SSH 线程预算，并在结束后清除。"""
    class _BudgetSSH:
        def __init__(self):
            self.value = None
            self.ended = False

        def begin_step_budget(self, timeout):
            self.value = timeout

        def end_step_budget(self):
            self.ended = True

    ex = TestExecutor(max_workers=1)
    ssh = _BudgetSSH()
    serial = _BudgetSSH()
    context = {"ssh_client": ssh, "serial_client": serial}
    step = TestStep("chip_check", "芯片检查",
                    lambda c: (c["ssh_client"].value == 3.0
                               and c["serial_client"].value == 3.0),
                    timeout=3, required=True)

    await ex.run("t-budget", [step], context)

    assert ex.get_status("t-budget")["status"] == "completed"
    assert ssh.value == 3.0
    assert ssh.ended is True
    assert serial.value == 3.0
    assert serial.ended is True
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
