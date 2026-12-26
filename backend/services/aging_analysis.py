"""老化测试结构化分析：状态 + 老化日志 + 温度 + 模块/完整性。

输出固定的事实、告警和 Markdown 报告；平台 AI 配置可用时，API 层会在
这份报告基础上追加一段模型解读。规则部分不依赖任何外部服务。
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..config import Config

RE_ANSI = re.compile(r"\x1b\[[0-9;]*m|\[[0-9]{1,2}m")
RE_TEMP_SE13 = re.compile(r"Aging:\s*(\d+)s\s+Temp:\s*([0-9.]+)")
RE_TEMP_SE9 = re.compile(r"current time:.*chip temp:\s*(\d+)")
RE_END = re.compile(r"END\s+elapsed=(\d+)")
RE_PASS_ALL = re.compile(r"AGING_PASS_ALL|PASS_ALL\s+All tests passed")
RE_MODULE_PASS = re.compile(r"AGING_PASS_([A-Za-z0-9_/\-]+)")
RE_MODULE_FAIL = re.compile(r"AGING_FAIL[_A-Za-z0-9]*")
RE_INTEGRITY = re.compile(r"No such file|cannot create|Permission denied")
RE_ERROR = re.compile(
    r"Out of memory|out of memory|throttl|ECC|EXT4-fs error|"
    r"\berror\b|\bError\b|\bfailed\b|\bFAIL\b")
# 严重系统错误：即使老化脚本输出 PASS_ALL，也必须降级为风险
RE_SERIOUS_ERROR = re.compile(
    r"Out of memory|out of memory|oom-kill|Killed process|"
    r"\bECC\b|EXT4-fs error|thermal.*throttl|throttl", re.I)

TEMP_WARN = 60.0
TEMP_HIGH = 75.0

# case_list/cv84x6_soc.list（order!=-1）对应的模块 PASS 标记。
# 两个 VPSS 用例分别输出 VPSS_CSC / VPSS_CONVERTTO；CPU 实际标记带斜杠。
CV84X6_EXPECTED_MODULES = {
    "cpu/stress-ng": ("cpu/stress-ng", "CPU"),
    "tpu/bmrt_test": ("TPU",),
    "vpss/test_vpss_random_thread": ("VPSS_CSC",),
    "vpss/test_vpss_convert_to_thread": ("VPSS_CONVERTTO",),
    "vpu/bm_test": ("VPU_DECODER",),
    "vpu/bmvpuenc": ("VPU_ENCODER",),
    "jpu/jpumulti": ("JPU",),
}
# 60s 级别的老化时间无法让 VPSS/JPU/CPU 完成首轮，只能当冒烟测试；
# 正式老化建议至少 10 分钟，并在结论中标记风险。
CV84X6_MIN_AGING_TIME = 600


def _read_log(path: Path, max_bytes: int = 4 * 1024 * 1024) -> str:
    try:
        if not path.is_file():
            return ""
        size = path.stat().st_size
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            raw = f.read()
        return raw.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _stats(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "min": None, "max": None, "avg": None, "last": None}
    return {
        "count": len(values),
        "min": round(min(values), 1),
        "max": round(max(values), 1),
        "avg": round(sum(values) / len(values), 1),
        "last": round(values[-1], 1),
        "delta": round(max(values) - min(values), 1),
    }


def _task_steps(task: dict) -> tuple[list[dict], list[str]]:
    steps = task.get("steps") or []
    failed = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        if str(step.get("result") or "").lower() in ("fail", "failed"):
            name = str(step.get("step_name") or step.get("name") or "")
            if name:
                failed.append(name)
    return steps, failed


def _is_cv84x6_task(task: dict, raw: str) -> bool:
    text = " ".join(str(x or "") for x in (
        task.get("product_model"), task.get("test_type"),
        (task.get("params") or {}).get("chip_model"),
        (task.get("params") or {}).get("product"),
        raw[:4096],
    )).lower()
    return "cv84x6" in text or "se13" in text or "sm13" in text


def analyze_aging(test_id: str, log_dir: Optional[Path] = None,
                  task: Optional[dict] = None) -> dict:
    log_dir = Path(log_dir) if log_dir else Config.LOG_DIR
    if task is None:
        try:
            from .test_manager import get_test_manager
            task = get_test_manager().get_test(test_id) or {}
        except Exception:
            task = {}
    # 服务重启后内存里没有旧任务：从 SQLite 结果表补状态/SN/步骤
    if not task or not task.get("status"):
        try:
            from .result_service import ResultService
            detail = ResultService().get_test_detail(test_id)
            if detail:
                task = detail
        except Exception:
            pass

    aging_path = log_dir / f"aging_{test_id}.log"
    syslog_path = log_dir / f"syslog_{test_id}.log"
    raw = _read_log(aging_path)
    syslog = _read_log(syslog_path, max_bytes=1024 * 1024)

    temps: list[float] = []
    for line in raw.splitlines():
        for m in RE_TEMP_SE13.finditer(line):
            try:
                temps.append(float(m.group(2)))
            except ValueError:
                pass
        if not temps:
            m9 = RE_TEMP_SE9.search(line)
            if m9:
                try:
                    temps.append(round(int(m9.group(1)) / 1000.0, 1))
                except ValueError:
                    pass

    clean = RE_ANSI.sub("", raw)
    module_passes: dict[str, int] = {}
    for name in RE_MODULE_PASS.findall(clean):
        if name == "ALL":
            continue
        module_passes[name] = module_passes.get(name, 0) + 1
    module_fails = sorted(set(RE_MODULE_FAIL.findall(clean)))
    pass_all = bool(RE_PASS_ALL.search(clean))
    is_cv84x6 = _is_cv84x6_task(task, raw)
    expected_modules: dict[str, tuple[str, ...]] = (
        CV84X6_EXPECTED_MODULES if is_cv84x6 else {})
    missing_modules = [
        case for case, aliases in expected_modules.items()
        if not any(module_passes.get(alias) for alias in aliases)
    ]
    ends = [int(x) for x in RE_END.findall(clean)]
    end_elapsed = ends[-1] if ends else None

    integrity_errors = []
    error_lines = []
    serious_errors = []
    for line in clean.splitlines():
        if RE_INTEGRITY.search(line):
            integrity_errors.append(line.strip()[:300])
        if RE_ERROR.search(line) and "AGING_PASS" not in line:
            error_lines.append(line.strip()[:300])
        if RE_SERIOUS_ERROR.search(line) and "AGING_PASS" not in line:
            serious_errors.append(line.strip()[:300])

    status = str(task.get("status") or "")
    params = task.get("params") or {}
    try:
        aging_time = int(params.get("aging_time") or 0)
    except (TypeError, ValueError):
        aging_time = 0
    steps, failed_steps = _task_steps(task)
    temp = _stats(temps)

    hints: list[str] = []
    if not raw:
        hints.append("没有找到老化日志：可能还没开始、日志被清理，或 test_id 不对。")
    if integrity_errors:
        hints.append("结果/日志路径缺失或不可写（No such file / cannot create / Permission denied）："
                     "PASS_ALL 不能完全信任，需检查包解压、工作目录和权限。")
    if pass_all and not module_passes:
        hints.append("出现 PASS_ALL，但日志里没有任何 AGING_PASS_<MODULE> 标记：模块结果可能未落盘。")
    elif pass_all and expected_modules and missing_modules:
        hints.append(
            "PASS_ALL 但缺少期望模块 PASS："
            f"{', '.join(missing_modules)}（期望 {len(expected_modules)} 个模块，"
            f"实际 {len(expected_modules) - len(missing_modules)} 个）")
    elif pass_all and not expected_modules and len(module_passes) <= 2:
        hints.append(f"PASS_ALL，但只有 {len(module_passes)} 类模块 PASS 标记：疑似多数模块未运行或日志丢失。")
    if is_cv84x6 and aging_time and aging_time < CV84X6_MIN_AGING_TIME:
        hints.append(
            f"aging_time={aging_time}s 低于 cv84x6 建议下限 "
            f"{CV84X6_MIN_AGING_TIME}s：VPSS/JPU/CPU 等模块可能未完成首轮，"
            "只能作为冒烟结果")
    if not pass_all and status in ("completed", "failed"):
        hints.append("未见 AGING_PASS_ALL：确认是否中途停止/失败，或日志被覆盖。")
    if aging_time and end_elapsed and end_elapsed < aging_time * 0.9:
        hints.append(f"实际运行 {end_elapsed}s，小于配置 aging_time={aging_time}s 的 90%：可能提前结束。")
    if serious_errors:
        hints.append(
            "PASS_ALL 但日志含严重系统错误（OOM/ECC/EXT4-fs/thermal throttle）："
            + "；".join(serious_errors[-3:]))
    if temp.get("max") is not None:
        if temp["max"] >= TEMP_HIGH:
            hints.append(f"最高温度 {temp['max']}°C ≥ {TEMP_HIGH}°C：高温/降频风险高。")
        elif temp["max"] >= TEMP_WARN:
            hints.append(f"最高温度 {temp['max']}°C ≥ {TEMP_WARN}°C：建议检查风扇/环境温度。")
    if failed_steps:
        aging_steps = {"monitor_aging", "run_aging_test", "upload_aging_files"}
        if pass_all and not (set(failed_steps) & aging_steps):
            hints.append(f"老化本身 PASS_ALL，但平台步骤失败：{', '.join(failed_steps)}（不是老化程序失败）。")

    # 结论分级
    if status == "running":
        level = "INCONCLUSIVE"
        hints.append("测试仍在运行，以下为当前阶段的风险与数据缺口。")
    elif module_fails or "AGING_FAIL" in clean or (
            status == "failed" and (set(failed_steps) & {"monitor_aging", "run_aging_test"})):
        level = "FAIL"
    elif not raw:
        level = "INCONCLUSIVE"
    elif pass_all and integrity_errors:
        level = "PASS_WITH_RISK"
    elif pass_all and expected_modules and missing_modules:
        # 缺 1~2 个模块至少是风险；缺一半以上无法证明整机覆盖，判 INCONCLUSIVE。
        level = ("INCONCLUSIVE"
                 if len(missing_modules) >= max(1, len(expected_modules) // 2)
                 else "PASS_WITH_RISK")
    elif pass_all and not expected_modules and len(module_passes) <= 2:
        level = "PASS_WITH_RISK"
    elif pass_all:
        level = "PASS"
        if temp.get("max") is not None and temp["max"] >= TEMP_WARN:
            level = "PASS_WITH_RISK"
    else:
        level = "INCONCLUSIVE"

    if level == "PASS" and failed_steps:
        level = "PASS_WITH_RISK"
    if level == "PASS" and (temp.get("max") or 0) >= TEMP_WARN:
        level = "PASS_WITH_RISK"
    if level == "PASS" and is_cv84x6 and aging_time and \
            aging_time < CV84X6_MIN_AGING_TIME:
        level = "PASS_WITH_RISK"
    # E-11：PASS_ALL + 全模块也不能掩盖“严重系统错误/明显提前结束”
    if level == "PASS" and serious_errors:
        level = "PASS_WITH_RISK"
    if level == "PASS" and pass_all and aging_time and end_elapsed and \
            end_elapsed < aging_time * 0.9:
        level = "PASS_WITH_RISK"

    facts = {
        "test_id": test_id,
        "status": status,
        "product_model": task.get("product_model", ""),
        "serial_number": task.get("serial_number", ""),
        "device_ip": task.get("device_ip", ""),
        "aging_time_seconds": aging_time,
        "end_elapsed_seconds": end_elapsed,
        "pass_all": pass_all,
        "module_passes": module_passes,
        "module_fail_markers": module_fails,
        "expected_modules": sorted(expected_modules),
        "missing_modules": missing_modules,
        "cv84x6_strict": is_cv84x6,
        "temperature": temp,
        "integrity_errors": integrity_errors[-10:],
        "error_lines": error_lines[-15:],
        "failed_steps": failed_steps,
        "steps": [{"name": s.get("step_name") or s.get("name"),
                   "result": s.get("result")} for s in steps if isinstance(s, dict)],
        "aging_log_exists": aging_path.is_file(),
        "syslog_exists": syslog_path.is_file(),
    }

    lines = [
        f"## 老化分析 — {task.get('device_ip') or '-'} / {test_id}",
        f"**结论：{level}**",
        "",
        "### 关键事实",
        f"- 状态：{status or '未知'}；产品：{task.get('product_model') or '-'}；SN：{task.get('serial_number') or '-'}",
        f"- PASS_ALL：{'是' if pass_all else '否'}；END elapsed：{end_elapsed if end_elapsed is not None else '-'}s；配置 aging_time：{aging_time or '-'}s",
        f"- 模块 PASS：{', '.join(f'{k}×{v}' for k, v in sorted(module_passes.items())) or '无'}",
        f"- 模块 FAIL：{', '.join(module_fails) or '无'}",
        (f"- 期望模块覆盖：{len(expected_modules) - len(missing_modules)}/{len(expected_modules)}"
         f"；缺失：{', '.join(missing_modules) or '无'}" if expected_modules else "- 期望模块覆盖：不适用"),
        f"- 温度：min {temp.get('min')} / max {temp.get('max')} / avg {temp.get('avg')} / last {temp.get('last')} °C，样本 {temp.get('count')}",
        f"- 失败步骤：{', '.join(failed_steps) or '无'}",
    ]
    if integrity_errors:
        lines += ["", "### 日志/结果完整性", *[f"- `{x}`" for x in integrity_errors[-8:]]]
    if error_lines:
        lines += ["", "### 可疑日志", *[f"- `{x}`" for x in error_lines[-8:]]]
    if hints:
        lines += ["", "### 风险与建议"] + [f"- {h}" for h in hints]
    lines += ["", "### 数据缺口", "- 设备端 results/<dev>/<case>.log 与 aging_summary.log 需另行读取；"
                        "若平台侧日志缺失，结论按 INCONCLUSIVE 处理。"]

    return {
        "ok": True,
        "level": level,
        "hints": hints,
        "facts": facts,
        "report": "\n".join(lines),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ai_used": False,
    }
