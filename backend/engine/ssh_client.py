"""SSH 客户端封装（基于 paramiko）"""
import paramiko
import logging
import math
import threading
import time
import os
import shlex
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class SSHClient:
    """SSH 客户端

    封装 paramiko 操作，提供：
    - 连接管理：connect(ip, user, password)
    - 命令执行：exec_cmd(cmd, timeout) -> str
    - 设备存活检测：is_ip_alive(ip) -> bool
    """

    def __init__(self):
        self._client: Optional[paramiko.SSHClient] = None
        self.ip: str = ""
        # 最近一次连接参数，用于断线后自动重连
        self._user: str = ""
        self._password: str = ""
        self._port: int = 22
        # stop 时置位：禁止 exec_cmd 自动重连/继续执行远端脚本
        self._aborted: bool = False
        # 并行步骤共用同一个 SSHClient：连接建立/重连/关闭必须串行化，
        # 但命令通道（channel）相互独立，可以并发执行。
        self._conn_lock = threading.RLock()
        # _client 指针与 _aborted 的短锁：abort 不能等 _conn_lock（可能正在
        # 建立连接），但换指针/置停止标记必须原子，避免停止后残留新连接。
        self._state_lock = threading.RLock()
        # 步骤级预算（线程本地）：executor 在步骤开始时写入截止时间，
        # 该步骤线程内所有 SSH 命令的本地/远端超时都不会超过它。
        self._step_local = threading.local()

    @property
    def is_aborted(self) -> bool:
        return self._aborted

    def abort(self) -> None:
        """立即中止本次连接：关闭通道，并禁止之后的自动重连。

        不等待 _conn_lock：自动重连可能正在做最长 10s 的 TCP 连接，
        停止操作不能被它拖住。连接线程在 connect 成功后会再次检查
        _aborted，发现已停止就自行关闭新连接。
        """
        self._aborted = True
        with self._state_lock:
            client = self._client
            self._client = None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    @property
    def is_connected(self) -> bool:
        with self._state_lock:
            client = self._client
        if client is None:
            return False
        try:
            transport = client.get_transport()
            return transport is not None and transport.is_active()
        except Exception:
            return False

    def connect(self, ip: str, user: str = "root", password: str = "", port: int = 22,
                timeout: int = 10, quiet: bool = False, _reconnect: bool = False) -> bool:
        """建立 SSH 连接（如果已有连接则先关闭，支持 reconnect）

        并行步骤共用一个实例时，所有连接切换都在 _conn_lock 内完成，
        避免多个线程同时重连互相关闭对方的新连接。
        """
        with self._conn_lock:
            # 显式 connect 视为重新开始，清除 abort 标记；
            # 自动重连不能把 stop 设置的 abort 清掉。
            with self._state_lock:
                if _reconnect and self._aborted:
                    return False
                if not _reconnect:
                    self._aborted = False
                # 先摘下旧连接（支持 reconnect 场景），在锁外关闭。
                old_client = self._client
                self._client = None
            if old_client is not None:
                try:
                    old_client.close()
                except Exception:
                    pass

            self.ip = ip
            # 记录连接参数，供 _try_reconnect 复用
            self._user = user
            self._password = password
            self._port = port
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            # 探测场景下抑制 paramiko 内部 transport 的 banner 错误日志
            _paramiko_transport_logger = logging.getLogger("paramiko.transport")
            _old_level = _paramiko_transport_logger.level
            if quiet:
                _paramiko_transport_logger.setLevel(logging.CRITICAL)
            try:
                client.connect(
                    ip, port=port, username=user, password=password,
                    timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
                )
                # 启用 keepalive 防止长时传输断连
                transport = client.get_transport()
                if transport:
                    transport.set_keepalive(30)
                # 连接期间可能已被 abort（停止测试）：不要保存新连接。
                with self._state_lock:
                    aborted = self._aborted
                    if not aborted:
                        self._client = client
                if aborted:
                    try:
                        client.close()
                    except Exception:
                        pass
                    return False
                logger.info(f"SSH 连接 {ip} 成功")
                return True
            except Exception as e:
                try:
                    client.close()
                except Exception:
                    pass
                self._client = None
                # 探测场景下连接失败属预期（网段内非板卡主机），quiet=True 时降为 debug
                (logger.debug if quiet else logger.error)(f"SSH 连接 {ip} 失败: {e}")
                return False
            finally:
                if quiet:
                    _paramiko_transport_logger.setLevel(_old_level)

    def _try_reconnect(self, timeout: int = 10) -> bool:
        """断线后尝试用最近一次连接参数重连（静默、单飞）"""
        with self._conn_lock:
            if self._aborted:
                return False
            # 等锁期间可能已有其他线程重连成功，直接复用。
            if self.is_connected:
                return True
            if not self.ip or not self._user:
                return False
            try:
                return self.connect(
                    self.ip, user=self._user, password=self._password,
                    port=self._port, timeout=timeout, quiet=True,
                    _reconnect=True,
                )
            except Exception as e:
                logger.warning(f"SSH 自动重连 {self.ip} 失败: {e}")
                return False

    def begin_step_budget(self, timeout: float) -> None:
        """标记当前线程的步骤截止时间（由 TestExecutor 在线程池中调用）。

        该步骤内每条 SSH 命令都会把远程 `timeout` 和本地等待收紧到
        剩余预算，步骤超时时不会再留下跑满自身长超时的远端脚本。
        """
        try:
            budget = float(timeout)
        except (TypeError, ValueError):
            budget = 0.0
        if budget > 0:
            self._step_local.deadline = time.monotonic() + budget
        else:
            self._step_local.deadline = None

    def end_step_budget(self) -> None:
        """清除当前线程的步骤截止时间。"""
        try:
            del self._step_local.deadline
        except AttributeError:
            pass

    def _effective_timeout(self, timeout) -> tuple:
        """返回 (实际超时秒数, 是否已超出步骤预算)。"""
        try:
            timeout_s = float(timeout)
        except (TypeError, ValueError):
            timeout_s = 0.0
        deadline = getattr(self._step_local, "deadline", None)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return 0.0, True
            timeout_s = min(timeout_s, remaining) if timeout_s > 0 else remaining
        return timeout_s, False

    def exec_cmd(self, cmd: str, timeout: int = 30, sudo: bool = False, sudo_password: str = "") -> tuple:
        """执行命令

        Returns:
            (stdout: str, stderr: str, exit_code: int)
        """
        if self._aborted:
            raise RuntimeError(f"SSH 连接 {self.ip} 已中止（测试已停止）")

        # 先看步骤预算：已超时就直接返回，连重连都不做，保证线程尽快退出。
        timeout_s, expired = self._effective_timeout(timeout)
        if expired:
            return "", "步骤执行超时，命令未执行", -1

        if not self.is_connected:
            reconnect_timeout = max(1, min(10, int(math.ceil(timeout_s)))) \
                if timeout_s > 0 else 10
            # _try_reconnect 内部会加锁并二次检查，多个并行步骤同时断线
            # 只会真正重连一次，不会互相覆盖连接。
            if not self._try_reconnect(timeout=reconnect_timeout):
                raise RuntimeError(f"SSH 未连接到 {self.ip}")

        # 重连/等锁可能消耗了步骤预算：命令执行前重新计算剩余时间。
        timeout_s, expired = self._effective_timeout(timeout)
        if expired:
            return "", "步骤执行超时，命令未执行", -1

        # 取当前连接快照：另一线程重连后 self._client 会变化，
        # 命令通道始终绑定到快照 client，避免用到半关闭的 transport。
        with self._state_lock:
            client = self._client
        if client is None:
            raise RuntimeError(f"SSH 未连接到 {self.ip}")

        # 远端也加一层 timeout：即使 SSH channel 被关闭/线程提前返回，
        # timeout 仍会在到点时杀掉远端命令进程组，避免留下孤儿脚本。
        # 传入步骤预算后，实际超时取「命令超时」与「步骤剩余时间」的较小值。
        guarded = cmd
        if timeout_s > 0:
            remote_s = max(1, int(math.ceil(timeout_s)))
            guarded = (f"timeout -k 5 {remote_s}s bash -c "
                       f"{shlex.quote(cmd)}")
        if sudo and sudo_password:
            cmd = f"echo '{sudo_password}' | sudo -S {guarded}"
        else:
            cmd = guarded

        reattempted = False
        while True:
            stdout = None
            channel = None
            try:
                if self._aborted:
                    raise RuntimeError(f"SSH 连接 {self.ip} 已中止（测试已停止）")
                stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout_s)
                channel = stdout.channel
                channel.settimeout(timeout_s)
                # recv_exit_status 本身没有超时：远端命令不退出会永久占住线程
                if not channel.status_event.wait(timeout_s):
                    # 只关自己的 channel，不能关共享的 transport：
                    # 并行步骤还在用同一连接的其他 channel。
                    # 远端已包了 GNU timeout，到点会杀远端进程组，
                    # 所以关闭 channel 不会留下孤儿脚本。
                    try:
                        channel.close()
                    except Exception:
                        pass
                    logger.error(f"SSH 命令执行超时({timeout_s:.1f}s) [{self.ip}]: {cmd[:120]}")
                    return "", f"命令执行超时({timeout_s:.1f}s)", -1
                exit_code = channel.recv_exit_status()
                stdout_str = stdout.read().decode(errors="ignore")
                stderr_str = stderr.read().decode(errors="ignore")
                return stdout_str, stderr_str, exit_code
            except Exception as e:
                logger.error(f"SSH 执行命令失败 [{self.ip}]: {e}")
                # 连接已断：重连一次后重试（仅重试一次）。
                # 若其他并行线程已重连成功（client 快照已过期），也重试一次。
                if not reattempted and not self._aborted:
                    if client is not self._client:
                        reattempted = True
                        with self._state_lock:
                            client = self._client
                        if client is not None:
                            continue
                    if not self.is_connected and self._try_reconnect():
                        reattempted = True
                        with self._state_lock:
                            client = self._client
                        if client is not None:
                            continue
                # 尝试关闭 channel 终止远程命令
                try:
                    if channel is not None:
                        channel.close()
                except Exception:
                    pass
                return "", str(e), -1

    def open_sftp(self) -> Optional[paramiko.SFTPClient]:
        """打开一个独立的 SFTP 通道（失败返回 None，不向外抛异常）。

        每次调用都新建 channel，不在 SSHClient 上缓存：
        并行步骤各用各的 SFTP，关闭时也不会影响其他步骤。
        """
        with self._state_lock:
            client = self._client
        if client is None:
            return None
        try:
            transport = client.get_transport()
            if transport is None or not transport.is_active():
                return None
            return client.open_sftp()
        except Exception as e:
            logger.error(f"打开 SFTP 通道失败 [{self.ip}]: {e}")
            return None

    def pipe_file_to_cmd(self, local_file: str, remote_cmd: str, timeout: int = 600,
                         on_progress: callable = None) -> tuple:
        """将本地文件通过 stdin 管道传输到远程命令（不占用磁盘空间）

        用于场景：本地上传 tgz 并通过 tar 解压，无需在设备上存储 tgz 文件。

        Args:
            local_file: 本地文件路径
            remote_cmd: 远程命令（从 stdin 读取数据）
            timeout: 超时时间（秒）
            on_progress: 进度回调，签名: (bytes_sent: int, total_bytes: int) -> None

        Returns:
            (stdout: str, stderr: str, exit_code: int)
        """
        if not self.is_connected:
            raise RuntimeError(f"SSH 未连接到 {self.ip}")

        import os as _os
        total_bytes = _os.path.getsize(local_file)

        with self._state_lock:
            client = self._client
        if client is None:
            raise RuntimeError(f"SSH 未连接到 {self.ip}")

        try:
            stdin, stdout, stderr = client.exec_command(remote_cmd, timeout=timeout)
            with open(local_file, "rb") as f:
                chunk_size = 1024 * 1024  # 1MB chunks
                total = 0
                last_report_pct = -1
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    stdin.write(chunk)
                    total += len(chunk)
                    # 每 5% 报告一次进度，让 Web/Qt 进度条平滑推进
                    pct = int(total * 100 / total_bytes) if total_bytes else 100
                    if pct >= last_report_pct + 5:
                        last_report_pct = pct
                        logger.info(f"管道传输进度: {total / 1024**2:.0f} MB / {total_bytes / 1024**2:.0f} MB ({pct}%)")
                        if on_progress:
                            on_progress(total, total_bytes)
            stdin.close()
            stdin.channel.shutdown_write()
            logger.info(f"管道传输完成: {total / 1024**2:.0f} MB")
            if on_progress:
                on_progress(total, total_bytes)
            exit_code = stdout.channel.recv_exit_status()
            stdout_str = stdout.read().decode(errors="ignore")
            stderr_str = stderr.read().decode(errors="ignore")
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            logger.error(f"管道传输失败: {e}")
            return "", str(e), -1

    def upload_file(self, local_file: str, remote_file: str) -> bool:
        """通过 SFTP 上传单个文件到远程设备

        Args:
            local_file: 本地文件路径
            remote_file: 远程文件路径

        Returns:
            是否上传成功
        """
        sftp = self.open_sftp()
        if not sftp:
            logger.error("SFTP 通道不可用")
            return False

        try:
            logger.info(f"SFTP 上传单文件: {local_file} -> {remote_file}")
            sftp.put(local_file, remote_file)
            return True
        except Exception as e:
            logger.error(f"SFTP 上传单文件失败: {e}")
            return False
        finally:
            try:
                sftp.close()
            except Exception:
                pass

    def upload_directory(self, local_dir: str, remote_dir: str) -> bool:
        """通过 SFTP 上传整个目录到远程设备

        Args:
            local_dir: 本地目录路径
            remote_dir: 远程目录路径

        Returns:
            是否上传成功
        """
        sftp = self.open_sftp()
        if not sftp:
            logger.error("SFTP 通道不可用")
            return False

        local_path = Path(local_dir)
        if not local_path.is_dir():
            logger.error(f"本地目录不存在: {local_dir}")
            return False

        try:
            # 递归创建远程目录并上传文件
            for root, dirs, files in os.walk(str(local_path)):
                rel_root = Path(root).relative_to(local_path)
                remote_root = str(Path(remote_dir) / rel_root) if str(rel_root) != "." else remote_dir

                # 创建远程目录
                try:
                    sftp.stat(remote_root)
                except FileNotFoundError:
                    sftp.mkdir(remote_root)

                for fname in files:
                    local_file = str(Path(root) / fname)
                    remote_file = str(Path(remote_root) / fname)
                    logger.info(f"SFTP 上传: {local_file} -> {remote_file}")
                    sftp.put(local_file, remote_file)

            logger.info(f"目录上传完成: {local_dir} -> {remote_dir}")
            return True
        except Exception as e:
            logger.error(f"SFTP 上传失败: {e}")
            return False
        finally:
            try:
                sftp.close()
            except Exception:
                pass

    def exec_cmd_remote(self, cmd: str, timeout: int = 30, sudo: bool = False, sudo_password: str = "") -> tuple:
        """执行远程命令（exec_cmd 的别名，用于 upload 步骤中的后续命令）"""
        return self.exec_cmd(cmd, timeout=timeout, sudo=sudo, sudo_password=sudo_password)

    def close(self):
        """关闭连接（串行化，避免与自动重连互相覆盖）"""
        with self._conn_lock:
            with self._state_lock:
                client = self._client
                self._client = None
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
        logger.info(f"SSH 连接 {self.ip} 已关闭")

    @staticmethod
    def is_ssh_alive(ip: str, timeout: int = 1) -> bool:
        """检测 22 端口是否开放（比 ping 更贴近"是不是可 SSH 的设备"）"""
        import socket
        try:
            with socket.create_connection((ip, 22), timeout=timeout):
                return True
        except Exception:
            return False

    @staticmethod
    def is_ip_alive(ip: str, timeout: int = 3) -> bool:
        """检测 IP 是否可达"""
        import subprocess
        try:
            result = subprocess.run(
                ["ping", "-c", "1", "-W", str(timeout), ip],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return result.returncode == 0
        except Exception:
            return False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
