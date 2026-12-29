"""串口监视会话。

目标：让现场在 Qt/Web 上实时看到 DUT 的 UART 打印，并保留最近一段缓冲。

设计要点：
- 端口按 /dev/serial/by-id 优先（ttyUSBn 会随插拔变化，见 docs/uart0-serial-monitor）；
- 单进程内同一端口只允许一个会话（重复 open 返回已有会话）；
- 读线程 50ms 一批，环形缓冲只保留最近 512KB；
- 拉取采用"绝对字节偏移"（offset），前端只需记录上次的 next 即可增量取。
"""
from __future__ import annotations

import os
import threading
import time
from typing import Optional

import serial
from serial.tools import list_ports as _list_ports

from .production.boot_progress import BootTracker

BUFFER_BYTES = 512 * 1024
IDLE_SECONDS = 600

_lock = threading.Lock()
_sessions: dict[str, "SerialSession"] = {}


def _openers(real: str) -> list[tuple[int, str]]:
    """扫描 /proc/*/fd，找出除本进程外还持有该 tty 的进程。

    为什么需要：TIOCEXCL（pyserial exclusive=True）只拦"之后"的 open，
    已经打开的进程（例如现场调试用的 minicom）不受影响。两个 reader 同时读一个 tty 时
    字节会被互相抢走，表现为"minicom 有 log、平台读到 0 字节"，非常难查。
    """
    found: list[tuple[int, str]] = []
    me = os.getpid()
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return found
    for pid_s in pids:
        pid = int(pid_s)
        if pid == me:
            continue
        fd_dir = f"/proc/{pid}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue  # 无权限或已退出
        hit = False
        for fd in fds:
            try:
                if os.readlink(os.path.join(fd_dir, fd)) == real:
                    hit = True
                    break
            except OSError:
                continue
        if hit:
            try:
                with open(f"/proc/{pid}/comm", "r", encoding="utf-8", errors="replace") as f:
                    comm = f.read().strip()
            except OSError:
                comm = ""
            found.append((pid, comm))
    return found


def _by_id_map() -> dict[str, str]:
    """/dev/serial/by-id/<name> -> 真实设备路径（如 /dev/ttyUSB0）。"""
    mapping: dict[str, str] = {}
    base = "/dev/serial/by-id"
    try:
        for name in os.listdir(base):
            path = os.path.join(base, name)
            try:
                mapping[os.path.realpath(path)] = name
            except OSError:
                continue
    except OSError:
        pass
    return mapping


def list_ports() -> list[dict]:
    by_id = _by_id_map()
    out: list[dict] = []
    for p in _list_ports.comports():
        real = os.path.realpath(p.device)
        sid = by_id.get(real, "")
        holder = ""
        with _lock:
            for sess in _sessions.values():
                if os.path.realpath(sess.port) == real:
                    holder = f"session:{sess.session_id}"
                    break
        ext = [f"{comm or '?'}({pid})" for pid, comm in _openers(real)]
        out.append({
            "device": p.device,
            "tty": os.path.basename(p.device),
            "by_id": f"/dev/serial/by-id/{sid}" if sid else "",
            "description": p.description or "",
            "serial_number": getattr(p, "serial_number", "") or "",
            "busy": bool(holder),
            "holder": holder,
            "external": ", ".join(ext),
        })
    return out


def _display_label(port: str) -> str:
    return os.path.basename(os.path.realpath(port))


class SerialSession:
    def __init__(self, port: str, baudrate: int, watch_boot: bool = False):
        self.port = port
        self.baudrate = int(baudrate)
        self.watch_boot = bool(watch_boot)
        self.tracker = BootTracker() if self.watch_boot else None
        self.session_id = f"ser-{int(time.time() * 1000)}-{id(self) % 10000}"
        self.started_at = time.time()
        self.last_rx = time.time()
        self.closed = False
        self.closed_by_user = False
        self.error = ""
        self.total = 0
        self.reopen_count = 0
        self._buf = bytearray()
        self._buf_lock = threading.Lock()
        self._ser = self._open_serial(port)
        self._reader = threading.Thread(
            target=self._read_loop, daemon=True, name="serial-monitor")
        self._reader.start()

    def _open_serial(self, port: str):
        try:
            # exclusive=True：占据该 tty，后续再开会被拒绝（TIOCEXCL）
            return serial.Serial(
                port, baudrate=self.baudrate, timeout=0.05, exclusive=True)
        except TypeError:  # 老版本 pyserial 不认 exclusive 参数
            return serial.Serial(port, baudrate=self.baudrate, timeout=0.05)

    def try_reopen(self) -> bool:
        """转换器被 DUT 断电带走又回来时，用同一个会话重新打开（by-id 不变）。

        现场常见：USB-TTL 由 DUT 的 USB 供电，板子一断电串口设备就消失，
        上电后重新枚举。不重开的话任务会一直显示"设备已断开"。
        """
        if self.closed_by_user or (self.error == "" and not self.closed):
            return False
        if self._reader is not None and self._reader.is_alive():
            return False
        real = os.path.realpath(self.port)
        if not os.path.exists(real):
            return False
        try:
            self._ser = self._open_serial(self.port)
        except Exception:
            return False
        self.error = ""
        self.closed = False
        self.reopen_count += 1
        self.last_rx = time.time()
        if self.tracker is not None:
            self.tracker = BootTracker()  # 新的一次上电，进度从头来
        self._reader = threading.Thread(
            target=self._read_loop, daemon=True, name="serial-monitor")
        self._reader.start()
        return True

    def _read_loop(self) -> None:
        try:
            while not self.closed:
                chunk = self._ser.read(4096)
                if not chunk:
                    continue
                if self.tracker is not None:
                    self.tracker.feed(chunk.decode("utf-8", "replace"))
                with self._buf_lock:
                    self._buf += chunk
                    self.total += len(chunk)
                    if len(self._buf) > BUFFER_BYTES:
                        del self._buf[: len(self._buf) - BUFFER_BYTES]
                self.last_rx = time.time()
        except Exception as exc:  # 端口拔出/驱动错误
            self.error = str(exc)
        finally:
            self.closed = True

    def tail(self, offset: int) -> tuple[bytes, int, bool]:
        with self._buf_lock:
            start = self.total - len(self._buf)
            if offset < start:
                offset = start
            idx = max(0, offset - start)
            data = bytes(self._buf[idx:])
            nxt = self.total
        return data, nxt, self.closed

    def close(self) -> None:
        self.closed_by_user = True
        self.closed = True
        try:
            self._ser.close()
        except Exception:
            pass

    def write(self, text: str) -> int:
        if self.closed:
            raise RuntimeError("会话已关闭")
        data = text.encode("utf-8", "replace")
        n = self._ser.write(data)
        self._ser.flush()
        return int(n or 0)


def open_session(port: str, baudrate: int = 115200,
                 watch_boot: bool = False) -> dict:
    if not port:
        raise ValueError("缺少 port")
    real = os.path.realpath(port)
    with _lock:
        for sess in _sessions.values():
            if os.path.realpath(sess.port) == real and not sess.closed:
                if watch_boot and sess.tracker is None:
                    sess.watch_boot = True
                    sess.tracker = BootTracker()
                return _info(sess, existing=True)
        others = _openers(real)
        if others:
            desc = ", ".join(f"{comm or '?'}({pid})" for pid, comm in others)
            raise RuntimeError(
                f"{os.path.basename(real)} 已被其它进程占用：{desc}。"
                "同时读一个串口会互相抢数据，请先退出该程序（minicom 用 Ctrl-A X）再重试。"
            )
        try:
            sess = SerialSession(port, baudrate, watch_boot=watch_boot)
        except Exception as exc:
            raise RuntimeError(f"打开串口失败：{exc}") from exc
        _sessions[sess.session_id] = sess
        return _info(sess, existing=False)


def _info(sess: SerialSession, existing: bool = False) -> dict:
    return {
        "session": sess.session_id,
        "port": sess.port,
        "tty": _display_label(sess.port),
        "baudrate": sess.baudrate,
        "existing": existing,
        "closed": sess.closed,
        "error": sess.error,
        "watch_boot": sess.watch_boot,
    }


def close_session(session_id: str) -> dict:
    with _lock:
        sess = _sessions.pop(session_id, None)
    if not sess:
        return {"closed": True, "missing": True}
    sess.close()
    return {"closed": True, "missing": False}


def tail(session_id: str, offset: int = 0) -> dict:
    with _lock:
        sess = _sessions.get(session_id)
    if not sess:
        raise KeyError("会话不存在或已关闭")
    data, nxt, closed = sess.tail(max(0, int(offset)))
    if sess.try_reopen():
        closed = False  # 设备回来了：这一轮继续用同一个会话
    progress = sess.tracker.snapshot() if sess.tracker else None
    if progress is not None and sess.error:
        # 转换器被拔掉/被 DUT 断电带走电源时，板子可能一切正常。
        # 必须和"板子没输出"分开，否则现场会去查板子。
        progress.update({
            "stage": "failed",
            "stage_label": "失败",
            "status": "device_lost",
            "hint": ("串口设备已断开（USB 松动或转换器由 DUT 供电被一起断电）："
                     "检查接线/供电后重新开始"),
        })
    # 空闲自动关闭：只看没有新数据的时长，避免长期占用端口
    if not closed and time.time() - sess.last_rx > IDLE_SECONDS:
        close_session(session_id)
    return {
        "data": data.decode("utf-8", "replace"),
        "next": nxt,
        "closed": closed or time.time() - sess.last_rx > IDLE_SECONDS,
        "error": sess.error,
        "progress": progress,
    }


def reset_watch(session_id: str) -> dict:
    """每块新板子上电前重置进度（tracker 的计时/阶段从零开始）。"""
    with _lock:
        sess = _sessions.get(session_id)
    if not sess:
        raise KeyError("会话不存在或已关闭")
    sess.watch_boot = True
    sess.tracker = BootTracker()
    return {"reset": True, "session": session_id}


def session_alive(session_id: str) -> bool:
    """会话还在且端口没断（供任务判断是否需要重新挂串口）。"""
    with _lock:
        sess = _sessions.get(session_id)
    if not sess:
        return False
    return (not sess.closed_by_user) and (not sess.closed)


def write(session_id: str, text: str) -> dict:
    with _lock:
        sess = _sessions.get(session_id)
    if not sess:
        raise KeyError("会话不存在或已关闭")
    n = sess.write(text)
    return {"written": n}


def close_all() -> None:
    for sid in list(_sessions):
        close_session(sid)
