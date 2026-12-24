"""内置只读 TFTP 服务（UDP 69）。

为什么自己写而不装 tftpd-hpa：
- 产线盒子可能没有外网，装包不可靠；
- 传输事件（文件名/字节数/耗时/对端）要能直接进平台日志和页面。

实现要点：
- 只响应 RRQ（读请求），不提供写；
- 支持 `blksize` / `tsize` 协商（u-boot 会用），否则 1GB 固件包按 512B/块传输不可用；
- 根目录可切换：每次生产流程把 OEM.txt + 固件软链放进会话目录，避免暴露整个固件目录；
- 同一时刻允许多个并发传输（每个 RRQ 一个线程），支持多工位同时刷机；
"""
from __future__ import annotations

import logging
import os
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

OP_RRQ, OP_WRQ, OP_DATA, OP_ACK, OP_ERROR, OP_OACK = 1, 2, 3, 4, 5, 6

DEFAULT_BLKSIZE = 512
MAX_BLKSIZE = 65464
ACK_TIMEOUT = 3.0
MAX_RETRY = 5
# RFC 7440 windowsize：一次连发 N 块、只等窗口末尾的 ACK，避免逐块往返
MAX_WINDOW = 32


def _is_under(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def sync_tftp_root(root, package) -> int:
    """把固件包内容（硬链接优先）同步到产品 TFTP 目录。

    oem_*.bin / config.txt / OEMconfig.ini 属于任务/产品动态文件，不覆盖。
    同一文件系统用硬链接，避免每个产品复制一份 1GB+ 固件。
    """
    import os
    import shutil
    from pathlib import Path

    root = Path(root)
    pkg = Path(package)
    if not pkg.is_dir():
        return 0
    root.mkdir(parents=True, exist_ok=True)
    count = 0
    for src in pkg.rglob("*"):
        if not src.is_file():
            continue
        if src.name.startswith("oem_") or src.name in ("config.txt", "OEMconfig.ini"):
            continue
        dst = root / src.relative_to(pkg)
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists() or dst.is_symlink():
                ss = src.stat()
                ds = dst.stat()
                if (ss.st_dev, ss.st_ino) == (ds.st_dev, ds.st_ino):
                    continue
                if dst.is_dir():
                    continue
                dst.unlink()
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
            count += 1
        except Exception:
            continue
    return count


class TFTPServer:
    def __init__(self, root: str | Path = ".", bind: str = "0.0.0.0", port: int = 69,
                 on_event: Optional[Callable[[dict], None]] = None):
        self._root = Path(root).resolve()
        self._bind = bind
        self._port = port
        self._on_event = on_event
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        # 生命周期锁：start/stop 必须互斥，否则「传输中 stop → start 复用旧线程但不重新 bind」
        # 会留下一个没有监听 socket 的假运行状态（69 端口静默无响应）
        self._life_lock = threading.RLock()
        self._transfer = {"active": False}   # 最近一次传输（兼容旧状态字段）
        self._transfers: dict[int, dict] = {}  # 正在进行的并发传输
        # 每个对端本次启动周期内已完成的文件名（用于按文件数计算升级进度）
        self._completed: dict[str, set[str]] = {}
        self._xfer_seq = 0
        self._max_concurrent = 32            # 多工位上电时的并发上限
        self._error = ""
        # 允许额外放行的目录：会话目录里的 tftp/ 是指向固件包目录的软链，
        # 解析后落在 root 之外，必须显式登记才能提供（只放行固件包这一层）。
        self._extra_roots: list[Path] = []
        # 按客户端 IP 覆盖主 root：{ip: Path}，用于 SE13/SM13 同时产测
        self._peer_roots: dict[str, Path] = {}
        self._listeners: list[Callable[[dict], None]] = []

    def set_event_handler(self, handler: Optional[Callable[[dict], None]]) -> None:
        self._on_event = handler

    def add_event_listener(self, handler: Callable[[dict], None]) -> None:
        if handler and handler not in self._listeners:
            self._listeners.append(handler)

    def remove_event_listener(self, handler: Callable[[dict], None]) -> None:
        try:
            self._listeners.remove(handler)
        except ValueError:
            pass

    def set_extra_root(self, path: str | Path | None) -> None:
        self._extra_roots = [Path(path).resolve()] if path else []

    def set_peer_roots(self, mapping: dict | None) -> None:
        """设置按客户端 IP 的 root 映射（IP -> 目录）。"""
        out: dict[str, Path] = {}
        for ip, root in (mapping or {}).items():
            ip = str(ip or "").strip()
            if not ip or not root:
                continue
            try:
                out[ip] = Path(root).resolve()
            except Exception:
                continue
        self._peer_roots = out

    # ---------------------------------------------------------------- 生命周期
    def _sock_ok(self) -> bool:
        try:
            return self._sock is not None and self._sock.fileno() >= 0
        except Exception:
            return False

    def start(self) -> bool:
        """启动/复用服务。返回 False 表示没有可用监听，调用方必须当失败处理。"""
        with self._life_lock:
            if self._thread and self._thread.is_alive():
                if self._sock_ok():
                    return True
                # 旧线程还活着但 socket 已经没了：等它自己退出（传输重试最多几十秒），
                # 退不掉就明确失败，绝不能假装“已就绪”
                self._thread.join(timeout=20)
                if self._thread and self._thread.is_alive():
                    self._error = "旧 TFTP 线程未退出，拒绝复用（避免假运行）"
                    logger.error(self._error)
                    return False
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                # 不要 SO_REUSEADDR：UDP 没有 TIME_WAIT，去掉后第二个实例
                # （包括手工 nohup 的 TFTP）会在 bind 时直接 EADDRINUSE，
                # 避免两个进程同时收 :69 的包、各自按不同 root 回文件。
                sock.bind((self._bind, self._port))
                sock.settimeout(1.0)
            except Exception as e:
                self._error = f"TFTP 绑定 {self._bind}:{self._port} 失败: {e}"
                logger.error(self._error)
                return False
            self._sock = sock
            self._stop.clear()
            self._error = ""
            with self._lock:
                self._completed = {}
            self._thread = threading.Thread(target=self._loop, daemon=True, name="tftp-server")
            self._thread.start()
            self._emit({"type": "server_start", "bind": self._bind, "port": self._port,
                        "root": str(self._root)})
            return True

    def stop(self) -> bool:
        """停止服务；返回是否确认线程已退出（False 表示还在收尾）。"""
        with self._life_lock:
            self._stop.set()
            # 已启动的传输线程不 join，但必须打取消标记：start() 会清 _stop，
            # 否则紧接着重启后旧线程会继续往旧请求发数据。
            with self._lock:
                for x in self._transfers.values():
                    x["cancelled"] = True
            sock = self._sock
            self._sock = None
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass
            th = self._thread
            if th:
                th.join(timeout=20)
                if th.is_alive():
                    self._error = "TFTP 线程停止超时（仍在收尾）"
                    logger.warning(self._error)
                    return False
                self._thread = None
            return True

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._sock_ok())

    def set_root(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    def reset_peer(self, peer_ip: str) -> None:
        """清空某个工位上一轮的完成记录（新流程 prepare 时调用）。"""
        with self._lock:
            self._completed.pop(str(peer_ip or "").strip(), None)

    def configure(self, bind: str, port: int) -> None:
        """未启动时更新监听地址（配置改了能生效）。"""
        if self.running:
            return
        self._bind = bind
        self._port = int(port)

    def status(self) -> dict:
        with self._lock:
            last = dict(self._transfer)
            active = [dict(t) for t in self._transfers.values()]
            completed = {ip: sorted(names) for ip, names in self._completed.items()}
        return {
            "running": self.running,
            "bind": self._bind,
            "port": self._port,
            "root": str(self._root),
            "peer_roots": {k: str(v) for k, v in self._peer_roots.items()},
            "error": self._error,
            "transfer": last,
            "transfers": active,
            "completed": completed,
            "max_concurrent": self._max_concurrent,
        }

    # ---------------------------------------------------------------- 主循环
    def _loop(self) -> None:
        sock = self._sock
        if sock is None:
            self._error = "TFTP 启动时没有 socket"
            logger.error(self._error)
            return
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError as e:
                if not self._stop.is_set():
                    self._error = f"TFTP socket 异常: {e}"
                    logger.warning(self._error)
                break
            except Exception as e:            # 线程绝不能静默死掉
                self._error = f"TFTP 主循环异常: {e}"
                logger.warning(self._error)
                break
            if len(data) < 2:
                continue
            if struct.unpack(">H", data[:2])[0] != OP_RRQ:
                self._send_error(addr, 4, "只支持读请求")
                continue
            with self._lock:
                busy = len(self._transfers) >= self._max_concurrent
            if busy:
                self._send_error(addr, 0, "服务忙，稍后重试")
                continue
            try:
                threading.Thread(target=self._run_request, args=(data, addr),
                                 daemon=True, name="tftp-xfer").start()
            except Exception as e:
                logger.warning(f"TFTP 请求线程创建失败 {addr}: {e}")

    def _run_request(self, data: bytes, addr) -> None:
        """每个 RRQ 独立线程，多工位可并发拉固件。"""
        try:
            self._handle(data, addr)
        except Exception as e:      # 单个请求失败不能拖垮服务
            logger.warning(f"TFTP 请求处理失败 {addr}: {e}", exc_info=True)

    def _handle(self, data: bytes, addr) -> None:
        if len(data) < 4:
            return
        opcode = struct.unpack(">H", data[:2])[0]
        if opcode != OP_RRQ:
            self._send_error(addr, 4, "只支持读请求")
            return

        parts = data[2:].split(b"\x00")
        if len(parts) < 2:
            return
        filename = parts[0].decode("utf-8", "replace")
        options = {}
        rest = [p for p in parts[2:] if p]
        for i in range(0, len(rest) - 1, 2):
            options[rest[i].decode("latin1").lower()] = rest[i + 1].decode("latin1")

        path = self._resolve(filename, addr[0])
        if not path:
            logger.warning(f"TFTP 请求的文件无法解析: {filename} peer={addr[0]}:{addr[1]}")
            self._send_error(addr, 1, "文件不存在")
            self._emit({"type": "not_found", "file": filename, "peer": f"{addr[0]}:{addr[1]}"})
            return

        try:
            f = open(path, "rb")
        except Exception:
            self._send_error(addr, 1, "无法打开文件")
            return

        blksize = DEFAULT_BLKSIZE
        try:
            if "blksize" in options:
                blksize = max(8, min(int(options["blksize"]), MAX_BLKSIZE))
        except ValueError:
            pass

        windowsize = 1
        try:
            if "windowsize" in options:
                windowsize = max(1, min(int(options["windowsize"]), MAX_WINDOW))
        except ValueError:
            pass

        size = os.path.getsize(path)
        base_name = Path(filename).name
        with self._lock:
            # u-boot 每轮升级先拉 oem_<ip>.bin；看到它说明是新的一轮，清空上一轮完成记录
            if base_name.startswith("oem_"):
                self._completed[addr[0]] = set()
            self._xfer_seq += 1
            xfer_id = self._xfer_seq
            xfer = {"id": xfer_id, "active": True, "file": filename, "size": size,
                    "sent": 0, "started": time.time(), "done": False,
                    "peer": f"{addr[0]}:{addr[1]}", "error": ""}
            self._transfers[xfer_id] = xfer
            self._transfer = xfer
        self._emit({"type": "transfer_start", "file": filename, "size": size,
                    "peer": f"{addr[0]}:{addr[1]}", "blksize": blksize,
                    "windowsize": windowsize})

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(ACK_TIMEOUT)
        try:
            sock.bind((self._bind, 0))
            self._serve(sock, addr, f, filename, size, blksize, options, windowsize, xfer)
        except Exception as e:
            with self._lock:
                xfer.update({"active": False, "error": str(e)})
            self._emit({"type": "transfer_error", "file": filename, "error": str(e)})
        finally:
            try:
                f.close()
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass
            with self._lock:
                self._transfers.pop(xfer_id, None)

    def _serve(self, sock, addr, f, filename, size, blksize, options,
               windowsize: int = 1, xfer: Optional[dict] = None) -> None:
        if xfer is None:
            xfer = self._transfer
        expected_ack = 0
        # 只回客户端请求过的选项，不硬塞
        oack = {}
        if "blksize" in options:
            oack["blksize"] = str(blksize)
        if "windowsize" in options:
            oack["windowsize"] = str(windowsize)
        if "tsize" in options:
            oack["tsize"] = str(size)
        if oack:
            pkt = struct.pack(">H", OP_OACK) + b"".join(
                f"{k}\x00{v}\x00".encode() for k, v in oack.items())
            if not self._send_and_wait(sock, addr, pkt, expected_ack=0):
                raise RuntimeError("OACK 无应答")
            expected_ack = 0

        block = 1
        sent_total = 0
        finished = False
        while not finished:
            if self._stop.is_set() or (xfer or {}).get("cancelled"):
                raise RuntimeError("服务已停止")
            # 按窗口读一批块；遇到短块（含 0 字节 EOF 块）表示文件结束
            window = []
            for _ in range(windowsize):
                chunk = f.read(blksize)
                window.append((block, chunk))
                finished = len(chunk) < blksize
                block = (block + 1) & 0xFFFF   # 16 位回绕，不能跳过 0
                if finished:
                    break
            last_block = window[-1][0]
            if not self._send_window(sock, addr, window, last_block):
                raise RuntimeError(f"块 {last_block} 无 ACK（已发送 {sent_total} 字节）")
            sent_total += sum(len(c) for _, c in window)
            with self._lock:
                xfer["sent"] = sent_total

        with self._lock:
            xfer.update({"active": False, "done": True, "sent": sent_total,
                         "finished": time.time()})
            # 只有字节数与文件大小一致才算这个文件完成；文件在传输中被替换
            # 或读短时不能把进度往前推。
            if sent_total == size:
                self._completed.setdefault(addr[0], set()).add(Path(filename).name)
        self._emit({"type": "transfer_done", "file": filename, "size": size,
                    "sent": sent_total, "ok": sent_total == size,
                    "seconds": round(time.time() - xfer.get("started", time.time()), 1)})

    def _send_window(self, sock, addr, window, last_block: int) -> bool:
        """连发一个窗口的 DATA 块，只等窗口末尾块的 ACK（RFC 7440）。

        超时就把整个窗口重发一遍：客户端会把重复块丢掉、仍然 ACK 末块，
        比逐块往返快得多，也不需要维护每块的发送状态。
        """
        for _ in range(MAX_RETRY):
            for blk, chunk in window:
                sock.sendto(struct.pack(">HH", OP_DATA, blk) + chunk, addr)
            deadline = time.time() + ACK_TIMEOUT
            while time.time() < deadline:
                try:
                    resp, peer = sock.recvfrom(1024)
                except socket.timeout:
                    break
                if peer[0] != addr[0] or peer[1] != addr[1]:
                    continue
                if len(resp) >= 4:
                    op, blk = struct.unpack(">HH", resp[:4])
                    if op == OP_ERROR:
                        raise RuntimeError(f"客户端报错: {resp[4:].decode('latin1', 'replace')}")
                    if op == OP_ACK and blk == last_block:
                        return True
        return False

    def _send_and_wait(self, sock, addr, pkt: bytes, expected_ack: int) -> bool:
        """发一包并等对应 ACK。

        只有「超时」才计一次重试；重复 ACK/迟到 ACK 这类无关包直接忽略，
        否则网络一抖动，几个重复 ACK 就把重试次数耗光、误判传输失败。
        """
        retries = 0
        while retries < MAX_RETRY:
            sock.sendto(pkt, addr)
            deadline = time.time() + ACK_TIMEOUT
            while time.time() < deadline:
                try:
                    resp, peer = sock.recvfrom(1024)
                except socket.timeout:
                    break
                if peer[0] != addr[0] or peer[1] != addr[1]:
                    continue
                if len(resp) >= 4:
                    op, blk = struct.unpack(">HH", resp[:4])
                    if op == OP_ERROR:
                        raise RuntimeError(f"客户端报错: {resp[4:].decode('latin1', 'replace')}")
                    if op == OP_ACK and blk == expected_ack:
                        return True
                    # 其它 ACK（重复/迟到/乱序）忽略，不消耗重试次数
            retries += 1
        return False

    def _resolve(self, filename: str, peer_ip: str = "") -> Optional[Path]:
        """把请求的文件名解析到 root 或该客户端 IP 的映射 root 内。

        客户端 IP 映射优先（U-Boot ipaddr 就是工位 IP）。已映射的客户端
        只使用自己的产品目录，不再回退共享 root/固件包；产品目录里的
        boot.scr/fip.bin 等由 sync_tftp_root 从固件包同步（硬链接）。
        未映射客户端仍使用主 root + extra root。
        """
        name = filename.replace("\\", "/").lstrip("/")
        if not name or ".." in name.split("/"):
            return None
        allowed: list[Path] = []
        mapped = self._peer_roots.get(str(peer_ip or "").strip())
        if mapped:
            # 按 IP 映射的客户端只使用自己的产品 TFTP 目录：
            # 固件/启动脚本/OEM 都在该目录内，不再回退共享 root。
            allowed.append(mapped)
        else:
            allowed.append(self._root)
            allowed.extend(self._extra_roots)
        seen = set()
        uniq = []
        for base in allowed:
            if base in seen:
                continue
            seen.add(base)
            uniq.append(base)
        for base in uniq:
            path = base / name
            try:
                parent = path.parent.resolve()
            except Exception:
                continue
            if not any(_is_under(parent, ok) for ok in uniq):
                continue
            if path.is_file():
                return path
        return None

    def _send_error(self, addr, code: int, msg: str) -> None:
        pkt = struct.pack(">HH", OP_ERROR, code) + msg.encode() + b"\x00"
        try:
            if self._sock_ok():
                self._sock.sendto(pkt, addr)   # 源端口 69，兼容性最好
                return
        except Exception:
            pass
        try:
            tmp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            tmp.sendto(pkt, addr)
            tmp.close()
        except Exception:
            pass

    def _emit(self, event: dict) -> None:
        handlers = list(self._listeners)
        if self._on_event:
            handlers.insert(0, self._on_event)
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                pass


_server: Optional[TFTPServer] = None


def get_tftp_server(on_event: Optional[Callable[[dict], None]] = None,
                    bind: str = "0.0.0.0", port: int = 69) -> TFTPServer:
    """进程内单例：TFTP 端口全局只有一个。"""
    global _server
    if _server is None:
        _server = TFTPServer(bind=bind, port=port, on_event=on_event)
    elif on_event and _server._on_event is None:
        _server._on_event = on_event
    return _server
