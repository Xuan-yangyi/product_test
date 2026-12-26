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
        # 测试步骤中文展示名（step_name -> label），供 /tests/{id} 在步骤运行中返回
        self._step_labels: Dict[str, Dict[str, str]] = {}
        # 当前测试的步骤计划（step_index 顺序）与在途步骤，用于运行中返回完整步骤列表
        self._plan: Dict[str, list] = {}
        self._inflight: Dict[str, Dict[int, float]] = {}

    def register_callbacks(self, test_id: str, callbacks: dict):
        """注册回调

        callbacks: {
            "on_step_start": async fn(test_id, step_index, step_name),
            "on_step_complete": async fn(test_id, step_index, result, message, duration, step_label, notes),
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
        # 记录步骤计划（名称/展示名），运行中 GET /tests/{id} 据此返回
        # 「已完 + 进行中 + 待执行」的完整步骤列表，而不是只看到已完成项。
        self._plan[test_id] = [
            {"step_index": i, "step_name": s.name, "step_label": s.label}
            for i, s in enumerate(steps)
        ]
        self._step_labels[test_id] = {s.name: s.label for s in steps}
        self._inflight[test_id] = {}

        await self._notify("on_status_change", test_id, "pending", "running")

        try:
            i = 0
            n = len(steps)
            while i < n:
                # 检查停止标志
                if self._stop_flags.get(test_id):
                    await self._finalize_inflight_step_on_stop(test_id, steps, i)
                    self._status[test_id]["status"] = "stopped"
                    await self._notify("on_status_change", test_id, "running", "stopped")
                    return

                # 等待暂停解除（暂停中被 stop 时事件会被 set，从而退出等待）
                await self._pause_events[test_id].wait()
                if self._stop_flags.get(test_id):
                    await self._finalize_inflight_step_on_stop(test_id, steps, i)
                    self._status[test_id]["status"] = "stopped"
                    await self._notify("on_status_change", test_id, "running", "stopped")
                    return

                # 已有失败项时，不执行 Set Interface Flag，标记为 SKIP（不是 FAIL）；
                # skip_blocks_flag=1 时有跳过项也跳过设置。
                _skip_blocks = (bool(context.get("_skip_blocks_flag"))
                                and bool(context.get("_has_skip")))
                if steps[i].name == "set_interface_flag" and (
                        context.get("_has_failure") or _skip_blocks):
                    self._status[test_id]["current_step"] = i + 1
                    await self._notify("on_step_start", test_id, i, steps[i].name)
                    msg = ("存在失败测试项，跳过设置接口标志"
                           if context.get("_has_failure")
                           else "存在跳过项（skip_blocks_flag=1），跳过设置接口标志")
                    entry = {
                        "step_index": i,
                        "step_name": steps[i].name,
                        "step_label": steps[i].label,
                        "result": StepResultEnum.skip.value,
                        "duration_ms": 0,
                        "message": msg,
                        "notes": msg,
                    }
                    self._status[test_id]["results"].append(entry)
                    await self._notify("on_step_complete", test_id, i,
                                       StepResultEnum.skip.value, msg, 0,
                                       steps[i].label, msg)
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

                outcome, duration = await self._run_step_report(test_id, i, steps[i], context, n)
                detail = (context.get("_step_details") or {}).get(steps[i].name, "")
                self._status[test_id]["results"].append(
                    self._make_result_entry(i, steps[i], outcome, duration, detail))
                if steps[i].required and outcome == "fail":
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
        "rs485_dual_board_check",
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
    def _is_skip_result(result) -> bool:
        return isinstance(result, dict) and result.get("_skip") is True

    # ------------------------------------------------------------------
    # 步骤实时视图：已完 + 进行中 + 待执行
    # ------------------------------------------------------------------
    def _mark_inflight(self, test_id: str, i: int) -> None:
        self._inflight.setdefault(test_id, {})[i] = time.time()

    def _clear_inflight(self, test_id: str, i: int) -> None:
        self._inflight.get(test_id, {}).pop(i, None)

    def _clear_all_inflight(self, test_id: str) -> None:
        self._inflight.get(test_id, {}).clear()

    def _build_all_steps(self, test_id: str) -> list:
        """按步骤计划拼出完整列表：已完成(result=pass/fail/skip)、
        进行中(result=running)、待执行(result=pending)。
        """
        plan = self._plan.get(test_id) or []
        st = self._status.get(test_id) or {}
        results = st.get("results") or []
        by_idx: Dict[int, dict] = {}
        extra: list = []
        plan_idx = set()
        for p in plan:
            try:
                plan_idx.add(int(p["step_index"]))
            except Exception:
                pass
        for r in results:
            if not isinstance(r, dict):
                continue
            idx = r.get("step_index")
            if idx is None:
                extra.append(r)
                continue
            idx = int(idx)
            by_idx[idx] = r
            # 兼容未预注册计划的历史/单测状态：保留计划外结果
            if plan_idx and idx not in plan_idx:
                extra.append(r)
        inflight = self._inflight.get(test_id) or {}
        if str(st.get("status") or "") != "running":
            # 终态时不能残留进行中
            inflight = {}
        out: list = []
        for p in plan:
            idx = int(p["step_index"])
            if idx in by_idx:
                out.append(by_idx[idx])
            elif idx in inflight:
                out.append({
                    "step_index": idx,
                    "step_name": p.get("step_name", ""),
                    "step_label": p.get("step_label", ""),
                    "result": "running",
                    "duration_ms": int((time.time() - inflight[idx]) * 1000),
                    "message": "执行中",
                    "notes": "",
                })
            else:
                out.append({
                    "step_index": idx,
                    "step_name": p.get("step_name", ""),
                    "step_label": p.get("step_label", ""),
                    "result": "pending",
                    "duration_ms": 0,
                    "message": "",
                    "notes": "",
                })
        # 计划外的已完成步骤（如单测直接构造 _status）
        for idx in sorted(by_idx):
            if idx not in plan_idx:
                out.append(by_idx[idx])
        out.extend(extra)
        return out

    @classmethod
    def _make_result_entry(cls, i: int, step, result, duration: int,
                           detail: str = "") -> dict:
        notes = ""
        if cls._is_skip_result(result):
            outcome = StepResultEnum.skip.value
            msg = str(result.get("message") or f"步骤 {step.label} 已跳过")
            # PM 验收口径：skip 的 notes 也要写原因（如“测试已停止”）
            notes = msg
        elif isinstance(result, str) and result in (
                StepResultEnum.pass_.value, StepResultEnum.fail.value,
                StepResultEnum.skip.value):
            outcome = result
            label = {StepResultEnum.pass_.value: "通过",
                     StepResultEnum.fail.value: "失败",
                     StepResultEnum.skip.value: "跳过"}[outcome]
            msg = f"步骤 {step.label} {label}"
            if detail and outcome != StepResultEnum.pass_.value:
                msg = f"{msg}: {detail}"
                if outcome == StepResultEnum.skip.value:
                    notes = detail
            elif detail:
                # 通过的步骤也可能带备注（如 phoenix 的 RS485 未覆盖），
                # 用括号附在消息里，避免静默通过。
                msg = f"{msg}（{detail}）"
                notes = detail
        else:
            outcome = (StepResultEnum.pass_.value if result
                       else StepResultEnum.fail.value)
            msg = f"步骤 {step.label} {'通过' if result else '失败'}"
            if not result and detail:
                msg = f"{msg}: {detail}"
            elif result and detail:
                msg = f"{msg}（{detail}）"
                notes = detail
        return {
            "step_index": i,
            "step_name": step.name,
            "step_label": step.label,
            "result": outcome,
            "duration_ms": duration,
            "message": msg,
            "notes": notes,
        }

    async def _finalize_inflight_step_on_stop(self, test_id: str,
                                              steps: list, idx: int) -> None:
        """用户 stop 时，把已开始/即将开始但未落结果的步骤补记为 skip。"""
        st = self._status.get(test_id) or {}
        results = st.setdefault("results", [])
        cur = int(st.get("current_step") or 0)
        # 一个步骤都没跑过时（stop 在首步前）不补记，避免虚报
        if cur <= 0 and not results:
            return
        if idx < 0 or idx >= len(steps):
            return
        if any(int(r.get("step_index", -1)) == idx for r in results):
            return
        step = steps[idx]
        msg = "测试已停止"
        entry = {
            "step_index": idx,
            "step_name": step.name,
            "step_label": step.label,
            "result": StepResultEnum.skip.value,
            "duration_ms": 0,
            "message": msg,
            "notes": msg,
        }
        results.append(entry)
        # 先发 step_start，让 TestManager 建立 step_index -> step_name 映射；
        # 否则补记时 fallback 到 _current_step_name（上一步名），出现同名重复行。
        await self._notify("on_step_start", test_id, idx, step.name)
        await self._notify("on_step_complete", test_id, idx,
                           StepResultEnum.skip.value, msg, 0, step.label, msg)

    async def _run_step_report(self, test_id: str, i: int, step, context: dict,
                               total: int):
        """执行单步并发出开始/完成通知，返回 (outcome, duration_ms)。

        outcome 为 pass/fail/skip；skip 不判失败，也不计入 passed。
        """
        cur = self._status[test_id].get("current_step", 0)
        self._status[test_id]["current_step"] = max(cur, i + 1)
        self._mark_inflight(test_id, i)
        await self._notify("on_step_start", test_id, i, step.name)
        await self._notify("on_log", test_id, "INFO", step.name,
                           f"[{i+1}/{total}] 开始执行: {step.label}")

        step_start = time.time()
        try:
            raw = await self._execute_step(step, context, test_id)
        except Exception as e:
            if context.get("_stopped"):
                raw = self._skip_result("测试已停止")
                context.setdefault("_step_details", {})[step.name] = "测试已停止"
                logger.info(f"步骤 [{step.name}] 因用户停止而中断: {e}")
            else:
                raw = False
                detail = f"{type(e).__name__}: {e}"
                context.setdefault("_step_details", {})[step.name] = detail
                logger.error(f"步骤 [{step.name}] 执行异常: {detail}")
                await self._notify("on_log", test_id, "ERROR", step.name, detail)
        finally:
            self._clear_inflight(test_id, i)
        duration = int((time.time() - step_start) * 1000)

        # 用户 stop 时，无论步骤返回 False、正常返回还是超时，都按 SKIP 收尾。
        # monitor_aging 收到 stop 后会主动返回 False，不能因此记 FAIL。
        if context.get("_stopped") and not self._is_skip_result(raw):
            raw = self._skip_result("测试已停止")
            context.setdefault("_step_details", {})[step.name] = "测试已停止"

        outcome = self._step_outcome(raw)
        if outcome == StepResultEnum.fail.value:
            context["_has_failure"] = True
        elif outcome == StepResultEnum.skip.value:
            # 供 skip_blocks_flag 使用；默认不影响整机结论
            context["_has_skip"] = True
        detail = (context.get("_step_details") or {}).get(step.name, "")
        entry = self._make_result_entry(i, step, raw, duration, detail)
        await self._notify("on_step_complete", test_id, i, entry["result"],
                           entry["message"], duration, step.label,
                           entry.get("notes", ""))
        await self._notify(
            "on_log", test_id,
            "ERROR" if outcome == StepResultEnum.fail.value else "INFO",
            step.name,
            f"[{i+1}/{total}] {entry['message']} (耗时 {duration}ms)")
        return outcome, duration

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
                outcome, duration = await self._run_step_report(
                    test_id, i, step, context, total)
                detail = (context.get("_step_details") or {}).get(step.name, "")
                self._status[test_id]["results"].append(
                    self._make_result_entry(i, step, outcome, duration, detail))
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
                "notes": msg,
            }
            self._status[test_id]["results"].append(entry)
            await self._notify("on_step_complete", test_id, i,
                               StepResultEnum.skip.value, msg, 0, step.label, msg)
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
            self._mark_inflight(test_id, i)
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
                    self._clear_all_inflight(test_id)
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
                    self._clear_inflight(test_id, idx)
                    try:
                        raw = task.result()
                        # 保留 SKIP 哨兵，不能 bool() 成 PASS，否则人工跳过
                        # 会在并行车道被记成通过。
                        result = raw if self._is_skip_result(raw) else bool(raw)
                    except asyncio.CancelledError:
                        continue
                    except Exception as e:
                        result = False
                        logger.error(f"步骤 [{step.name}] 执行异常: {type(e).__name__}: {e}")
                        await self._notify("on_log", test_id, "ERROR", step.name,
                                           f"{type(e).__name__}: {e}")
                    outcome = self._step_outcome(result)
                    if outcome == StepResultEnum.fail.value:
                        context["_has_failure"] = True
                    elif outcome == StepResultEnum.skip.value:
                        context["_has_skip"] = True
                    detail = (context.get("_step_details") or {}).get(step.name, "")
                    entry = self._make_result_entry(idx, step, result, duration, detail)
                    finished.append((idx, entry))
                    await self._notify("on_step_complete", test_id, idx,
                                       entry["result"], entry["message"], duration,
                                       step.label, entry.get("notes", ""))
                    await self._notify("on_log", test_id, "INFO" if result else "ERROR",
                                       step.name,
                                       f"[{idx+1}/{total}] {entry['message']} (耗时 {duration}ms)")
        finally:
            for t in list(running):
                t.cancel()
            self._clear_all_inflight(test_id)

        finished.sort(key=lambda x: x[0])
        self._status[test_id]["results"].extend(e for _, e in finished)
        return any(steps[idx].required and entry["result"] == "fail"
                   for idx, entry in finished)

    async def _await_step_future(self, future, timeout: float, test_id: str,
                                 context: dict, step_name: str = ""):
        """等待线程步骤完成，同时每 200ms 响应 stop。

        `asyncio.wait_for(future, timeout)` 在步骤线程阻塞时不会感知 stop：
        manager 的 stop 只能 abort SSH，本地 MD5/上传循环仍会继续，导致
        2s 后保存时在途步骤还没有 skip 行（C-08 upload stop 复现）。
        用 shield + 短轮询保留 future，stop 时立即返回，让调用方补 skip；
        线程本身由 manager 的 ssh.abort() 收尾。
        """
        loop = asyncio.get_event_loop()
        deadline = loop.time() + float(timeout)
        while True:
            if self._stop_flags.get(test_id) or context.get("_stopped"):
                detail = "测试已停止"
                if step_name:
                    context.setdefault("_step_details", {})[step_name] = detail
                # 消费线程最终异常，避免 "Future exception was never retrieved"
                future.add_done_callback(
                    lambda f: f.exception() if not f.cancelled() else None)
                return self._skip_result(detail)
            remaining = deadline - loop.time()
            if remaining <= 0:
                future.cancel()
                raise asyncio.TimeoutError
            try:
                return await asyncio.wait_for(
                    asyncio.shield(future), timeout=min(0.2, remaining))
            except asyncio.TimeoutError:
                continue

    async def _execute_step(self, step: TestStep, context: dict, test_id: str) -> bool:
        """在线程池中执行单个步骤"""
        loop = asyncio.get_event_loop()

        # 接口测试标志：默认只有存在失败项才跳过；skip_blocks_flag=1 时
        # 有跳过项（未验证）也不设置标志，供客户按需收紧。
        _skip_blocks = (bool(context.get("_skip_blocks_flag"))
                        and bool(context.get("_has_skip")))
        if step.name == "set_interface_flag" and (
                context.get("_has_failure") or _skip_blocks):
            reason = ("存在失败的测试项" if context.get("_has_failure")
                      else "存在跳过项（skip_blocks_flag=1）")
            await self._notify("on_log", test_id, "WARNING", step.name,
                               f"{reason}，跳过「设置接口标志」")
            return False

        # 检查是否需要交互
        if hasattr(step, 'interaction') and step.interaction:
            interaction_result = await self._request_interaction(
                test_id, step.name, step.interaction["message"],
                step.interaction.get("dialog_type", "confirm"),
                step.interaction.get("timeout", 300),
            )
            action = (interaction_result or {}).get("action")
            context["interaction_value"] = (interaction_result or {}).get("value")
            if action == "confirm":
                pass
            elif action == "skip":
                # 「跳过」只表示没有验证：记 SKIP（可见、不计 passed），
                # 但不能静默当成 PASS。整机 stop 时写“测试已停止”。
                detail = ("测试已停止" if (interaction_result or {}).get("_stopped")
                          else "人工跳过，未验证")
                context.setdefault("_step_details", {})[step.name] = detail
                return self._skip_result(detail)
            elif (interaction_result or {}).get("_timeout"):
                detail = "人工确认超时，未确认"
                context.setdefault("_step_details", {})[step.name] = detail
                return False
            elif action == "cancel":
                detail = "人工确认异常（取消）"
                context.setdefault("_step_details", {})[step.name] = detail
                return False
            else:
                detail = f"未知交互响应: {action!r}"
                context.setdefault("_step_details", {})[step.name] = detail
                return False

        # 步骤超时：超时置该步失败，由调用方停止后续（required 步骤会失败退出）
        timeout = getattr(step, "timeout", None) or 3600
        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = 3600.0
        if timeout <= 0:
            timeout = 3600.0

        def _run_step():
            # 线程本地步骤预算：步骤内所有 SSH/串口等待都不超过步骤剩余时间，
            # 避免步骤已判超时而远端脚本/串口读仍在跑自己的长超时。
            clients = [
                c for c in (context.get("ssh_client"),
                            context.get("serial_client"))
                if c is not None and hasattr(c, "begin_step_budget")
            ]
            for c in clients:
                c.begin_step_budget(timeout)
            try:
                return step.execute(context)
            finally:
                for c in clients:
                    if hasattr(c, "end_step_budget"):
                        c.end_step_budget()

        future = loop.run_in_executor(
            self._executor,
            _run_step,
        )
        try:
            result = await self._await_step_future(
                future, timeout, test_id, context, step.name)
        except asyncio.TimeoutError:
            if context.get("_stopped"):
                detail = "测试已停止"
                context.setdefault("_step_details", {})[step.name] = detail
                return self._skip_result(detail)
            detail = f"步骤执行超时（{timeout:g}s）"
            context.setdefault("_step_details", {})[step.name] = detail
            logger.error(f"步骤 [{step.name}] 执行超时 ({timeout}s)")
            await self._notify("on_log", test_id, "ERROR", step.name, detail)
            return False

        # 步骤自查「无法自动判定」（如 HDMI 屏幕相机不可达 / 抓帧失败）时返回哨兵，
        # 这里转成一次人工确认 —— 复用前端已有的 confirm 弹窗，不引入新交互。
        if isinstance(result, dict) and result.get("_manual_confirm"):
            msg = str(result.get("message") or "请人工确认该测试项是否正常")
            await self._notify("on_log", test_id, "WARNING", step.name, msg)
            # PM 决策：人工兜底等待时间取 min(900, step.timeout)，避免为了
            # 一个没人应答的弹窗把整步拖过步骤超时。
            try:
                step_timeout = int(float(getattr(step, "timeout", None) or 900))
            except (TypeError, ValueError):
                step_timeout = 900
            wait = max(1, min(int(result.get("timeout", 900)), step_timeout))
            ir = await self._request_interaction(
                test_id, step.name, msg, "confirm", wait)
            action = (ir or {}).get("action")
            context["interaction_value"] = (ir or {}).get("value")
            if action == "confirm":
                return True
            if action == "skip":
                detail = ("测试已停止" if (ir or {}).get("_stopped")
                          else "人工跳过，未验证")
                context.setdefault("_step_details", {})[step.name] = detail
                return self._skip_result(detail)
            if (ir or {}).get("_timeout"):
                detail = f"人工确认超时（{wait}s），未确认"
            elif action == "cancel":
                detail = "人工确认异常（取消）"
            else:
                detail = f"未知交互响应: {action!r}"
            context.setdefault("_step_details", {})[step.name] = detail
            return False
        if isinstance(result, dict) and result.get("_skip"):
            return result
        # 用户主动 stop 后，步骤返回 False（如 upload 被 SSH abort）不能记 FAIL
        if not result and context.get("_stopped"):
            detail = "测试已停止"
            context.setdefault("_step_details", {})[step.name] = detail
            return self._skip_result(detail)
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
            # 区分「人工取消」和「没人应答超时」，失败详情要能看出原因
            return {"action": "cancel", "value": None, "_timeout": True}

    @staticmethod
    def _skip_result(message: str) -> dict:
        """步骤跳过哨兵：由调用方记 SKIP，而不是 PASS/FAIL。"""
        return {"_skip": True, "message": message}

    @classmethod
    def _step_outcome(cls, raw) -> str:
        """把步骤返回值归一成 pass/fail/skip。"""
        if isinstance(raw, dict):
            if raw.get("_skip"):
                return StepResultEnum.skip.value
            return StepResultEnum.pass_.value if raw else StepResultEnum.fail.value
        return StepResultEnum.pass_.value if raw else StepResultEnum.fail.value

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
        # 人工确认可能正在等 900s：整机 stop 时按 SKIP 收尾，不要记 FAIL；
        # 用户主动 cancel/超时仍走 FAIL。
        future = self._interaction_futures.pop(test_id, None)
        if future is not None and not future.done():
            try:
                loop = future.get_loop()
                loop.call_soon_threadsafe(
                    lambda: future.done() or future.set_result(
                        {"action": "skip", "value": None, "_stopped": True}))
            except Exception:
                try:
                    future.set_result(
                        {"action": "skip", "value": None, "_stopped": True})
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
        """获取测试状态。

        运行中附带完整步骤列表 `all_steps`（已完 + 进行中 + 待执行）与
        当前步骤信息，供 /tests/{id} 的详情/当前步骤实时展示；`results`
        仍只含已落结果的步骤（保持兼容）。
        """
        st = self._status.get(test_id)
        if st is None:
            return None
        view = dict(st)
        all_steps = self._build_all_steps(test_id)
        view["all_steps"] = all_steps
        # 当前步骤：优先取第一个 running，否则取最后已完成
        running = next((s for s in all_steps
                        if isinstance(s, dict) and s.get("result") == "running"), None)
        done = [s for s in all_steps
                if isinstance(s, dict) and s.get("result") not in ("pending", "running")]
        cur = running or (done[-1] if done else None)
        view["current_step_name"] = (cur or {}).get("step_name") or ""
        view["current_step_label"] = (cur or {}).get("step_label") or ""
        return view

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
