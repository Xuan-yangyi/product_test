"""DUT 心跳：Python agent 发 UDP 小包，平台侧 listener 判离线/换板。

协议（JSON，UTF-8）：
  {"magic":"PT_HB1","test_id":"...","task_id":"...","line":"SM13",
   "device_sn":"...","boot_id":"...","board_uid":"...","mac":"...",
   "seq":1,"ts":1234.5,"token":""}

- agent 在 DUT 上每 200ms 发一包（nohup/setsid，SSH 断开不退出；PASS 后
  继续发，随断电消失）。
- listener 按 (test_id, device_sn) 记录 last_seen；默认 600ms 无包判离线。
- 心跳只用于换板/离线判断，开测前仍校验 DEVICE_SN/OEM。
- agent 启动失败/无 Python 时，调用方回退快速 TCP 22 探测。
"""
from __future__ import annotations

import base64
import json
import logging
import re
import socket
import threading
import time
from pathlib import Path

from ...config import Config

logger = logging.getLogger(__name__)

MAGIC = "PT_HB1"
DEFAULT_PORT = 18090
DEFAULT_INTERVAL_MS = 200
DEFAULT_GRACE_SECONDS = 0.6
AGENT_REMOTE_PATH = "/data/pt_heartbeat_agent.py"
AGENT_SHELL_REMOTE_PATH = "/data/pt_heartbeat_agent.sh"


def heartbeat_config(cfg: dict | None = None) -> dict:
    """读取 heartbeat 配置（支持传入 load_config() 结果避免重复读盘）。"""
    if cfg is None:
        try:
            from .flow_manager import load_config
            cfg = load_config()
        except Exception:
            cfg = {}
    raw = (cfg or {}).get("heartbeat") or {}
    return {
        "enabled": bool(raw.get("enabled", True)),
        "port": int(raw.get("port", DEFAULT_PORT) or DEFAULT_PORT),
        "bind": str(raw.get("bind", "0.0.0.0") or "0.0.0.0"),
        "grace_seconds": float(raw.get("grace_seconds",
                                       DEFAULT_GRACE_SECONDS) or DEFAULT_GRACE_SECONDS),
        "interval_ms": int(raw.get("interval_ms", DEFAULT_INTERVAL_MS)
                           or DEFAULT_INTERVAL_MS),
        "token": str(raw.get("token", "") or ""),
    }


def parse_packet(raw, token: str = "") -> dict | None:
    """解析 UDP 心跳包；非法/version 不匹配/token 不符返回 None。"""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except Exception:
            return None
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception:
            return None
    elif isinstance(raw, dict):
        data = raw
    else:
        return None
    if not isinstance(data, dict):
        return None
    if str(data.get("magic") or "") != MAGIC:
        return None
    test_id = str(data.get("test_id") or "").strip()
    if not test_id:
        return None
    want = str(token or "").strip()
    if want and str(data.get("token") or "").strip() != want:
        return None
    try:
        seq = int(data.get("seq") or 0)
    except Exception:
        seq = 0
    try:
        ts = float(data.get("ts") or 0)
    except Exception:
        ts = 0.0
    return {
        "magic": MAGIC,
        "test_id": test_id,
        "token": str(data.get("token") or "").strip(),
        "task_id": str(data.get("task_id") or "").strip(),
        "line": str(data.get("line") or "").strip().upper(),
        "device_sn": str(data.get("device_sn") or "").strip(),
        "boot_id": str(data.get("boot_id") or "").strip(),
        "board_uid": str(data.get("board_uid") or "").strip(),
        "mac": str(data.get("mac") or "").strip().upper(),
        "seq": seq,
        "ts": ts,
    }


class HeartbeatStore:
    """内存心跳状态（可按 test_id / source_ip / device_sn 查询）。"""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        # key: (test_id, device_sn or "") -> record
        self._records: dict[tuple, dict] = {}
        self._by_test: dict[str, set] = {}

    def ingest(self, packet: dict, addr: str = "", token: str = "",
               now: float | None = None) -> bool:
        if not packet:
            return False
        want = str(token or "").strip()
        if want and str(packet.get("token") or "") != want:
            return False
        t = self._clock() if now is None else now
        test_id = str(packet.get("test_id") or "")
        dev = str(packet.get("device_sn") or "")
        key = (test_id, dev)
        with self._lock:
            old = self._records.get(key) or {}
            rec = {
                "test_id": test_id,
                "device_sn": dev,
                "task_id": str(packet.get("task_id") or ""),
                "line": str(packet.get("line") or ""),
                "boot_id": str(packet.get("boot_id") or ""),
                "board_uid": str(packet.get("board_uid") or ""),
                "mac": str(packet.get("mac") or ""),
                "seq": int(packet.get("seq") or 0),
                "source_ip": str(addr or old.get("source_ip") or ""),
                "first_seen": old.get("first_seen", t),
                "last_seen": t,
                "packets": int(old.get("packets") or 0) + 1,
                "boot_changed_at": old.get("boot_changed_at", 0.0),
            }
            if old and old.get("boot_id") and rec["boot_id"] \
                    and old.get("boot_id") != rec["boot_id"]:
                rec["boot_changed_at"] = t
            self._records[key] = rec
            self._by_test.setdefault(test_id, set()).add(key)
        return True

    def to_dict(self, now: float | None = None,
                grace: float = DEFAULT_GRACE_SECONDS) -> list[dict]:
        t = self._clock() if now is None else now
        with self._lock:
            out = []
            for rec in self._records.values():
                r = dict(rec)
                r["age"] = max(0.0, t - float(rec.get("last_seen") or 0))
                r["online"] = r["age"] <= grace
                out.append(r)
            return out

    def get(self, test_id: str, device_sn: str = "",
            now: float | None = None,
            grace: float = DEFAULT_GRACE_SECONDS) -> dict | None:
        """取某 test_id 的心跳：指定 device_sn 取该板；否则取最新一包。"""
        t = self._clock() if now is None else now
        with self._lock:
            keys = self._by_test.get(str(test_id or ""), set())
            cands = []
            for k in keys:
                rec = self._records.get(k)
                if not rec:
                    continue
                if device_sn and str(rec.get("device_sn") or "") != str(device_sn):
                    continue
                cands.append(rec)
            if not cands:
                return None
            rec = max(cands, key=lambda r: float(r.get("last_seen") or 0))
            r = dict(rec)
            r["age"] = max(0.0, t - float(rec.get("last_seen") or 0))
            r["online"] = r["age"] <= grace
            return r

    def clear(self, test_id: str | None = None) -> None:
        with self._lock:
            if test_id is None:
                self._records.clear()
                self._by_test.clear()
                return
            for k in list(self._by_test.pop(str(test_id), set())):
                self._records.pop(k, None)


class HeartbeatListener:
    """UDP listener 线程：绑定 port，解析包写入 HeartbeatStore。"""

    def __init__(self, port: int = DEFAULT_PORT, bind: str = "0.0.0.0",
                 token: str = "", store: HeartbeatStore | None = None):
        self.port = int(port or DEFAULT_PORT)
        self.bind = bind or "0.0.0.0"
        self.token = str(token or "")
        self.store = store or HeartbeatStore()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.error = ""

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.bind, self.port))
            sock.settimeout(0.5)
            self._sock = sock
        except Exception as e:
            self.error = str(e)
            logger.warning(f"心跳 UDP listener 启动失败（回退 TCP 探测）: {e}")
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="dut-heartbeat-listener")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        try:
            if self._sock:
                self._sock.close()
        except Exception:
            pass
        self._sock = None
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                raw, addr = self._sock.recvfrom(2048) if self._sock else (b"", ("", 0))
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                continue
            pkt = parse_packet(raw, token=self.token)
            if not pkt:
                continue
            self.store.ingest(pkt, addr=str(addr[0] if addr else ""),
                              token=self.token)

    def feed_packet(self, raw, addr: str = "") -> bool:
        """测试入口：直接喂一包（不经过 socket）。"""
        pkt = parse_packet(raw, token=self.token)
        if not pkt:
            return False
        return self.store.ingest(pkt, addr=addr, token=self.token)


def _norm_mac(v) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", str(v or "")).upper()


def classify_board_change(old: dict | None, new: dict | None) -> str:
    """比较旧板快照与新板身份，返回 new_board / same_board_reboot / same_board / unknown。

    - device_sn 为主；device_sn 或 board_uid/mac 变化 → new_board；
    - device_sn 相同 + 硬件 UID/MAC 相同 + boot_id 变化 → same_board_reboot；
    - 身份缺失：device_sn 为空时用 board_uid/mac；都没有 → unknown（fail-safe）。
    boot_id 只表示重启，不能单独当身份；IP 也不能当身份。
    """
    old = old or {}
    new = new or {}
    old_sn = str(old.get("device_sn") or "").strip()
    new_sn = str(new.get("device_sn") or "").strip()
    old_uid = str(old.get("board_uid") or "").strip()
    new_uid = str(new.get("board_uid") or "").strip()
    old_mac = _norm_mac(old.get("mac") or old.get("mac0"))
    new_mac = _norm_mac(new.get("mac") or new.get("mac0"))
    old_mac1 = _norm_mac(old.get("mac1"))
    new_mac1 = _norm_mac(new.get("mac1"))

    def _has_any(sn, uid, mac, mac1=""):
        return bool(sn or uid or mac or mac1)

    if not _has_any(new_sn, new_uid, new_mac, new_mac1):
        return "unknown"
    if not _has_any(old_sn, old_uid, old_mac, old_mac1):
        return "unknown"

    # 任一强身份变化 → 新板（device_sn 为主）
    if old_sn and new_sn and old_sn.upper() != new_sn.upper():
        return "new_board"
    if old_uid and new_uid and old_uid != new_uid:
        return "new_board"
    if old_mac and new_mac and old_mac != new_mac:
        return "new_board"
    if old_mac1 and new_mac1 and old_mac1 != new_mac1:
        return "new_board"

    # 有没有可确认“同一身份”的共同字段
    same_sn = bool(old_sn and new_sn and old_sn.upper() == new_sn.upper())
    same_uid = bool(old_uid and new_uid and old_uid == new_uid)
    same_mac = bool(old_mac and new_mac and old_mac == new_mac)
    if not (same_sn or same_uid or same_mac):
        return "unknown"

    old_boot = str(old.get("boot_id") or "").strip()
    new_boot = str(new.get("boot_id") or "").strip()
    if old_boot and new_boot and old_boot != new_boot:
        return "same_board_reboot"
    return "same_board"


_listener: HeartbeatListener | None = None
_listener_lock = threading.Lock()


def get_heartbeat_listener(start: bool = True) -> HeartbeatListener:
    """全局 listener（端口来自 heartbeat 配置，默认 18090）。"""
    global _listener
    with _listener_lock:
        if _listener is None:
            cfg = heartbeat_config()
            _listener = HeartbeatListener(port=cfg["port"], bind=cfg["bind"],
                                          token=cfg["token"])
        if start and _listener._thread is None and not _listener._stop.is_set():
            _listener.start()
        return _listener


def reset_heartbeat_listener() -> None:
    """测试用：重置全局 listener。"""
    global _listener
    with _listener_lock:
        if _listener is not None:
            try:
                _listener.stop()
            except Exception:
                pass
        _listener = None


def start_listener_if_enabled() -> dict:
    """main.py 启动钩子：按配置启动 listener；失败不阻塞主服务。"""
    cfg = heartbeat_config()
    if not cfg.get("enabled"):
        return {"enabled": False, "started": False}
    listener = get_heartbeat_listener(start=True)
    return {"enabled": True, "started": listener._thread is not None,
            "port": listener.port, "bind": listener.bind,
            "error": listener.error}


def _agent_script_path(line: str, suffix: str = ".py") -> Path:
    line = str(line or "SM13").strip().upper() or "SM13"
    p = Config.DATA_DIR / f"{line}_test_files" / f"dut_heartbeat_agent{suffix}"
    if p.is_file():
        return p
    return Config.DATA_DIR / "SM13_test_files" / f"dut_heartbeat_agent{suffix}"


def agent_shell_start_command(line: str, test_id: str, task_id: str = "",
                              device_sn: str = "", port: int = DEFAULT_PORT,
                              token: str = "", interval_ms: int = DEFAULT_INTERVAL_MS,
                              remote_path: str = AGENT_SHELL_REMOTE_PATH) -> str:
    """shell /dev/udp 回退方案的启动命令（DUT 无 python3 时使用）。"""
    args = [
        f"--port {int(port)}",
        f"--test-id {_sh(test_id)}",
        f"--task-id {_sh(task_id)}",
        f"--line {_sh(line)}",
        f"--device-sn {_sh(device_sn)}",
        f"--interval-ms {int(interval_ms)}",
    ]
    if token:
        args.append(f"--token {_sh(token)}")
    return (
        f"pkill -f {_sh(remote_path)} >/dev/null 2>&1; "
        f"nohup setsid bash {_sh(remote_path)} " + " ".join(args)
        + " >/dev/null 2>&1 < /dev/null &"
    )


def agent_start_command(line: str, test_id: str, task_id: str = "",
                        device_sn: str = "", port: int = DEFAULT_PORT,
                        token: str = "", interval_ms: int = DEFAULT_INTERVAL_MS,
                        remote_path: str = AGENT_REMOTE_PATH) -> str:
    """生成 DUT 上启动 agent 的 shell 命令（nohup/setsid，SSH 断开不退出）。"""
    args = [
        f"--port {int(port)}",
        f"--test-id {_sh(test_id)}",
        f"--task-id {_sh(task_id)}",
        f"--line {_sh(line)}",
        f"--device-sn {_sh(device_sn)}",
        f"--interval-ms {int(interval_ms)}",
    ]
    if token:
        args.append(f"--token {_sh(token)}")
    return (
        f"pkill -f {_sh(remote_path)} >/dev/null 2>&1; "
        f"nohup setsid python3 {_sh(remote_path)} " + " ".join(args)
        + " >/dev/null 2>&1 < /dev/null &"
    )


def agent_install_command(local_path: Path,
                          remote_path: str = AGENT_REMOTE_PATH) -> str:
    """把 agent 通过 base64 写到 DUT 固定路径（/data，重启仍在，清理时删除）。"""
    data = Path(local_path).read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    return (f"echo {_sh(b64)} | base64 -d > {_sh(remote_path)} && "
            f"chmod 755 {_sh(remote_path)}")


def agent_stop_command(remote_path: str = AGENT_REMOTE_PATH) -> str:
    return (f"pkill -f {_sh(remote_path)} >/dev/null 2>&1; "
            f"pkill -f {_sh(AGENT_SHELL_REMOTE_PATH)} >/dev/null 2>&1; "
            f"rm -f {_sh(remote_path)} {_sh(AGENT_SHELL_REMOTE_PATH)}")


def _sh(value: str) -> str:
    import shlex
    return shlex.quote(str(value or ""))


def start_agent_on_dut(ssh_cmd, line: str, test_id: str, task_id: str = "",
                       device_sn: str = "", cfg: dict | None = None) -> dict:
    """SSH 启动 DUT agent：推送脚本 + nohup 启动；失败返回 error 走 TCP 回退。

    优先 Python agent；DUT 没有 python3 时回退 shell `/dev/udp` 方案
    （dut_heartbeat_agent.sh，同样 nohup/setsid 启动）。
    """
    if not test_id:
        return {"ok": False, "error": "缺少 test_id"}
    hb = heartbeat_config(cfg)
    try:
        src = _agent_script_path(line, ".py")
        has_py = _has_python3(ssh_cmd)
        if src.is_file() and has_py:
            install = agent_install_command(src, AGENT_REMOTE_PATH)
            out1 = ssh_cmd(install) or ""
            if "[ssh 失败]" in out1:
                return {"ok": False, "error": out1[:160]}
            cmd = agent_start_command(
                line, test_id, task_id=task_id, device_sn=device_sn,
                port=hb["port"], token=hb["token"], interval_ms=hb["interval_ms"])
            out2 = ssh_cmd(cmd) or ""
            if "[ssh 失败]" in out2:
                return {"ok": False, "error": out2[:160]}
            return {"ok": True, "port": hb["port"],
                    "remote_path": AGENT_REMOTE_PATH, "kind": "python"}
        sh_src = _agent_script_path(line, ".sh")
        if not sh_src.is_file():
            return {"ok": False,
                    "error": f"本地 agent 脚本不存在: {src} / {sh_src}"}
        install = agent_install_command(sh_src, AGENT_SHELL_REMOTE_PATH)
        out1 = ssh_cmd(install) or ""
        if "[ssh 失败]" in out1:
            return {"ok": False, "error": out1[:160]}
        cmd = agent_shell_start_command(
            line, test_id, task_id=task_id, device_sn=device_sn,
            port=hb["port"], token=hb["token"], interval_ms=hb["interval_ms"])
        out2 = ssh_cmd(cmd) or ""
        if "[ssh 失败]" in out2:
            return {"ok": False, "error": out2[:160]}
        return {"ok": True, "port": hb["port"],
                "remote_path": AGENT_SHELL_REMOTE_PATH, "kind": "shell_udp"}
    except Exception as e:
        return {"ok": False, "error": str(e)[:160]}


def _has_python3(ssh_cmd) -> bool:
    try:
        out = ssh_cmd("command -v python3 >/dev/null 2>&1 && echo yes || echo no")
        return "yes" in str(out or "") and "[ssh 失败]" not in str(out or "")
    except Exception:
        return False


def stop_agent_on_dut(ssh_cmd) -> bool:
    try:
        out = ssh_cmd(agent_stop_command()) or ""
        return "[ssh 失败]" not in out
    except Exception:
        return False
