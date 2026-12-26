"""在途步骤 stop：补记 skip + notes=“测试已停止”。"""
import asyncio

from backend.services.test_executor import TestExecutor


class _Step:
    def __init__(self, name, label, required=True):
        self.name = name
        self.label = label
        self.required = required


def test_stop_finalizes_inflight_step():
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 1, "results": []}
    steps = [_Step("upload_aging_files", "上传测试文件")]
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 0))
    entry = ex._status["t"]["results"][0]
    assert entry["step_index"] == 0
    assert entry["result"] == "skip"
    assert entry["message"] == "测试已停止"
    assert entry["notes"] == "测试已停止"


def test_stop_does_not_duplicate_recorded_step():
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 2,
                       "results": [{"step_index": 0, "result": "skip"},
                                   {"step_index": 1, "result": "skip"}]}
    steps = [_Step("a", "a"), _Step("b", "b")]
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 1))
    assert len(ex._status["t"]["results"]) == 2


def test_stop_at_first_step_without_start_does_not_skip():
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 0, "results": []}
    steps = [_Step("a", "a")]
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 0))
    assert ex._status["t"]["results"] == []


def test_monitor_step_stop_records_correct_name_once():
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 6, "results": [
        {"step_index": i, "result": "pass"} for i in range(5)]}
    steps = [_Step("upload_test_files", "上传测试文件"),
             _Step("chip_type_check", "芯片型号检查"),
             _Step("firmware_version_check", "固件版本检查"),
             _Step("check_inter_flag", "Check Inter Flag"),
             _Step("upload_aging_files", "Upload Aging Files"),
             _Step("run_aging_test", "Run Aging Test"),
             _Step("monitor_aging", "监控老化日志"),
             _Step("remove_aging_files", "清理老化文件")]
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 6))
    rows = [r for r in ex._status["t"]["results"] if r["step_index"] == 6]
    assert len(rows) == 1
    assert rows[0]["step_name"] == "monitor_aging"
    assert rows[0]["result"] == "skip"
    assert rows[0]["notes"] == "测试已停止"


def test_run_aging_step_stop_keeps_own_name_once():
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 2, "results": [
        {"step_index": 0, "result": "pass"}]}
    steps = [_Step("upload_aging_files", "Upload Aging Files"),
             _Step("run_aging_test", "Run Aging Test"),
             _Step("monitor_aging", "监控老化日志")]
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 1))
    rows = [r for r in ex._status["t"]["results"] if r["step_index"] == 1]
    assert len(rows) == 1
    assert rows[0]["step_name"] == "run_aging_test"
    assert rows[0]["step_label"] == "Run Aging Test"
    assert rows[0]["notes"] == "测试已停止"


def test_no_duplicate_when_monitor_already_recorded():
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 7, "results": [
        {"step_index": i, "result": "pass"} for i in range(6)] +
        [{"step_index": 6, "step_name": "monitor_aging", "result": "skip",
          "notes": "测试已停止"}]}
    steps = [_Step("run_aging_test", "Run Aging Test"),
             _Step("monitor_aging", "监控老化日志")]
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 1))
    assert len([r for r in ex._status["t"]["results"] if r["step_index"] == 1]) == 1


def test_stop_finalize_notifies_step_start_for_name_mapping():
    """stop 补记前必须先发 on_step_start，manager 才能记真实 step_name。"""
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 5, "results": [
        {"step_index": i, "result": "pass"} for i in range(5)]}
    steps = [_Step("upload_aging_files", "Upload Aging Files"),
             _Step("run_aging_test", "Run Aging Test"),
             _Step("monitor_aging", "监控老化日志"),
             _Step("remove_aging_files", "清理老化文件"),
             _Step("x4", "x4"), _Step("x5", "x5")]
    events = []

    async def on_start(tid, idx, name):
        events.append(("start", idx, name))

    async def on_complete(tid, idx, result, message, duration, label, notes=""):
        events.append(("complete", idx, label, notes))

    ex.register_callbacks("t", {"on_step_start": on_start,
                                "on_step_complete": on_complete})
    asyncio.run(ex._finalize_inflight_step_on_stop("t", steps, 5))
    assert events[0] == ("start", 5, "x5")
    assert events[1][0] == "complete"
    assert ex._status["t"]["results"][-1]["step_name"] == "x5"


def test_monitor_stop_marks_step_skip_even_if_execute_returns_false():
    """monitor 收到 stop 后返回 False，不能记 FAIL，必须记 SKIP。"""
    import pytest
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 0, "results": [], "total_steps": 1}

    async def fake_execute(step, context, test_id):
        return False

    ex._execute_step = fake_execute
    step = _Step("monitor_aging", "监控老化日志")
    context = {"_stopped": True}

    outcome, _duration = asyncio.run(
        ex._run_step_report("t", 0, step, context, 1))
    assert outcome == "skip"
    assert context["_step_details"]["monitor_aging"] == "测试已停止"


def test_blocking_upload_step_stop_returns_skip_immediately():
    """阻塞中的 upload 步骤 stop 后应快速落 skip，不等步骤 timeout。"""
    import threading
    import time
    import pytest
    from backend.models.test_case import TestStep

    ex = TestExecutor()
    started = threading.Event()
    release = threading.Event()

    def slow_upload(context):
        started.set()
        release.wait(10)
        return True

    step = TestStep(name="upload_aging_files", label="Upload Aging Files",
                    execute=slow_upload, timeout=60)

    async def scenario():
        context = {"_stopped": False}
        task = asyncio.create_task(ex.run("t", [step], context))
        for _ in range(200):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()
        t0 = time.time()
        ex.stop("t")
        context["_stopped"] = True
        await asyncio.wait_for(task, timeout=3)
        elapsed = time.time() - t0
        release.set()
        return elapsed, context

    elapsed, context = asyncio.run(scenario())
    assert elapsed < 2.0, f"stop 后等待过久: {elapsed:.2f}s"
    rows = [r for r in ex._status["t"]["results"] if r["step_index"] == 0]
    assert len(rows) == 1
    assert rows[0]["result"] == "skip"
    assert "测试已停止" in rows[0]["message"]
    assert rows[0]["notes"] == "测试已停止"
    assert ex._status["t"]["status"] == "stopped"


def test_abort_skip_entry_has_notes_for_detail_consistency():
    """失败收尾的 skip entry 必须带 notes，和 DB on_step_complete 一致。"""
    ex = TestExecutor()
    ex._status["t"] = {"current_step": 0, "results": [], "total_steps": 1}
    steps = [_Step("set_interface_flag", "Set Interface Flag")]
    context = {"_has_failure": True}
    asyncio.run(ex._finalize_after_abort("t", steps, 0, context, 1))
    entry = ex._status["t"]["results"][0]
    assert entry["result"] == "skip"
    assert entry["message"] == "存在失败测试项，跳过设置接口标志"
    assert entry["notes"] == entry["message"]
