"""测试执行引擎

负责按序执行 TestStep 序列，管理阻塞操作在线程池中运行，
支持暂停/停止/交互，并通过回调通知上层状态变化。
"""
import asyncio
import logging
import os
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional, Callable, Any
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
        # 自动检查阶段的并发度。1 = 完全退回串行（现场回退开关，无需改代码）
        try:
            self._workers = max(1, int(os.environ.get("TEST_PARALLEL_WORKERS", "2")))
        except (TypeError, ValueError):
            self._workers = 2
        self._running: Dict[str, asyncio.Task] = {}
        self._status: Dict[str, dict] = {}
        self._callbacks: Dict[str, dict] = {}
        self._stop_flags: Dict[str, bool] = {}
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
        """执行测试

        Args:
            test_id: 测试任务 ID
            steps: TestStep 列表
            context: 执行上下文（串口、SSH 客户端等）
        """
        self._stop_flags[test_id] = False
        self._pause_events[test_id] = asyncio.Event()
        self._pause_events[test_id].set()  # 初始不暂停

        self._status[test_id] = {
            "status": "running",
            "current_step": 0,
            "total_steps": len(steps),
            "results": [],
            "start_time": time.time(),
        }

        await self._notify("on_status_change", test_id, "pending", "running")

        try:
            i = 0
            n = len(steps)
            while i < n:
                # 检查停止标志
                if self._stop_flags.get(test_id):
                    self._status[test_id]["status"] = "stopped"
                    await self._notify("on_status_change", test_id, "running", "stopped")
                    return

                # 等待暂停解除（暂停中被 stop 时事件会被 set，从而退出等待）
                await self._pause_events[test_id].wait()
                if self._stop_flags.get(test_id):
                    self._status[test_id]["status"] = "stopped"
                    await self._notify("on_status_change", test_id, "running", "stopped")
                    return

                # 已有失败项时，不执行 Set Interface Flag，标记为 SKIP（不是 FAIL）
                if steps[i].name == "set_interface_flag" and context.get("_has_failure"):
                    self._status[test_id]["current_step"] = i + 1
                    await self._notify("on_step_start", test_id, i, steps[i].name)
                    msg = "存在失败测试项，跳过设置接口标志"
                    entry = {
                        "step_index": i,
                        "step_name": steps[i].name,
                        "step_label": steps[i].label,
                        "result": StepResultEnum.skip.value,
                        "duration_ms": 0,
                        "message": msg,
                    }
                    self._status[test_id]["results"].append(entry)
                    await self._notify("on_step_complete", test_id, i,
                                       StepResultEnum.skip.value, msg, 0)
                    i += 1
                    continue

                # 连续的可并行步骤（自动检查阶段）打包成一组并发跑
                if self._parallelizable(steps[i]):
                    end = i
                    while end < n and self._parallelizable(steps[end]):
                        end += 1
                    failed = await self._run_parallel_group(test_id, steps, i, end, context, n)
                    if failed:
                        # required 失败：后续测试项跳过，但 set_interface_flag 记 SKIP，
                        # cleanup 仍然执行，不能把设备测试文件留在板上。
                        await self._finalize_after_abort(
                            test_id, steps, end, context, n)
                        self._status[test_id]["status"] = "failed"
                        await self._notify("on_status_change", test_id, "running", "failed")
                        return
                    i = end
                    continue

                result, duration = await self._run_step_report(test_id, i, steps[i], context, n)
                detail = ""
                if not result:
                    detail = (context.get("_step_details") or {}).get(steps[i].name, "")
                self._status[test_id]["results"].append(
                    self._make_result_entry(i, steps[i], result, duration, detail))
                if steps[i].required and not result:
                    await self._finalize_after_abort(
                        test_id, steps, i + 1, context, n)
                    self._status[test_id]["status"] = "failed"
                    await self._notify("on_status_change", test_id, "running", "failed")
                    return
                i += 1

            # 最后一步执行期间被停止时，循环已结束，必须先判 stop 再按 results 算 failed
            if self._stop_flags.get(test_id):
                self._status[test_id]["status"] = "stopped"
                await self._notify("on_status_change", test_id, "running", "stopped")
                return

            # 检查是否有失败步骤，决定最终状态
            results = self._status[test_id].get("results", [])
            has_failure = any(r and r.get("result") == "fail" for r in results if isinstance(r, dict))
            self._status[test_id]["status"] = "failed" if has_failure else "completed"
            await self._notify("on_status_change", test_id, "running",
                               "failed" if has_failure else "completed")

        except Exception as e:
            logger.error(f"测试执行异常 [{test_id}]: {e}")
            self._status[test_id]["status"] = "failed"
            await self._notify("on_status_change", test_id, "running", "failed")

    # 自动检查阶段里「独占设备」的步骤：必须等设备空闲后单独跑，不能与其它测试并发
    # （这些脚本会挂载 U 盘/硬盘、改网口、拉音频、动总线，并发会互相干扰导致误判）
    _EXCLUSIVE_STEPS = {
        "usb_check", "usb_flash_check", "drive_check", "eth_check", "audio_check",
        "audio_digital_loopback_check",
        "sdcard_check",
        "phoenix_check", "can_check", "rs232_check", "rs485_check",
        "4g_check", "wifi_check", "bluetooth_check", "io_check",
    }
    # 有顺序语义、永不并行的步骤
    # 老化链路必须严格串行：上传包 → 启动老化 → 监控到出结果 → 清理。
    # 这些步骤一旦进入并行车道，清理会在 monitor_aging 还挂着的时候被提前拉起
    # （实测 step 5=run_aging_test、6=monitor 未完成、7=remove 已执行），
    # 表现为"上传完就清理，根本没老化"。
    _SERIAL_STEPS = {
        "upload_test_files", "set_interface_flag", "remove_test_files",
        "upload_aging_files", "run_aging_test", "monitor_aging",
        "remove_aging_files", "set_aging_flag",
    }

    def _parallelizable(self, step) -> bool:
        """能否进入并行车道：自动检查阶段 + 不独占设备 + 不需要静态人工弹窗。"""
        if self._workers <= 1:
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
        """执行单步并发出开始/完成通知，返回 (result, duration_ms)。"""
        cur = self._status[test_id].get("current_step", 0)
        self._status[test_id]["current_step"] = max(cur, i + 1)
        await self._notify("on_step_start", test_id, i, step.name)
        await self._notify("on_log", test_id, "INFO", step.name,
                           f"[{i+1}/{total}] 开始执行: {step.label}")

        step_start = time.time()
        try:
            result = await self._execute_step(step, context, test_id)
        except Exception as e:
            result = False
            logger.error(f"步骤 [{step.name}] 执行异常: {type(e).__name__}: {e}")
            await self._notify("on_log", test_id, "ERROR", step.name,
                               f"{type(e).__name__}: {e}")
        duration = int((time.time() - step_start) * 1000)

        if not result:
            context["_has_failure"] = True
        detail = ""
        if not result:
            detail = (context.get("_step_details") or {}).get(step.name, "")
        entry = self._make_result_entry(i, step, result, duration, detail)
        await self._notify("on_step_complete", test_id, i, entry["result"],
                           entry["message"], duration)
        await self._notify("on_log", test_id, "INFO" if result else "ERROR", step.name,
                           f"[{i+1}/{total}] {entry['message']} (耗时 {duration}ms)")
        return result, duration

    # 清理步骤：required 失败后仍然必须执行
    _CLEANUP_STEPS = {"remove_test_files", "remove_aging_files"}

    async def _finalize_after_abort(self, test_id: str, steps: list, start: int,
                                    context: dict, total: int) -> None:
        """required 失败后的收尾：后续测试记 SKIP，cleanup 照常执行。

        这样 total_steps 和 results 数量一致，set_interface_flag 有明确的 skip
        记录，也不会因为 DDR/上传等 required 失败把测试文件留在设备上。
        """
        for i in range(start, len(steps)):
            step = steps[i]
            cur = self._status[test_id].get("current_step", 0)
            self._status[test_id]["current_step"] = max(cur, i + 1)

            if step.name in self._CLEANUP_STEPS:
                result, duration = await self._run_step_report(
                    test_id, i, step, context, total)
                detail = ""
                if not result:
                    detail = (context.get("_step_details") or {}).get(step.name, "")
                self._status[test_id]["results"].append(
                    self._make_result_entry(i, step, result, duration, detail))
                continue

            await self._notify("on_step_start", test_id, i, step.name)
            if step.name == "set_interface_flag":
                msg = "存在失败测试项，跳过设置接口标志"
            else:
                msg = "前序必测项失败，跳过"
            entry = {
                "step_index": i,
                "step_name": step.name,
                "step_label": step.label,
                "result": StepResultEnum.skip.value,
                "duration_ms": 0,
                "message": msg,
            }
            self._status[test_id]["results"].append(entry)
            await self._notify("on_step_complete", test_id, i,
                               StepResultEnum.skip.value, msg, 0)
            await self._notify("on_log", test_id, "WARNING", step.name, msg)

    async def _run_parallel_group(self, test_id: str, steps: list, start: int, end: int,
                                  context: dict, total: int) -> bool:
        """并发执行 steps[start:end]，返回「是否有 required 步骤失败」。

        调度规则：普通步骤最多 N 路并发；独占步骤（_EXCLUSIVE_STEPS）必须等当前批次
        清空后单独执行。结果按步骤索引排序后回填，保证 UI 列表顺序不乱。
        """
        pending = list(range(start, end))
        running: Dict[asyncio.Task, tuple] = {}   # task -> (idx, step, t0)
        finished = []                             # [(idx, entry)]

        async def _spawn(i: int, step):
            cur = self._status[test_id].get("current_step", 0)
            self._status[test_id]["current_step"] = max(cur, i + 1)
            await self._notify("on_step_start", test_id, i, step.name)
            await self._notify("on_log", test_id, "INFO", step.name,
                               f"[{i+1}/{total}] 开始执行: {step.label}")
            task = asyncio.create_task(self._execute_step(step, context, test_id))
            running[task] = (i, step, time.time())

        try:
            while pending or running:
                if self._stop_flags.get(test_id):
                    for t in list(running):
                        t.cancel()
                    await asyncio.gather(*running.keys(), return_exceptions=True)
                    running.clear()
                    pending.clear()
                    break

                # 填车道：独占项必须等设备空闲
                while pending:
                    nxt = pending[0]
                    step = steps[nxt]
                    exclusive = step.name in self._EXCLUSIVE_STEPS
                    if running and (exclusive or len(running) >= self._workers):
                        break
                    pending.pop(0)
                    await _spawn(nxt, step)
                    if exclusive:
                        break

                if not running:
                    continue

                done, _ = await asyncio.wait(list(running.keys()),
                                             return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    idx, step, t0 = running.pop(task)
                    duration = int((time.time() - t0) * 1000)
                    try:
                        result = bool(task.result())
                    except asyncio.CancelledError:
                        continue
                    except Exception as e:
                        result = False
                        logger.error(f"步骤 [{step.name}] 执行异常: {type(e).__name__}: {e}")
                        await self._notify("on_log", test_id, "ERROR", step.name,
                                           f"{type(e).__name__}: {e}")
                    if not result:
                        context["_has_failure"] = True
                    detail = ""
                    if not result:
                        detail = (context.get("_step_details") or {}).get(step.name, "")
                    entry = self._make_result_entry(idx, step, result, duration, detail)
                    finished.append((idx, entry))
                    await self._notify("on_step_complete", test_id, idx,
                                       entry["result"], entry["message"], duration)
                    await self._notify("on_log", test_id, "INFO" if result else "ERROR",
                                       step.name,
                                       f"[{idx+1}/{total}] {entry['message']} (耗时 {duration}ms)")
        finally:
            for t in list(running):
                t.cancel()

        finished.sort(key=lambda x: x[0])
        self._status[test_id]["results"].extend(e for _, e in finished)
        return any(steps[idx].required and entry["result"] == "fail"
                   for idx, entry in finished)

    async def _execute_step(self, step: TestStep, context: dict, test_id: str) -> bool:
        """在线程池中执行单个步骤"""
        loop = asyncio.get_event_loop()

        # 接口测试标志：只有所有已选测试项都通过才设置
        if step.name == "set_interface_flag" and context.get("_has_failure"):
            await self._notify("on_log", test_id, "WARNING", step.name,
                               "存在失败的测试项，跳过「设置接口标志」")
            return False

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
                return True  # 跳过但标记为通过
            context["interaction_value"] = interaction_result.get("value")

        future = loop.run_in_executor(
            self._executor,
            step.execute,
            context,
        )
        # 步骤超时：超时置该步失败，由调用方停止后续（required 步骤会失败退出）
        timeout = getattr(step, "timeout", None) or 3600
        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = 3600.0
        if timeout <= 0:
            timeout = 3600.0
        try:
            result = await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            logger.error(f"步骤 [{step.name}] 执行超时 ({timeout}s)")
            await self._notify("on_log", test_id, "ERROR", step.name,
                               f"步骤执行超时 ({timeout}s)")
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
            return action != "cancel"
        return bool(result)

    async def _request_interaction(self, test_id: str, step_name: str,
                                   message: str, dialog_type: str, timeout: int) -> dict:
        """请求人工交互"""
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

    def resolve_interaction(self, test_id: str, response: dict):
        """解析交互响应"""
        if test_id in self._interaction_futures:
            future = self._interaction_futures[test_id]
            if not future.done():
                future.set_result(response)

    def stop(self, test_id: str):
        """停止测试（同时唤醒暂停/人工确认等待，保证暂停中也能退出）"""
        self._stop_flags[test_id] = True
        pause_event = self._pause_events.get(test_id)
        if pause_event is not None:
            pause_event.set()
        # 人工确认可能正在等 900s：立即回 cancel，避免停止要等超时
        future = self._interaction_futures.pop(test_id, None)
        if future is not None and not future.done():
            try:
                loop = future.get_loop()
                loop.call_soon_threadsafe(
                    lambda: future.done() or future.set_result(
                        {"action": "cancel", "value": None}))
            except Exception:
                try:
                    future.set_result({"action": "cancel", "value": None})
                except Exception:
                    pass

    def pause(self, test_id: str):
        """暂停测试"""
        pause_event = self._pause_events.get(test_id)
        if pause_event is not None:
            pause_event.clear()

    def resume(self, test_id: str):
        """恢复测试"""
        pause_event = self._pause_events.get(test_id)
        if pause_event is not None:
            pause_event.set()

    def get_status(self, test_id: str) -> Optional[dict]:
        """获取测试状态"""
        return self._status.get(test_id)

    def get_all_status(self) -> Dict[str, dict]:
        """获取所有测试状态"""
        return dict(self._status)

    async def _notify(self, callback_name: str, *args, **kwargs):
        """通知回调"""
        callbacks = self._callbacks.get(args[0] if args else "")
        if callbacks and callback_name in callbacks:
            try:
                await callbacks[callback_name](*args, **kwargs)
            except Exception as e:
                # 回调异常只记录日志，终态以 run() 为准，不在此处篡改测试状态
                logger.error(f"回调 {callback_name} 异常: {e}\n{traceback.format_exc()}")

    def shutdown(self):
        """关闭执行器"""
        self._executor.shutdown(wait=True)
