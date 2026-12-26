"""串口操作封装（适配器模式，封装现有 ops/common_ops.py 的串口操作）"""
import serial
import serial.tools.list_ports
import threading
import time
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class SerialClient:
    """串口客户端

    封装 pyserial 操作，提供：
    - 串口扫描：scan_ports() -> list[dict]
    - 命令发送：send_cmd(cmd, timeout) -> str
    - 适配现有 ops 模块的串口发送逻辑
    """

    # 输出缓冲上限：超过后只保留首 4KB + 尾部 252KB，避免内存无限增长
    MAX_OUTPUT_BYTES = 256 * 1024
    HEAD_KEEP_BYTES = 4 * 1024
    TRUNCATE_MARK = b"\n...[output truncated]...\n"

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 3.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._ser: Optional[serial.Serial] = None
        # 步骤级预算（线程本地）：executor 在步骤开始时写入截止时间，
        # 串口等待不会超过步骤剩余时间，步骤超时后线程能尽快退出。
        self._step_local = threading.local()

    def begin_step_budget(self, timeout: float) -> None:
        try:
            budget = float(timeout)
        except (TypeError, ValueError):
            budget = 0.0
        if budget > 0:
            self._step_local.deadline = time.monotonic() + budget
        else:
            self._step_local.deadline = None

    def end_step_budget(self) -> None:
        try:
            del self._step_local.deadline
        except AttributeError:
            pass

    def _effective_timeout(self, timeout: float) -> float:
        """把等待时间收紧到步骤剩余预算，已超时返回 0。"""
        deadline = getattr(self._step_local, "deadline", None)
        if deadline is None:
            return timeout
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return 0
        return min(timeout, remaining) if timeout > 0 else remaining

    @property
    def is_open(self) -> bool:
        return self._ser is not None and self._ser.is_open

    def open(self) -> bool:
        """打开串口（支持 /dev/ttyUSB0 与 socket://host:port 两种写法）"""
        try:
            # serial_for_url 对普通设备路径等价于 Serial，同时支持 socket:// 串口服务器
            self._ser = serial.serial_for_url(
                self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
            )
            logger.info(f"串口 {self.port} 已打开")
            return True
        except serial.SerialException as e:
            logger.error(f"打开串口 {self.port} 失败: {e}")
            return False

    def close(self) -> bool:
        """关闭串口（异常时吞掉并把句柄置 None）"""
        ser = self._ser
        self._ser = None
        if ser is None:
            return True
        try:
            if ser.is_open:
                ser.close()
                logger.info(f"串口 {self.port} 已关闭")
            return True
        except (serial.SerialException, OSError) as e:
            logger.error(f"关闭串口 {self.port} 失败: {e}")
            return False

    def _append_output(self, buf: bytearray, chunk: bytes) -> None:
        """追加输出，超过上限时保留首尾并插入截断标记"""
        buf += chunk
        if len(buf) > self.MAX_OUTPUT_BYTES:
            head = bytes(buf[:self.HEAD_KEEP_BYTES])
            tail = bytes(buf[-(self.MAX_OUTPUT_BYTES - self.HEAD_KEEP_BYTES):])
            buf[:] = head + self.TRUNCATE_MARK + tail

    def _reset_input(self):
        """发送命令前清空输入缓冲，避免残留数据干扰"""
        if self._ser is None:
            return
        try:
            self._ser.reset_input_buffer()
        except (AttributeError, serial.SerialException, OSError):
            pass

    def _write_line(self, text: str) -> bool:
        """写一行命令，异常时置空句柄并返回 False"""
        if self._ser is None:
            return False
        try:
            self._ser.write(f"{text}\n".encode())
            return True
        except (serial.SerialException, OSError) as e:
            logger.error(f"串口 {self.port} 写入失败: {e}")
            self._ser = None
            return False

    def send_cmd(self, cmd: str, timeout: float = 30.0, wait_str: str = "/ #") -> str:
        """发送命令并等待响应

        Args:
            cmd: 要发送的命令
            timeout: 超时时间（秒）
            wait_str: 等待的结束标志字符串

        Returns:
            命令输出结果（串口异常时返回已获得的数据）
        """
        if not self.is_open:
            raise RuntimeError(f"串口 {self.port} 未打开")

        timeout = self._effective_timeout(timeout)
        if timeout <= 0:
            return ""
        self._reset_input()
        try:
            self._ser.timeout = timeout
        except (serial.SerialException, OSError) as e:
            logger.error(f"串口 {self.port} 设置超时失败: {e}")
            self._ser = None
            return ""
        if not self._write_line(cmd):
            return ""
        time.sleep(0.1)

        wait_bytes = wait_str.encode()
        output = bytearray()
        start_time = time.time()
        while time.time() - start_time < timeout:
            if self._ser is None:
                break
            try:
                waiting = self._ser.in_waiting
                if waiting:
                    self._append_output(output, self._ser.read(waiting))
                    if wait_bytes in output:
                        break
            except (serial.SerialException, OSError) as e:
                logger.error(f"串口 {self.port} 读取失败: {e}")
                self._ser = None
                break
            time.sleep(0.05)

        return output.decode(errors="ignore")

    def send_cmd_interactive(self, cmd: str, prompts: dict, timeout: float = 30.0) -> str:
        """发送命令并根据提示自动交互

        prompts: {"prompt_text": "response_text", ...}
        """
        if not self.is_open:
            raise RuntimeError(f"串口 {self.port} 未打开")

        timeout = self._effective_timeout(timeout)
        if timeout <= 0:
            return ""
        self._reset_input()
        try:
            self._ser.timeout = timeout
        except (serial.SerialException, OSError) as e:
            logger.error(f"串口 {self.port} 设置超时失败: {e}")
            self._ser = None
            return ""
        if not self._write_line(cmd):
            return ""
        time.sleep(0.1)

        output = bytearray()
        start_time = time.time()
        while time.time() - start_time < timeout:
            if self._ser is None:
                break
            try:
                waiting = self._ser.in_waiting
                if waiting:
                    self._append_output(output, self._ser.read(waiting))
                    for prompt, response in prompts.items():
                        if prompt.encode() in output and response.encode() not in output:
                            if not self._write_line(response):
                                break
                            time.sleep(0.2)
                            break
                    if b"/ #" in output:
                        break
            except (serial.SerialException, OSError) as e:
                logger.error(f"串口 {self.port} 读取失败: {e}")
                self._ser = None
                break
            time.sleep(0.05)

        return output.decode(errors="ignore")

    @staticmethod
    def scan_ports() -> list:
        """扫描可用串口"""
        ports = []
        for port in serial.tools.list_ports.comports():
            ports.append({
                "port": port.device,
                "description": port.description,
                "hwid": port.hwid,
                "vid": port.vid,
                "pid": port.pid,
                "in_use": False,
            })
        return ports
