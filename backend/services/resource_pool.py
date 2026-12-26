"""资源池管理

管理串口资源的并发访问，防止多个测试任务同时使用同一个串口。
使用 asyncio.Lock 实现。
"""
import asyncio
import errno
import logging
import os
from typing import Dict, Optional
from ..engine.serial_client import SerialClient

logger = logging.getLogger(__name__)


class ResourcePool:
    """串口资源池

    管理串口资源的分配和释放，确保同一串口不会被多个测试任务同时使用。
    """

    def __init__(self):
        self._locks: Dict[str, asyncio.Lock] = {}
        self._clients: Dict[str, SerialClient] = {}
        self._in_use: Dict[str, bool] = {}

    @staticmethod
    def _serial_process_holders(port: str) -> list:
        """返回打开着该串口设备的进程 PID 列表（best-effort）。

        pyserial 的 exclusive=True 在部分版本/内核上不会设置 TIOCEXCL，
        被 console/getty 占用的 ttyS0 仍能被 root 打开。这里直接扫
        /proc/<pid>/fd，平台以 root 运行时可看到所有进程的 fd。
        """
        try:
            real = os.path.realpath(port)
        except OSError:
            return []
        holders = []
        try:
            pids = [n for n in os.listdir("/proc") if n.isdigit()]
        except OSError:
            return []
        for pid in pids:
            fd_dir = f"/proc/{pid}/fd"
            try:
                fds = os.listdir(fd_dir)
            except OSError:
                continue
            for fd in fds:
                try:
                    if os.path.realpath(os.path.join(fd_dir, fd)) == real:
                        holders.append(int(pid))
                        break
                except OSError:
                    continue
        return holders

    @staticmethod
    def _kernel_console_devices() -> set:
        """从 /proc/consoles 读取内核当前占用的 console 设备名。"""
        try:
            with open("/proc/consoles", "r") as f:
                return {line.split()[0] for line in f if line.strip()}
        except OSError:
            return set()

    def serial_port_error(self, port: str) -> str:
        """E-03：启动前精确识别串口不存在/被占用，返回错误文案。

        返回空串表示可用。只做探测，不占用锁；真正分配仍走 acquire_serial。
        socket:// 串口服务器不做本机设备节点探测，交给 acquire 阶段。
        """
        port = str(port or "").strip()
        if not port or port.startswith("socket://"):
            return ""
        if port in self._clients:
            return f"串口被占用: {port}"
        if not os.path.exists(port):
            return f"串口不存在: {port}"
        # 内核 console（如 /dev/ttyS0）即使 root 也可能打开成功，先按
        # /proc/consoles 判断；再扫 /proc/*/fd 找持有该设备的进程。
        if os.path.basename(port) in self._kernel_console_devices():
            return f"串口被占用: {port}"
        if self._serial_process_holders(port):
            return f"串口被占用: {port}"
        # 非阻塞探测：root 打开可能成功，但至少能识别 EACCES/EBUSY；
        # 不再用 pyserial exclusive 长时间阻塞。
        try:
            fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            os.close(fd)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EBUSY, errno.EPERM):
                return f"串口被占用: {port}"
            return f"串口不可用: {port}（{e}）"
        return ""

    async def acquire_serial(self, port: str, baudrate: int = 115200) -> Optional[SerialClient]:
        """获取串口资源

        如果串口已被占用，等待释放。

        Args:
            port: 串口设备路径，如 /dev/ttyUSB0
            baudrate: 波特率

        Returns:
            SerialClient 实例，如果获取失败或端口已被占用返回 None
        """
        if port not in self._locks:
            self._locks[port] = asyncio.Lock()

        # 同一端口已有 client 时不覆盖，直接拒绝（锁由持有者持有到 release）
        if port in self._clients:
            logger.warning(f"串口 {port} 已被占用，拒绝重复分配")
            return None

        try:
            acquired = await asyncio.wait_for(
                self._locks[port].acquire(),
                timeout=30.0
            )
        except asyncio.TimeoutError:
            logger.error(f"获取串口 {port} 锁超时")
            return None

        if not acquired:
            logger.error(f"获取串口 {port} 锁失败")
            return None

        # 锁必须持有到 release_serial，否则多个任务会同时打开同一个串口
        try:
            client = SerialClient(port, baudrate)
            if not client.open():
                self._locks[port].release()
                return None
            self._clients[port] = client
            self._in_use[port] = True
            logger.info(f"串口 {port} 已分配")
            return client
        except Exception as e:
            if self._locks[port].locked():
                self._locks[port].release()
            logger.error(f"分配串口 {port} 失败: {e}")
            return None

    def release_serial(self, port: str):
        """释放串口资源

        close() 失败也必须释放锁，否则串口永久不可用；
        但未持有该端口时不做任何释放，避免误放他人持有的锁。
        """
        client = self._clients.get(port)
        if client is None:
            logger.warning(f"串口 {port} 未持有，忽略释放请求")
            return

        try:
            client.close()
        except Exception as e:
            logger.warning(f"关闭串口 {port} 失败（继续释放锁）: {e}")
        finally:
            self._clients.pop(port, None)
        self._in_use[port] = False
        lock = self._locks.get(port)
        if lock and lock.locked():
            try:
                lock.release()
            except RuntimeError:
                pass  # 锁可能已被释放
        logger.info(f"串口 {port} 已释放")

    def get_available_ports(self) -> list:
        """获取所有可用串口"""
        ports = SerialClient.scan_ports()
        for port_info in ports:
            port_info["in_use"] = self._in_use.get(port_info["port"], False)
        return ports

    def get_usage_status(self) -> dict:
        """获取资源使用状态"""
        total = len(self._locks)
        used = sum(1 for v in self._in_use.values() if v)
        return {
            "total_managed_ports": total,
            "ports_in_use": used,
            "ports_available": total - used,
            "details": {
                port: {"in_use": self._in_use.get(port, False)}
                for port in self._locks
            },
        }
