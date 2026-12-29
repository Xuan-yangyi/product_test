"""从 UART0 输出推导启动阶段与卡死判定（P2）。

分两条进度，互不干扰：
- 启动进度：等待上电 → U-Boot(25%) → 内核(55%) → 用户态(80%)
  → 启动完成(100%，命中 `sophon login` 登录提示即算启动完成) → 测试开始(100%)
- 只前进不回退：重复打印不会让进度抖动

卡死判定（每条都要能告诉现场下一步查什么）：
- no_output      ：T_no_output 内一个字节都没有 → 查线缆/共地/电平/供电
- garbled        ：有输出但不可打印字符占比过高 → 查波特率（1500000 也可能是）
- boot_panic     ：命中 panic/fatal 关键字 → 立即失败，不等超时
- boot_stuck     ：有输出但 T_uboot 内没到 U-Boot → 查 SD/eMMC、U-Boot 是否被破坏
- boot_incomplete：到了 U-Boot 但 T_login 内没到登录提示 → 查 rootfs/内核参数
"""
from __future__ import annotations

import re
import time
from typing import Callable, Optional

STAGE_WAITING = "waiting"
STAGE_UBOOT = "uboot"
STAGE_KERNEL = "kernel"
STAGE_USERSPACE = "userspace"
STAGE_BOOTED = "booted"
STAGE_TEST = "test"
STAGE_FAILED = "failed"

STAGE_LABELS = {
    STAGE_WAITING: "等待上电",
    STAGE_UBOOT: "U-Boot",
    STAGE_KERNEL: "内核启动",
    STAGE_USERSPACE: "用户态",
    STAGE_BOOTED: "启动完成",
    STAGE_TEST: "测试开始",
    STAGE_FAILED: "失败",
}

STAGE_PERCENT = {
    STAGE_WAITING: 0,
    STAGE_UBOOT: 25,
    STAGE_KERNEL: 55,
    STAGE_USERSPACE: 80,
    STAGE_BOOTED: 100,
    STAGE_TEST: 100,
}

STATUS_OK = "ok"
STATUS_NO_OUTPUT = "no_output"
STATUS_GARBLED = "garbled"
STATUS_BOOT_PANIC = "boot_panic"
STATUS_BOOT_STUCK = "boot_stuck"
STATUS_BOOT_INCOMPLETE = "boot_incomplete"

STATUS_HINTS = {
    STATUS_NO_OUTPUT: "20 秒内没有任何输出：检查 TX/RX 是否交叉、GND 共地、电平与供电，再确认 DUT 已上电",
    STATUS_GARBLED: "收到乱码：优先核对波特率（115200 / 1500000），再查线材与电平",
    STATUS_BOOT_PANIC: "启动过程中出现 panic：看最后 4KB log 里的首个报错（DDR/rootfs/内核参数）",
    STATUS_BOOT_STUCK: "有输出但没进 U-Boot：检查启动介质（SD/eMMC）与 U-Boot 是否损坏，必要时重刷 boot",
    STATUS_BOOT_INCOMPLETE: "进了 U-Boot 但没到登录提示：检查 kernel/rootfs 是否烧全、console 参数是否指向 UART0",
}

_UBOOT_RE = re.compile(r"U-Boot\s+\d|Board:\s|DRAM:\s+\d|Hit any key to stop", re.I)
_KERNEL_RE = re.compile(r"Starting kernel|Linux version|Booting Linux", re.I)
# 用户态启动标志（还没到登录提示）
_USERSPACE_RE = re.compile(r"systemd\[1\]|Welcome to|Buildroot", re.I)
# 登录提示：sophon login: / 通用 login: 行尾。命中即视为启动完成，
# 后续 SSH/OEM/test 检测再慢也不能判成 boot_incomplete。
_LOGIN_RE = re.compile(r"\bsophon\s+login\s*:|\blogin:\s*$|\blogin:\s", re.I)
_TEST_RE = re.compile(r"\[test\]\s*start|PT_TEST_START", re.I)
_PANIC_RE = re.compile(
    r"Kernel panic|Unable to mount root|No filesystem could mount|"
    r"FIT image is not found|Bad Linux .*FIT|Synchronous Abort|"
    r"ERROR: Boot loader failed", re.I)


def _printable_ratio(data: str) -> float:
    if not data:
        return 1.0
    good = sum(1 for ch in data if ch.isprintable() or ch in "\r\n\t")
    return good / len(data)


class BootTracker:
    """一个串口一个 tracker；线程不安全，由 SerialSession 在读线程里串行调用。"""

    def __init__(self, *, now: Callable[[], float] = time.monotonic,
                 no_output_seconds: float = 20.0,
                 uboot_deadline_seconds: float = 30.0,
                 login_deadline_seconds: float = 90.0,
                 garbled_ratio: float = 0.3):
        self._now = now
        self.no_output_seconds = float(no_output_seconds)
        self.uboot_deadline_seconds = float(uboot_deadline_seconds)
        self.login_deadline_seconds = float(login_deadline_seconds)
        self.garbled_ratio = float(garbled_ratio)
        self.started_at = now()
        self.first_rx_at: Optional[float] = None
        self.last_rx_at: Optional[float] = None
        self.stage = STAGE_WAITING
        self.status = STATUS_OK
        self.detail = ""
        self.test_progress = {"done": 0, "total": 0, "current": "", "failed": ""}
        self._bad_chars = 0
        self._total_chars = 0
        self._tail_lines: list[str] = []
        self._uboot_seen_at: Optional[float] = None

    # ---- 输入 -------------------------------------------------------------
    def feed(self, text: str) -> None:
        if not text:
            return
        now = self._now()
        if self.first_rx_at is None:
            self.first_rx_at = now
        self.last_rx_at = now
        self._total_chars += len(text)
        self._bad_chars += sum(
            1 for ch in text if not (ch.isprintable() or ch in "\r\n\t"))
        for line in text.replace("\r", "\n").split("\n"):
            line = line.strip()
            if line:
                self._tail_lines.append(line)
        if len(self._tail_lines) > 200:
            del self._tail_lines[: len(self._tail_lines) - 200]
        if self.status in (STATUS_BOOT_PANIC, STATUS_GARBLED):
            return  # 终态，不再改判

        # no_output / boot_stuck / boot_incomplete 是"等超时"得出的结论：
        # 后续真出现了更靠后的启动标记，说明板子只是慢/晚给电，必须恢复前进，
        # 否则一次迟到的输出会把整块板判死（现场实测踩过）。
        if self.status in (STATUS_NO_OUTPUT, STATUS_BOOT_STUCK,
                           STATUS_BOOT_INCOMPLETE):
            if self._marker_rank(text) > self._rank(self._last_good_stage):
                self.stage = self._last_good_stage
                self.status = STATUS_OK
                self.detail = ""
                self._uboot_seen_at = self._uboot_seen_at or now

        if _PANIC_RE.search(text):
            self._fail(STATUS_BOOT_PANIC)
            return

        if self.stage in (STAGE_WAITING, STAGE_UBOOT, STAGE_KERNEL,
                          STAGE_USERSPACE, STAGE_BOOTED):
            if self.stage == STAGE_WAITING and _UBOOT_RE.search(text):
                self._advance(STAGE_UBOOT)
                self._uboot_seen_at = now
            if _KERNEL_RE.search(text) and self._rank(STAGE_KERNEL) > self._rank(self.stage):
                self._advance(STAGE_KERNEL)
            if _USERSPACE_RE.search(text) and self._rank(STAGE_USERSPACE) > self._rank(self.stage):
                self._advance(STAGE_USERSPACE)
            if _LOGIN_RE.search(text) and self._rank(STAGE_BOOTED) > self._rank(self.stage):
                self._advance(STAGE_BOOTED)
            if _TEST_RE.search(text):
                self._advance(STAGE_TEST)

    def _marker_rank(self, text: str) -> int:
        """这段输出里最高能证明到哪个阶段（按关键字）。"""
        rank = self._rank(STAGE_WAITING)
        if _UBOOT_RE.search(text):
            rank = max(rank, self._rank(STAGE_UBOOT))
        if _KERNEL_RE.search(text):
            rank = max(rank, self._rank(STAGE_KERNEL))
        if _USERSPACE_RE.search(text):
            rank = max(rank, self._rank(STAGE_USERSPACE))
        if _LOGIN_RE.search(text):
            rank = max(rank, self._rank(STAGE_BOOTED))
        if _TEST_RE.search(text):
            rank = max(rank, self._rank(STAGE_TEST))
        return rank

    def mark_test_start(self) -> None:
        if self.stage != STAGE_FAILED:
            self._advance(STAGE_TEST)

    def set_test_progress(self, done: int, total: int, current: str = "",
                          failed: str = "") -> None:
        self.test_progress = {
            "done": max(0, int(done)), "total": max(0, int(total)),
            "current": current or "", "failed": failed or ""}

    # ---- 输出 -------------------------------------------------------------
    def snapshot(self) -> dict:
        self._check_timeouts()
        percent = STAGE_PERCENT.get(self.stage, 0)
        if self.stage == STAGE_FAILED:
            percent = self._percent_at_failure
        return {
            "stage": self.stage,
            "stage_label": STAGE_LABELS.get(self.stage, self.stage),
            "percent": percent,
            "boot_complete": self._rank(self.stage) >= self._rank(STAGE_BOOTED),
            "status": self.status,
            "hint": STATUS_HINTS.get(self.status, ""),
            "detail": self.detail,
            "first_rx_at": self.first_rx_at,
            "last_rx_at": self.last_rx_at,
            "test": dict(self.test_progress),
        }

    def last_lines(self, n: int = 40) -> list[str]:
        return self._tail_lines[-n:]

    # ---- 内部 -------------------------------------------------------------
    def _rank(self, stage: str) -> int:
        order = [STAGE_WAITING, STAGE_UBOOT, STAGE_KERNEL, STAGE_USERSPACE,
                 STAGE_BOOTED, STAGE_TEST]
        return order.index(stage) if stage in order else -1

    def _advance(self, stage: str) -> None:
        if self.stage == STAGE_FAILED:
            return
        if self._rank(stage) >= self._rank(self.stage):
            self.stage = stage

    @property
    def _percent_at_failure(self) -> int:
        return STAGE_PERCENT.get(self._last_good_stage, 0)

    def _fail(self, status: str) -> None:
        if self.stage == STAGE_FAILED:
            return
        self._last_good_stage = self.stage
        self.stage = STAGE_FAILED
        self.status = status
        self.detail = STATUS_HINTS.get(status, "")
        self.failed_at = self._now()

    def _check_timeouts(self) -> None:
        if self.status != STATUS_OK or self.stage in (STAGE_TEST,
                                                       STAGE_BOOTED):
            return
        now = self._now()
        if self.first_rx_at is None:
            if now - self.started_at >= self.no_output_seconds:
                self._fail(STATUS_NO_OUTPUT)
            return
        if self._total_chars and (
                self._bad_chars / self._total_chars) >= self.garbled_ratio:
            self._fail(STATUS_GARBLED)
            return
        if self.stage == STAGE_WAITING:
            if now - self.first_rx_at >= self.uboot_deadline_seconds:
                self._fail(STATUS_BOOT_STUCK)
            return
        if self.stage in (STAGE_UBOOT, STAGE_KERNEL, STAGE_USERSPACE):
            base = self._uboot_seen_at or self.first_rx_at
            if now - base >= self.login_deadline_seconds:
                self._fail(STATUS_BOOT_INCOMPLETE)

    _last_good_stage = STAGE_WAITING
