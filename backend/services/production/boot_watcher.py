"""重启后判定设备是否正常进入系统，并顺带记录 MCU 串口输出。"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from .uboot_driver import UbootDriver, UbootError


def wait_ready(port: str, baudrate: int, ready_regex: str, timeout: float,
               log_path: Optional[Path] = None,
               on_log: Optional[Callable[[str], None]] = None,
               should_stop: Optional[Callable[[], bool]] = None,
               fatal_regex: str = "", idle_timeout: float = 0) -> tuple[bool, str]:
    """盯着 SOC 串口，直到出现就绪标记（登录提示/命令提示符）。

    fatal_regex 命中（如 FIT 配置缺失、kernel panic）立刻返回失败，不再干等超时。
    """
    drv = UbootDriver(port, baudrate, log_path=log_path, on_log=on_log)
    try:
        drv.open()
        ok, text = drv.wait_for(ready_regex, timeout, should_stop=should_stop,
                                fatal_regex=fatal_regex, idle_timeout=idle_timeout)
        return ok, text
    except UbootError as e:
        if on_log:
            on_log(f"[boot] {e}")
        return False, str(e)
    finally:
        drv.close()


class McuRecorder:
    """MCU 串口在后台持续读，输出进日志；流程结束停掉。"""

    def __init__(self, port: str, baudrate: int,
                 on_log: Optional[Callable[[str], None]] = None):
        self.port = port
        self.baudrate = baudrate
        self._on_log = on_log
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.lines: list[str] = []

    def start(self) -> None:
        if "://" not in self.port and not Path(self.port).exists():
            if self._on_log:
                self._on_log(f"[mcu] 串口不存在，跳过: {self.port}")
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="mcu-recorder")
        self._thread.start()

    def _run(self) -> None:
        drv = UbootDriver(self.port, self.baudrate)
        try:
            drv.open()
        except UbootError as e:
            if self._on_log:
                self._on_log(f"[mcu] {e}")
            return
        try:
            while not self._stop.is_set():
                text = drv._read_available()
                if text:
                    for line in text.splitlines():
                        if line.strip():
                            self.lines.append(line.strip())
                            if self._on_log:
                                self._on_log(f"[mcu] {line.strip()}")
                else:
                    time.sleep(0.2)
        finally:
            drv.close()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
