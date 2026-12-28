"""测试执行引擎

负责按序执行 TestStep 序列，管理阻塞操作在线程池中运行，
支持暂停/停止/交互，并通过回调通知上层状态变化。
"""
import asyncio
import logging
import os
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional
from ..models.test_case import TestStep
from ..models.schemas import StepResult as StepResultEnum

logger = logging.getLogger(__name__)


class TestExecutor:
    """测试执行引擎

    按序执行 TestStep 序列。
    阻塞操作（串口、SSH、SCP）在线程池中运行，避免阻塞事件循环。
    通过回调通知上层状态变化（用于 WebSocket 推送）。
    """

    def __init__(self, max_workers: int = 10):
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        # 老化监控会占用工作线程数天，不与短命令共享队列。
        self._monitors = ThreadPoolExecutor(max_workers=32, thread_name_prefix="aging")
        self._submitted: Dict[str, set] = {}
        # 自动检查阶段的并发度。1 = 完全退回串行（现场回退开关，无需改代码）
        try:
            self._workers = max(1, int(os.environ.get("TEST_PARALLEL_WORKERS", "2")))
        except (TypeError, ValueError):
            self._workers = 2
        self._status: Dict[str, dict] = {}
        self._callbacks: Dict[str, dict] = {}
        self._stops: Dict[str, threading.Event] = {}
        self._pause_events: Dict[str, asyncio.Event] = {}
        self._interaction_futures: Dict[str, asyncio.Future] = {}

    def register_callbacks(self, test_id: str, callbacks: dict):
        """注册回调

        callbacks: {
            "on_step_start": async fn(test_id, step_index, step_name),
            "on_step_complete": async fn(test_id, step_index, result, message, duration),
            "on_status_change": async fn(test_id, old_status, new_status),
            "on_log": async fn(test_id, level, source, message),
            "on_interaction_required": async fn(test_id, step_name, message, dialog_type, timeout) -> dict,
        }
        """
        self._callbacks[test_id] = callbacks

    async def run(self, test_id: str, steps: list, context: dict):
        """执行一轮测试。停机请求优先于最后一步的返回值。"""
        stop = self._stops.setdefault(test_id, threading.Event())
        context["_stop_event"] = stop
        if test_id not in self._pause_events:
            self._pause_events[test_id] = asyncio.Event()
            self._pause_events[test_id].set()
        ready = self._pause_events[test_id]
        state = self._status[test_id] = {
            "status": "running" if ready.is_set() else "paused",
            "current_step": 0,
            "total_steps": len(steps),
            "results": [],
            "start_time": time.time(),
        }
        terminal = "failed"
        try:
            if stop.is_set():
                return
            await self._notify("on_status_change", test_id, "pending", state["status"])
            if not steps:
                await self._notify("on_log", test_id, "ERROR", "executor", "没有可执行的测试步骤")
                return

            i = 0
            while i < len(steps):
                await ready.wait()
                if stop.is_set():
                    return
                # 串口共用一个输入输出流，不能并发收发命令。
                if not context.get("serial_client") and self._parallelizable(steps[i]):
                    end = i + 1
                    while end < len(steps) and self._parallelizable(steps[end]):
                        end += 1
                    if await self._run_parallel_group(test_id, steps, i, end, context):
                        return
                    i = end
                else:
                    ok = await self._run_step_report(test_id, i, steps[i], context, len(steps))
                    if not ok and steps[i].required:
                        return
                    i += 1

            if not context.get("_has_failure"):
                terminal = "completed"
        except asyncio.CancelledError:
            # 用户停止走 stop()。服务退出取消协程时允许下次接回老化监控。
            terminal = "interrupted"
            stop.set()
            raise
        except Exception:
            logger.exception("测试执行异常 [%s]", test_id)
        finally:
            old = state["status"]
            state["status"] = "stopped" if stop.is_set() and terminal != "interrupted" else terminal
            try:
                await self._notify("on_status_change", test_id, old, state["status"])
            finally:
                self._interaction_futures.pop(test_id, None)
                self._callbacks.pop(test_id, None)
                self._pause_events.pop(test_id, None)
                self._stops.pop(test_id, None)

    # 自动检查阶段里「独占设备」的步骤：必须等设备空闲后单独跑，不能与其它测试并发
    # （这些脚本会挂载 U 盘/硬盘、改网口、拉音频、动总线，并发会互相干扰导致误判）
    _EXCLUSIVE_STEPS = {
        "usb_check", "usb_flash_check", "drive_check", "eth_check", "audio_check",
        "audio_digital_loopback_check",
        "sdcard_check", "uart_check",
        "phoenix_check", "can_check", "rs232_check", "rs485_check",
        "4g_check", "wifi_check", "bluetooth_check", "io_check",
    }
    # 有顺序语义、永不并行的步骤
    _SERIAL_STEPS = {
        "upload_test_files", "set_interface_flag", "remove_test_files",
        "upload_aging_files", "run_aging_test", "monitor_aging",
        "set_aging_flag", "remove_aging_files",
    }

    def _parallelizable(self, step) -> bool:
        """能否进入并行车道：自动检查阶段 + 不独占设备 + 不需要静态人工弹窗。"""
        if self._workers <= 1 or step.name in self._EXCLUSIVE_STEPS:
            return False
        if step.name in self._SERIAL_STEPS or step.name.startswith("burn_"):
            return False
        if getattr(step, "interaction", None):
            return False
        return True

    @staticmethod
    def _make_result_entry(i: int, step, result: bool, duration: int,
                           detail: str = "") -> dict:
        msg = f"步骤 {step.label} {'通过' if result else '失败'}"
        if not result and detail:
            msg = f"{msg}: {detail}"
        return {
            "step_index": i,
            "step_name": step.name,
            "step_label": step.label,
            "result": (StepResultEnum.pass_ if result else StepResultEnum.fail).value,
            "duration_ms": duration,
            "message": msg,
        }

    async def _run_step_report(self, test_id: str, i: int, step, context: dict, total: int):
        """串行和并行共用同一条结果记录、通知路径。"""
        state = self._status[test_id]
        state["current_step"] = max(state["current_step"], i + 1)
        await self._notify("on_step_start", test_id, i, step.name)
        await self._notify("on_log", test_id, "INFO", step.name,
                           f"[{i+1}/{total}] 开始执行: {step.label}")
        start = time.monotonic()
        skip = step.name in ("set_interface_flag", "set_aging_flag") and context.get("_has_failure")
        try:
            if self._stops[test_id].is_set():
                return False
            result = False if skip else await self._execute_step(step, context, test_id)
        except Exception as e:
            result = False
            logger.error(f"步骤 [{step.name}] 执行异常: {type(e).__name__}: {e}")
            await self._notify("on_log", test_id, "ERROR", step.name,
                               f"{type(e).__name__}: {e}")
        duration = int((time.monotonic() - start) * 1000)

        if self._stops[test_id].is_set():
            return False
        detail = (context.get("_step_details") or {}).get(step.name, "")
        entry = self._make_result_entry(i, step, bool(result), duration, detail)
        if skip:
            entry.update(result=StepResultEnum.skip.value, message=f"存在失败测试项，跳过{step.label}")
        elif result is None:
            skip = True
            entry.update(result=StepResultEnum.skip.value, message=f"人工跳过{step.label}")
        elif not result:
            context["_has_failure"] = True
        # 轮询与回调立即可见，且乱序完成时仍按步骤号显示。
        state["results"].append(entry)
        state["results"].sort(key=lambda r: r["step_index"])
        await self._notify("on_step_complete", test_id, i, entry["result"],
                           entry["message"], duration)
        await self._notify("on_log", test_id, "INFO" if result or skip else "ERROR", step.name,
                           f"[{i+1}/{total}] {entry['message']} (耗时 {duration}ms)")
        return result or skip

    async def _run_parallel_group(self, test_id: str, steps: list, start: int, end: int,
                                  context: dict) -> bool:
        """并行执行连续的独立检查。停止或必测项失败后不再投递，等已发出的命令结束。"""
        ready = self._pause_events[test_id]
        stop = self._stops[test_id]
        running = {}
        failed = False
        try:
            while running or start < end:
                if not running and not failed and not stop.is_set():
                    await ready.wait()
                while (start < end and len(running) < self._workers
                       and ready.is_set() and not failed and not stop.is_set()):
                    step = steps[start]
                    task = asyncio.create_task(
                        self._run_step_report(test_id, start, step, context, len(steps)))
                    running[task] = step
                    start += 1
                if not running:
                    break
                done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    step = running.pop(task)
                    if not task.result() and step.required:
                        failed = True
        finally:
            for task in running:
                task.cancel()
            if running:
                await asyncio.gather(*running, return_exceptions=True)
        return failed

    async def _execute_step(self, step: TestStep, context: dict, test_id: str) -> Optional[bool]:
        """在线程池中执行单个步骤，None 表示人工跳过。"""
        # 检查是否需要交互
        if hasattr(step, 'interaction') and step.interaction:
            interaction_result = await self._request_interaction(
                test_id, step.name, step.interaction["message"],
                step.interaction.get("dialog_type", "confirm"),
                step.interaction.get("timeout", 300),
            )
            if interaction_result["action"] == "cancel":
                return False
            if interaction_result["action"] == "skip":
                return None
            context["interaction_value"] = interaction_result.get("value")

        if self._stops[test_id].is_set():
            return False
        # 步骤超时：超时置该步失败，由调用方停止后续（required 步骤会失败退出）
        timeout = getattr(step, "timeout", None) or 3600
        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = 3600.0
        if timeout <= 0:
            timeout = 3600.0
        pool = self._monitors if step.name == "monitor_aging" else self._executor
        job = pool.submit(step.execute, context)
        jobs = self._submitted.setdefault(test_id, set())
        jobs.add(job)
        future = asyncio.wrap_future(job)
        try:
            # wait 不取消底层 Future，区分等待超时与命令自身抛出的 TimeoutError。
            done, _ = await asyncio.wait([future], timeout=timeout)
            if not done:
                job.cancel()
                detail = f"步骤执行超时 ({timeout}s)"
                context.setdefault("_step_details", {})[step.name] = detail
                logger.error("步骤 [%s] %s", step.name, detail)
                await self._notify("on_log", test_id, "ERROR", step.name, detail)
                return False
            if future.cancelled():
                return False
            result = future.result()
        except asyncio.CancelledError:
            # 在等待线程返回之前通知长时监控退出，避免关闭服务时等待数天。
            self._stops[test_id].set()
            raise
        finally:
            # Python 无法中止已进入同步设备 I/O 的线程。排队任务立即取消，已发出
            # 的命令等待其自身 I/O 超时或返回后才能继续、关闭连接或复用设备。
            if not future.done():
                job.cancel()
                await asyncio.gather(future, return_exceptions=True)
            jobs.discard(job)
            if not jobs:
                self._submitted.pop(test_id, None)

        if self._stops[test_id].is_set():
            return False
        # 步骤自查「无法自动判定」（如 HDMI 屏幕相机不可达 / 抓帧失败）时返回哨兵，
        # 这里转成一次人工确认 —— 复用前端已有的 confirm 弹窗，不引入新交互。
        if isinstance(result, dict) and result.get("_manual_confirm"):
            msg = str(result.get("message") or "请人工确认该测试项是否正常")
            await self._notify("on_log", test_id, "WARNING", step.name, msg)
            ir = await self._request_interaction(
                test_id, step.name, msg, "confirm", int(result.get("timeout", 900)))
            action = (ir or {}).get("action")
            context["interaction_value"] = (ir or {}).get("value")
            return None if action == "skip" else action == "confirm"
        return bool(result)

    async def _request_interaction(self, test_id: str, step_name: str,
                                   message: str, dialog_type: str, timeout: int) -> dict:
        """请求人工交互"""
        if self._stops[test_id].is_set():
            return {"action": "cancel", "value": None}
        future = asyncio.get_event_loop().create_future()
        self._interaction_futures[test_id] = future

        await self._notify(
            "on_interaction_required",
            test_id, step_name, message, dialog_type, timeout,
        )

        try:
            result = await asyncio.wait_for(future, timeout=timeout)
            return result
        except asyncio.TimeoutError:
            return {"action": "cancel", "value": None}
        finally:
            self._interaction_futures.pop(test_id, None)

    def resolve_interaction(self, test_id: str, response: dict):
        """解析交互响应"""
        if test_id in self._interaction_futures:
            future = self._interaction_futures[test_id]
            if not future.done():
                future.set_result(response)

    def stop(self, test_id: str):
        """停止测试（同时唤醒暂停等待，保证暂停中也能退出）"""
        self._stops.setdefault(test_id, threading.Event()).set()
        for job in self._submitted.get(test_id, ()):
            job.cancel()
        self.resolve_interaction(test_id, {"action": "cancel", "value": None})
        pause_event = self._pause_events.get(test_id)
        if pause_event is not None:
            pause_event.set()

    def pause(self, test_id: str):
        """暂停测试"""
        self._pause_events.setdefault(test_id, asyncio.Event()).clear()
        state = self._status.get(test_id)
        if state and state["status"] == "running":
            state["status"] = "paused"

    def resume(self, test_id: str):
        """恢复测试"""
        ready = self._pause_events.get(test_id)
        if ready is not None:
            ready.set()
        state = self._status.get(test_id)
        if state and state["status"] == "paused":
            state["status"] = "running"

    def get_status(self, test_id: str) -> Optional[dict]:
        """获取测试状态"""
        return self._status.get(test_id)

    def get_all_status(self) -> Dict[str, dict]:
        """获取所有测试状态"""
        return dict(self._status)

    async def _notify(self, callback_name: str, *args, **kwargs):
        """通知回调"""
        callbacks = self._callbacks.get(args[0] if args else "")
        if callbacks and callbacks.get(callback_name):
            try:
                await callbacks[callback_name](*args, **kwargs)
            except Exception as e:
                # 回调异常只记录日志，终态以 run() 为准，不在此处篡改测试状态
                logger.error(f"回调 {callback_name} 异常: {e}\n{traceback.format_exc()}")

    def shutdown(self):
        """关闭执行器"""
        for test_id in list(self._submitted):
            self.stop(test_id)
        self._executor.shutdown(wait=True)
        self._monitors.shutdown(wait=True)
