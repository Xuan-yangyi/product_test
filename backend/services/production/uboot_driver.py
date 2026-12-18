"""u-boot 串口驱动：等提示符、逐条执行指令、抓取回显与 md5。

指令序列来自配置（硬件同事后续提供真实指令），支持变量替换：
`${device_ip}` `${server_ip}` `${firmware_file}` `${firmware_md5}` `${oem_md5}` 等。
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable, Optional

try:
    import serial
except Exception:      # 没装 pyserial 时不影响其它功能，只是不能用串口
    serial = None


class UbootError(RuntimeError):
    pass


class UbootDriver:
    def __init__(self, port: str, baudrate: int = 115200,
                 log_path: Optional[Path] = None,
                 on_log: Optional[Callable[[str], None]] = None):
        self.port = port
        self.baudrate = baudrate
        self.log_path = log_path
        self._on_log = on_log
        self._ser = None
        self._buf = ""

    # ------------------------------------------------------------ 基础
    def open(self) -> None:
        if serial is None:
            raise UbootError("未安装 pyserial，无法使用串口")
        # 支持 /dev/ttyUSB0 与 socket://host:port（盒子内核没有 CP210x 时用串口服务器转发）
        is_url = "://" in self.port
        if not is_url and not Path(self.port).exists():
            raise UbootError(f"串口不存在: {self.port}")
        self._ser = serial.serial_for_url(self.port, self.baudrate, timeout=0.2)
        self._log(f"[serial] 打开 {self.port} @ {self.baudrate}")

    def close(self) -> None:
        if self._ser:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def _log(self, text: str) -> None:
        if self._on_log:
            try:
                self._on_log(text)
            except Exception:
                pass
        if self.log_path:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(text + "\n")
            except Exception:
                pass

    def _read_available(self) -> str:
        if not self._ser:
            return ""
        try:
            data = self._ser.read(self._ser.in_waiting or 1)
        except Exception:
            return ""
        if not data:
            return ""
        text = data.decode("utf-8", "replace")
        self._buf = (self._buf + text)[-20000:]      # 只留最近 20KB 供匹配
        for line in text.splitlines():
            line = line.rstrip()
            if line:
                self._log(line)
        return text

    # ------------------------------------------------------------ 交互
    def wait_for(self, pattern: str, timeout: float, poke_every: float = 0,
                 should_stop: Optional[Callable[[], bool]] = None,
                 fatal_regex: str = "", idle_timeout: float = 0) -> tuple[bool, str]:
        """等串口输出匹配正则；返回 (是否命中, 命中位置前的文本)。

        poke_every > 0 时周期性发一个回车：u-boot 的提示符只在它自己打印的那一刻出现，
        如果平台是在提示符之后才打开串口（现场很常见），不回敲就永远等不到。
        should_stop 用于中止请求，每轮检查一次。
        fatal_regex 命中时立刻抛错：设备已经报了明确失败（加载失败/写盘失败/FIT 找不到
        配置），再等下去只会白等到超时，必须和「卡住不动」区分开。
        """
        rx = re.compile(pattern)
        frx = re.compile(fatal_regex) if fatal_regex else None
        deadline = time.time() + timeout
        last_poke = time.time()
        last_data = time.time()
        while time.time() < deadline:
            if should_stop and should_stop():
                return False, self._buf
            text = self._read_available()
            if text:
                last_data = time.time()
            if frx:
                fm = frx.search(self._buf)
                if fm:
                    raise UbootError(f"设备报错：{fm.group(0)}")
            if idle_timeout and time.time() - last_data > idle_timeout:
                # 有明确的「卡死」判定：长时间没有任何串口输出，不能一直等到总超时
                raise UbootError(f"串口 {int(idle_timeout)}s 无任何输出（疑似卡死/掉电）")
            m = rx.search(self._buf)
            if m:
                return True, self._buf[:m.end()]
            if poke_every and time.time() - last_poke >= poke_every:
                last_poke = time.time()
                try:
                    if self._ser:
                        self._ser.write(b"\r")
                        self._ser.flush()
                except Exception:
                    pass
            time.sleep(0.1)
        return False, self._buf

    def send(self, cmd: str) -> None:
        if not self._ser:
            raise UbootError("串口未打开")
        self._log(f"[cmd] {cmd}")
        self._buf = ""
        self._ser.write((cmd + "\r").encode())
        self._ser.flush()

    def run_sequence(self, commands: list[str], variables: dict,
                     prompt_regex: str, cmd_timeout: float,
                     md5_regex: str = "", expected_md5: str = "",
                     last_marker: str = "",
                     should_stop: Optional[Callable[[], bool]] = None,
                     fatal_regex: str = "", idle_timeout: float = 0) -> list[dict]:
        """逐条执行指令，中途抓 md5 与期望比对。

        最后一条通常是「升级固件」，它执行完会直接重启、不会再回到提示符，
        所以最后一条只按 `last_marker`（如升级完成/重启日志）判，或者干脆不等待，
        交给下一步的启动检测。

        配了 md5_regex + expected_md5 却整轮都没抓到 → 直接失败（不能静默放行）。
        """
        results = []
        md5_checked = False
        for idx, raw in enumerate(commands):
            if should_stop and should_stop():
                raise UbootError("已中止")
            is_last = (idx == len(commands) - 1)
            cmd = _render(raw, variables)
            self.send(cmd)

            if is_last and not last_marker:
                results.append({"cmd": cmd, "ok": True, "note": "末条指令不等待提示符"})
                continue

            pattern = last_marker if (is_last and last_marker) else prompt_regex
            ok, _ = self.wait_for(pattern, cmd_timeout, should_stop=should_stop,
                                  fatal_regex=fatal_regex, idle_timeout=idle_timeout)
            results.append({"cmd": cmd, "ok": ok})
            if not ok:
                raise UbootError(f"指令超时（{cmd_timeout}s 未匹配 {pattern}）: {cmd}")

            if md5_regex and expected_md5:
                m = re.search(md5_regex, self._buf, re.IGNORECASE)
                if m:
                    found = m.group(1).lower()
                    if found != expected_md5.lower():
                        raise UbootError(
                            f"u-boot 侧 md5 不符：设备 {found} / 本地 {expected_md5}")
                    results[-1]["md5_ok"] = True
                    md5_checked = True
                    self._log(f"[verify] u-boot md5 一致: {found}")
        if md5_regex and expected_md5 and not md5_checked:
            raise UbootError(
                "配置了 md5 校验但整轮未从 u-boot 回显中抓到 md5（检查指令里是否有 hash 输出）")
        return results


def _render(template: str, variables: dict) -> str:
    out = template
    for k, v in variables.items():
        out = out.replace("${" + k + "}", str(v))
    return out


def scan_ports() -> list[str]:
    if serial is None:
        return []
    try:
        from serial.tools import list_ports
        return [p.device for p in list_ports.comports()]
    except Exception:
        return []
