"""Deterministic scheduling checks with no board or external services."""
import asyncio
import threading

import pytest

from backend.models.test_case import TestStep as Step
from backend.services.test_executor import TestExecutor as Executor

pytestmark = pytest.mark.asyncio


@pytest.fixture
def executor(monkeypatch):
    monkeypatch.setenv("TEST_PARALLEL_WORKERS", "2")
    engine = Executor()
    yield engine
    engine.shutdown()


async def test_empty_plan_cannot_pass(executor):
    await executor.run("empty", [], {})
    assert executor.get_status("empty")["status"] == "failed"


@pytest.mark.parametrize("serial", [False, True])
async def test_stop_while_last_step_runs(executor, serial):
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def execute(ctx):
        loop.call_soon_threadsafe(started.set)
        return release.wait(3)

    terminal = []

    async def status_change(tid, old, new):
        terminal.append(new)

    executor.register_callbacks("last", {"on_status_change": status_change})
    step = Step("upload_test_files" if serial else "check", "last", execute)
    runner = asyncio.create_task(executor.run("last", [step], {}))
    await asyncio.wait_for(started.wait(), 2)
    executor.stop("last")
    release.set()
    await asyncio.wait_for(runner, 2)
    assert executor.get_status("last")["status"] == "stopped"
    assert terminal == ["running", "stopped"]


async def test_pause_stops_refilling_parallel_workers(executor):
    paused = asyncio.Event()
    started = []

    async def on_complete(tid, idx, *args):
        if not paused.is_set():
            executor.pause(tid)
            paused.set()

    async def on_start(tid, idx, name):
        started.append(idx)

    executor.register_callbacks("p", {"on_step_complete": on_complete, "on_step_start": on_start})
    steps = [Step(str(i), str(i), lambda ctx: True) for i in range(5)]
    runner = asyncio.create_task(executor.run("p", steps, {}))
    await asyncio.wait_for(paused.wait(), 2)
    try:
        assert executor.get_status("p")["status"] == "paused"
        assert len(started) <= 2
        assert not runner.done()
    finally:
        executor.resume("p")
        await asyncio.wait_for(runner, 2)
    status = executor.get_status("p")
    assert status["status"] == "completed"
    assert [s["step_index"] for s in status["results"]] == list(range(5))


async def test_stop_wakes_interaction_and_discards_callbacks(executor):
    waiting = asyncio.Event()

    async def on_interaction(*args):
        waiting.set()

    executor.register_callbacks("manual", {"on_interaction_required": on_interaction})
    step = Step("led_check", "LED", lambda ctx: True, interaction={"message": "LED?"})
    task = asyncio.create_task(executor.run("manual", [step], {}))
    await asyncio.wait_for(waiting.wait(), 2)
    executor.stop("manual")
    await asyncio.wait_for(task, 1)
    assert executor.get_status("manual")["status"] == "stopped"
    assert "manual" not in executor._interaction_futures
    assert "manual" not in executor._callbacks


async def test_aging_cannot_run_ahead_of_failed_upload(executor):
    seen = []

    def make(name):
        def execute(ctx):
            seen.append(name)
            return name != "upload_aging_files"

        return Step(name, name, execute)

    steps = [make(n) for n in ("upload_aging_files", "run_aging_test", "monitor_aging",
                              "set_aging_flag", "remove_aging_files")]
    await executor.run("aging", steps, {})
    assert seen == ["upload_aging_files"]
    assert executor.get_status("aging")["status"] == "failed"


async def test_parallel_results_visible_before_slowest_step(executor):
    fast_done = asyncio.Event()
    release = threading.Event()

    async def finished(tid, idx, *args):
        if idx == 1:
            fast_done.set()

    executor.register_callbacks("parallel", {"on_step_complete": finished})
    steps = [Step("slow", "slow", lambda ctx: release.wait(3)),
             Step("fast", "fast", lambda ctx: True)]
    runner = asyncio.create_task(executor.run("parallel", steps, {}))
    try:
        await asyncio.wait_for(fast_done.wait(), 2)
        results = executor.get_status("parallel")["results"]
        assert [r["step_index"] for r in results] == [1]
    finally:
        release.set()
        await asyncio.wait_for(runner, 2)
    assert [r["step_index"] for r in results] == [0, 1]


async def test_exclusive_step_and_flag_follow_optional_failure(executor):
    seen = []
    steps = [Step("usb_check", "USB", lambda ctx: False, required=False),
             Step("set_interface_flag", "flag", lambda ctx: seen.append("flag") or True),
             Step("remove_test_files", "clean", lambda ctx: seen.append("clean") or True)]
    await executor.run("flag", steps, {})
    status = executor.get_status("flag")
    assert status["status"] == "failed"
    assert [r["result"] for r in status["results"]] == ["fail", "skip", "pass"]
    assert seen == ["clean"]


async def test_stop_interrupts_real_aging_monitor(executor, monkeypatch, tmp_path):
    from backend.config import Config
    from backend.services.config_service import ConfigService

    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    steps = ConfigService().build_test_steps("sm13_aging_test", "SM13", {})
    monitor = next(s for s in steps if s.name == "monitor_aging")
    reading = asyncio.Event()
    loop = asyncio.get_running_loop()

    class FakeSSH:
        def exec_cmd(self, cmd, **kwargs):
            if "tail" in cmd:
                loop.call_soon_threadsafe(reading.set)
            return "", "", 0

    context = {"ssh_client": FakeSSH(), "device_ip": "192.0.2.5"}
    task = asyncio.create_task(executor.run("aging", [monitor], context))
    await asyncio.wait_for(reading.wait(), 2)
    executor.stop("aging")
    await asyncio.wait_for(task, 2)
    assert executor.get_status("aging")["status"] == "stopped"


async def test_stop_cancels_command_waiting_for_a_worker():
    engine = Executor(max_workers=1)
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    commands = []

    def busy(context):
        loop.call_soon_threadsafe(started.set)
        return release.wait(3)

    def queued(context):
        commands.append("started")
        return True

    busy_task = asyncio.create_task(engine.run("busy", [Step("usb_check", "a", busy)], {}))
    await asyncio.wait_for(started.wait(), 2)
    queued_task = asyncio.create_task(engine.run("queued", [Step("burn_oem", "b", queued)], {}))
    try:
        await asyncio.sleep(0)
        assert engine.get_status("queued")["current_step"] == 1
        engine.stop("queued")
        await asyncio.wait_for(asyncio.shield(queued_task), 0.5)
    finally:
        release.set()
        await asyncio.gather(busy_task, queued_task)
        engine.shutdown()
    assert commands == []
    assert engine.get_status("queued")["status"] == "stopped"


async def test_monitor_cannot_exhaust_short_command_capacity():
    engine = Executor(max_workers=1)
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def monitor(context):
        loop.call_soon_threadsafe(started.set)
        return release.wait(3)

    task = asyncio.create_task(engine.run("aging", [Step("monitor_aging", "a", monitor)], {}))
    try:
        await asyncio.wait_for(started.wait(), 2)
        await engine.run("short", [Step("check", "b", lambda ctx: True, timeout=0.3)], {})
        assert engine.get_status("short")["status"] == "completed"
    finally:
        release.set()
        await task
        engine.shutdown()


async def test_timeout_does_not_release_or_reuse_device_while_command_runs(executor):
    expired = asyncio.Event()
    release = threading.Event()
    events = []

    async def on_log(tid, level, source, message):
        if "执行超时" in message:
            expired.set()

    async def status_change(tid, old, state):
        events.append(state)

    def slow(context):
        release.wait(3)
        events.append("exited")
        return True

    executor.register_callbacks("test", {"on_status_change": status_change, "on_log": on_log})
    steps = [Step("usb_check", "slow", slow, timeout=0.1, required=False),
             Step("remove_test_files", "cleanup", lambda ctx: events.append("cleanup") or True)]
    task = asyncio.create_task(executor.run("test", steps, {}))
    try:
        await asyncio.wait_for(expired.wait(), 2)
        await asyncio.sleep(0.05)
        assert events == ["running"]
    finally:
        release.set()
        await asyncio.wait_for(task, 2)
    assert events == ["running", "exited", "cleanup", "failed"]
    assert executor.get_status("test")["results"][0]["result"] == "fail"


async def test_stop_during_camera_check_cannot_open_a_late_dialog(executor):
    dialogs = []

    async def on_interaction(*args):
        dialogs.append(args)
        executor.resolve_interaction("camera", {"action": "confirm"})

    def camera(context):
        context["_stop_event"].set()
        return {"_manual_confirm": True}

    executor.register_callbacks("camera", {"on_interaction_required": on_interaction})
    await executor.run("camera", [Step("camera", "camera", camera)], {})
    assert not dialogs
