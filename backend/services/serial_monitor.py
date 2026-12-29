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

BUFFER_BYTES = 512 * 1024
IDLE_SECONDS = 600

_lock = threading.Lock()
_sessions: dict[str, "SerialSession"] = {}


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
        out.append({
            "device": p.device,
            "tty": os.path.basename(p.device),
            "by_id": f"/dev/serial/by-id/{sid}" if sid else "",
            "description": p.description or "",
            "serial_number": getattr(p, "serial_number", "") or "",
            "busy": bool(holder),
            "holder": holder,
        })
    return out


def _display_label(port: str) -> str:
    return os.path.basename(os.path.realpath(port))


class SerialSession:
    def __init__(self, port: str, baudrate: int):
        self.port = port
        self.baudrate = int(baudrate)
        self.session_id = f"ser-{int(time.time() * 1000)}-{id(self) % 10000}"
        self.started_at = time.time()
        self.last_rx = time.time()
        self.closed = False
        self.error = ""
        self.total = 0
        self._buf = bytearray()
        self._buf_lock = threading.Lock()
        self._ser = serial.Serial(port, baudrate=self.baudrate, timeout=0.05)
        self._reader = threading.Thread(
            target=self._read_loop, daemon=True, name="serial-monitor")
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            while not self.closed:
                chunk = self._ser.read(4096)
                if not chunk:
                    continue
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
        self.closed = True
        try:
            self._ser.close()
        except Exception:
            pass


def open_session(port: str, baudrate: int = 115200) -> dict:
    if not port:
        raise ValueError("缺少 port")
    real = os.path.realpath(port)
    with _lock:
        for sess in _sessions.values():
            if os.path.realpath(sess.port) == real and not sess.closed:
                return _info(sess, existing=True)
        try:
            sess = SerialSession(port, baudrate)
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
    # 空闲自动关闭：只看没有新数据的时长，避免长期占用端口
    if not closed and time.time() - sess.last_rx > IDLE_SECONDS:
        close_session(session_id)
    return {
        "data": data.decode("utf-8", "replace"),
        "next": nxt,
        "closed": closed or time.time() - sess.last_rx > IDLE_SECONDS,
        "error": sess.error,
    }


def close_all() -> None:
    for sid in list(_sessions):
        close_session(sid)
