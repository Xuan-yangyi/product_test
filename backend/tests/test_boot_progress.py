"""启动进度 / 卡死判定（P2）。

这里锁的是口径，不是实现：
- 进度只前进不回退，重复打印不抖动；
- 20s 无字节 → no_output；
- 有输出但迟迟不进 U-Boot → boot_stuck；
- 进了 U-Boot 但迟迟不到登录 → boot_incomplete；
- panic 立即失败，并停在失败前已达到的进度。
"""
from __future__ import annotations

from backend.services.production.boot_progress import BootTracker


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def tick(self, seconds: float):
        self.t += seconds


def make(**kw) -> tuple[BootTracker, Clock]:
    clock = Clock()
    return BootTracker(now=clock, **kw), clock


def test_clean_boot_advances_monotonically():
    tracker, clock = make()
    tracker.feed("U-Boot 2022.10 (Dec 20 2026)\r\nBoard: CV84X6  DRAM: 8 GiB\r\n")
    assert tracker.snapshot()["percent"] == 25
    clock.tick(2)
    tracker.feed("Starting kernel ...\r\n")
    assert tracker.snapshot()["percent"] == 55
    clock.tick(5)
    tracker.feed("[    3.21] Linux version 5.10.4\r\n")
    assert tracker.snapshot()["percent"] == 55  # 不回退
    clock.tick(5)
    tracker.feed("sophon login: ")
    snap = tracker.snapshot()
    # 命中 sophon login 登录提示即视为启动完成（不等到 test 标记）
    assert snap["percent"] == 100
    assert snap["stage"] == "booted"
    assert snap["stage_label"] == "启动完成"
    assert snap["boot_complete"] is True
    assert snap["status"] == "ok"
    tracker.mark_test_start()
    snap = tracker.snapshot()
    assert snap["percent"] == 100
    assert snap["stage"] == "test"
    assert snap["status"] == "ok"


def test_sophon_login_boot_complete_no_boot_incomplete_timeout():
    """登录提示出现后，后续检测再慢也不能判成启动未完成。"""
    tracker, clock = make(login_deadline_seconds=90)
    tracker.feed("U-Boot 2022.10\r\nStarting kernel ...\r\n")
    clock.tick(5)
    tracker.feed("sophon login: ")
    clock.tick(1000)
    snap = tracker.snapshot()
    assert snap["status"] == "ok"
    assert snap["stage"] == "booted"
    assert snap["stage_label"] == "启动完成"
    assert snap["percent"] == 100
    assert snap["boot_complete"] is True
    # 登录后再出现普通输出来不能回退或改判
    tracker.feed("login incorrect\r\n")
    clock.tick(500)
    snap = tracker.snapshot()
    assert snap["status"] == "ok"
    assert snap["stage"] == "booted"


def test_userspace_without_login_still_times_out():
    tracker, clock = make(login_deadline_seconds=90)
    tracker.feed("U-Boot 2022.10\r\n")
    clock.tick(5)
    tracker.feed("Welcome to Buildroot\r\n")
    snap = tracker.snapshot()
    assert snap["stage"] == "userspace"
    assert snap["percent"] == 80
    assert snap["boot_complete"] is False
    clock.tick(100)
    snap = tracker.snapshot()
    assert snap["status"] == "boot_incomplete"


def test_no_output_after_timeout():
    tracker, clock = make(no_output_seconds=20)
    assert tracker.snapshot()["status"] == "ok"
    clock.tick(21)
    snap = tracker.snapshot()
    assert snap["status"] == "no_output"
    assert snap["stage"] == "failed"
    assert "TX/RX" in snap["hint"]


def test_output_but_never_reaches_uboot():
    tracker, clock = make(uboot_deadline_seconds=30)
    tracker.feed("random boot noise\r\n")
    clock.tick(10)
    assert tracker.snapshot()["status"] == "ok"
    clock.tick(21)
    snap = tracker.snapshot()
    assert snap["status"] == "boot_stuck"
    assert "U-Boot" in snap["hint"]


def test_uboot_but_no_login():
    tracker, clock = make(login_deadline_seconds=90)
    tracker.feed("U-Boot 2022.10\r\n")
    clock.tick(30)
    tracker.feed("Starting kernel ...\r\n")
    clock.tick(61)
    snap = tracker.snapshot()
    assert snap["status"] == "boot_incomplete"
    assert snap["percent"] == 55  # 停在失败前进到的阶段


def test_panic_fails_fast():
    tracker, clock = make()
    tracker.feed("U-Boot 2022.10\r\nStarting kernel ...\r\n")
    tracker.feed("Kernel panic - not syncing: VFS: Unable to mount root fs\r\n")
    snap = tracker.snapshot()
    assert snap["status"] == "boot_panic"
    assert snap["stage"] == "failed"
    assert snap["percent"] == 55
    clock.tick(1000)  # 不会被后续超时改写
    assert tracker.snapshot()["status"] == "boot_panic"


def test_garbled_detected():
    tracker, clock = make(garbled_ratio=0.3)
    tracker.feed("\x00\xff\xfe\x01\x02\x03" * 20)
    snap = tracker.snapshot()
    assert snap["status"] == "garbled"
    assert "波特率" in snap["hint"]


def test_last_lines_bounded():
    tracker, _ = make()
    for i in range(500):
        tracker.feed(f"line {i}\r\n")
    assert len(tracker.last_lines()) <= 40
    assert len(tracker._tail_lines) <= 200  # noqa: SLF001 - 缓冲上限是契约


def test_no_output_recovers_when_log_arrives_late():
    """现场实测：迟到的启动 log 不能一直被 no_output 判死。"""
    tracker, clock = make(no_output_seconds=20)
    clock.tick(21)
    assert tracker.snapshot()["status"] == "no_output"
    tracker.feed("U-Boot 2021.10-00200-g392dcfa4a3\r\nDRAM:  1022 MiB\r\n")
    snap = tracker.snapshot()
    assert snap["status"] == "ok"
    assert snap["stage"] == "uboot"
    assert snap["percent"] == 25
    tracker.feed("Starting kernel ...\r\n")
    assert tracker.snapshot()["percent"] == 55


def test_boot_stuck_recovers_when_uboot_appears_later():
    tracker, clock = make(uboot_deadline_seconds=30)
    tracker.feed("early noise\r\n")
    clock.tick(31)
    assert tracker.snapshot()["status"] == "boot_stuck"
    tracker.feed("U-Boot 2021.10\r\n")
    snap = tracker.snapshot()
    assert snap["status"] == "ok"
    assert snap["stage"] == "uboot"


def test_panic_never_recovers():
    tracker, clock = make()
    tracker.feed("Kernel panic - not syncing\r\n")
    clock.tick(100)
    tracker.feed("U-Boot 2021.10\r\n")
    snap = tracker.snapshot()
    assert snap["status"] == "boot_panic"
    assert snap["stage"] == "failed"
