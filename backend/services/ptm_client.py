"""产测工具管理平台（PTM）内置客户端。

运行在 product-test 服务内部的后台线程，不额外启动常驻进程/服务：
- 定期向管理平台注册/心跳，上报设备身份、版本、工位和基础指标
- 接收管理员的远程 SSH 审批结果；仅在批准有效期内启动 frpc STCP 隧道
- 可选：执行管理平台下发的诊断命令（由 allow_commands 控制）

配置：cfg/ptm_config.json
状态：data/ptm_state.json
"""
from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "ptm_config.json"
STATE_PATH = Config.DATA_DIR / "ptm_state.json"
VERSION = "1.0.0"

_thread: threading.Thread | None = None
_stop = threading.Event()
_lock = threading.Lock()
_frpc_proc: subprocess.Popen | None = None
_frpc_sig = ""


def _log(msg: str) -> None:
    logger.info(f"[ptm] {msg}")


def _load_cfg() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        logger.warning(f"[ptm] 读取配置失败: {e}")
        return {}


def _load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(data: dict) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_PATH)
    except Exception as e:
        logger.warning(f"[ptm] 保存状态失败: {e}")


def _http_json(url: str, method: str = "GET", body: dict | None = None,
               headers: dict | None = None, timeout: float = 10) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"Accept": "application/json", "User-Agent": f"product-test-ptm/{VERSION}"}
    if data is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="ignore")
    return json.loads(raw) if raw else {}


def _read_oem() -> dict:
    fields = {}
    try:
        for line in Path("/factory/OEMconfig.ini").read_text(
                encoding="utf-8", errors="ignore").splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            fields[k.strip()] = v.strip()
    except Exception:
        pass
    return {
        "sn": fields.get("SN", ""),
        "device_sn": fields.get("DEVICE_SN", ""),
        "mac0": fields.get("MAC0", ""),
        "mac1": fields.get("MAC1", ""),
        "product": fields.get("PRODUCT", ""),
        "product_type": fields.get("PRODUCT_TYPE", ""),
        "module_type": fields.get("MODULE_TYPE", ""),
        "dts_type": fields.get("DTS_TYPE", ""),
        "hw_version": fields.get("HW_VERSION", ""),
        "chip": fields.get("CHIP", ""),
    }


def _sh(cmd: str, timeout: float = 5) -> str:
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return ""


def _metrics() -> dict:
    out = {}
    try:
        out["load1"], out["load5"], out["load15"] = os.getloadavg()
    except Exception:
        pass
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            mem[k] = int(v.strip().split()[0])
        out["mem_total_mb"] = mem.get("MemTotal", 0) // 1024
        out["mem_available_mb"] = mem.get("MemAvailable", 0) // 1024
    except Exception:
        pass
    for name, path in (("disk_root", "/"), ("disk_data", "/data")):
        try:
            u = shutil.disk_usage(path)
            out[name + "_free_gb"] = round(u.free / 2**30, 1)
            out[name + "_total_gb"] = round(u.total / 2**30, 1)
        except Exception:
            pass
    try:
        out["uptime_seconds"] = int(float(Path("/proc/uptime").read_text().split()[0]))
    except Exception:
        pass
    return out


def _product_test_info() -> dict:
    root = Config.ATHENA2_ROOT
    version = ""
    try:
        version = (root / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        pass
    stations = []
    try:
        cfg = json.loads((root / "cfg" / "station_config.json").read_text(encoding="utf-8"))
        stations = cfg.get("stations") or []
    except Exception:
        pass
    return {
        "active": "active",
        "version": version,
        "station_count": len(stations),
        "stations": stations,
        "api_port": Config.PORT,
    }


def _bound_devices(stations: list) -> list:
    """通过本机 product-test API 读取各工位 DUT 的 OEM 身份。"""
    if not stations:
        return []
    out = []
    base = os.environ.get("PT_API_BASE", "http://127.0.0.1:8099/api/v1")
    for s in stations:
        ip = str(s.get("ip") or "").strip()
        if not ip:
            continue
        try:
            url = f"{base}/oem/device-info?device_ip={urllib.parse.quote(ip)}"
            d = _http_json(url, timeout=3)
            if isinstance(d, dict) and (d.get("sn0") or d.get("sn1")):
                out.append({
                    "station_no": s.get("no"),
                    "station_name": s.get("name") or "",
                    "ip": ip,
                    "sn": d.get("sn0") or "",
                    "device_sn": d.get("sn1") or "",
                    "mac0": d.get("mac0") or "",
                    "mac1": d.get("mac1") or "",
                    "product": d.get("product") or "",
                    "product_type": d.get("product_type") or "",
                    "module_type": d.get("module_type") or "",
                    "dts_type": d.get("dts_type") or "",
                })
        except Exception:
            continue
    return out


def _build_payload(agent_id: str) -> dict:
    pt = _product_test_info()
    return {
        "agent_id": agent_id,
        "agent_version": VERSION,
        "hostname": socket.gethostname(),
        "ip": _local_ip(),
        "os": platform.platform(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "identity": _read_oem(),
        "product_test": pt,
        "bound_devices": _bound_devices(pt.get("stations") or []),
        "metrics": _metrics(),
    }


# ---------------------------------------------------------------------------
# per-device SSH credential (public key provisioned by manager)
# ---------------------------------------------------------------------------
def _sh_run(args: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          errors="replace")


def _install_ssh_key(cfg: dict, tunnel: dict) -> None:
    """Create/reuse the restricted SSH user and install the manager public key.

    The private key never leaves the manager server; the device only stores
    the public key, tagged with this agent_id so it can be removed on revoke.
    """
    user = str(tunnel.get("ssh_user") or cfg.get("ssh_user") or "ptm").strip()
    pubkey = str(tunnel.get("ssh_public_key") or "").strip()
    agent_id = str(tunnel.get("_agent_id") or cfg.get("agent_id") or "").strip()
    if not user or not pubkey:
        _log("隧道未携带 SSH 公钥，跳过凭据安装")
        return
    if not _sh_run(["id", user]).returncode == 0:
        r = _sh_run(["useradd", "-m", "-s", "/bin/bash", user])
        if r.returncode != 0:
            _log(f"创建 SSH 用户 {user} 失败: {r.stderr.strip()}")
            return
        _sh_run(["passwd", "-l", user])
    # linaro 组可读 /data/product_test/cfg 等
    if _sh_run(["getent", "group", "linaro"]).returncode == 0:
        _sh_run(["usermod", "-aG", "linaro", user])
    info = _sh_run(["getent", "passwd", user])
    if info.returncode != 0:
        _log(f"无法获取用户 {user} 家目录")
        return
    home = Path(info.stdout.strip().split(":")[5] or f"/home/{user}")
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(parents=True, exist_ok=True)
    auth = ssh_dir / "authorized_keys"
    marker = f"# ptm:{agent_id}"
    try:
        existing = auth.read_text(encoding="utf-8", errors="ignore").splitlines() if auth.exists() else []
    except Exception:
        existing = []
    lines = [ln for ln in existing if marker not in ln]
    lines.append(f"{pubkey} {marker}")
    auth.write_text("\n".join(lines) + "\n", encoding="utf-8")
    import pwd as _pwd
    try:
        pw = _pwd.getpwnam(user)
        os.chmod(ssh_dir, 0o700)
        os.chmod(auth, 0o600)
        os.chown(ssh_dir, pw.pw_uid, pw.pw_gid)
        os.chown(auth, pw.pw_uid, pw.pw_gid)
    except Exception as e:
        _log(f"设置 {auth} 权限失败: {e}")
    state = _load_state()
    state["ssh_key"] = {"user": user, "agent_id": agent_id, "marker": marker}
    _save_state(state)
    _log(f"已安装管理平台 SSH 公钥到 {auth}（用户 {user}）")


def _remove_ssh_key() -> None:
    state = _load_state()
    info = state.get("ssh_key") or {}
    user = str(info.get("user") or "")
    marker = str(info.get("marker") or "")
    if not user or not marker:
        return
    try:
        import pwd as _pwd
        home = Path(_pwd.getpwnam(user).pw_dir)
        auth = home / ".ssh" / "authorized_keys"
        if auth.exists():
            lines = [ln for ln in auth.read_text(encoding="utf-8", errors="ignore").splitlines()
                     if marker not in ln]
            auth.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
        state.pop("ssh_key", None)
        _save_state(state)
        _log(f"已移除管理平台 SSH 公钥（用户 {user}）")
    except Exception as e:
        _log(f"移除 SSH 公钥失败: {e}")


# ---------------------------------------------------------------------------
# frpc management
# ---------------------------------------------------------------------------
def _stop_frpc() -> None:
    global _frpc_proc, _frpc_sig
    proc = _frpc_proc
    _frpc_proc = None
    _frpc_sig = ""
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        except Exception:
            pass


def _frpc_alive() -> bool:
    return bool(_frpc_proc and _frpc_proc.poll() is None)


def _sync_tunnel(tunnel: dict, cfg: dict) -> None:
    global _frpc_proc, _frpc_sig
    status = str((tunnel or {}).get("status") or "none")
    if status != "approved":
        if _frpc_alive() or _frpc_proc is not None:
            _log(f"远程 SSH 未批准（{status}），停止 frpc")
            _stop_frpc()
        _remove_ssh_key()
        return

    tunnel = dict(tunnel or {})
    tunnel["_agent_id"] = str(cfg.get("agent_id") or "")
    _install_ssh_key(cfg, tunnel)

    frpc_bin = Path(cfg.get("frpc_bin") or (Config.DATA_DIR / "ptm" / "frpc"))
    if not frpc_bin.is_absolute():
        frpc_bin = Config.ATHENA2_ROOT / frpc_bin
    if not frpc_bin.is_file():
        _log(f"frpc 不存在，无法建立 SSH 隧道: {frpc_bin}")
        return
    try:
        frpc_bin.chmod(0o755)
    except Exception:
        pass

    auth_token = str(tunnel.get("auth_token") or "")
    server_addr = str(tunnel.get("server_addr") or "")
    server_port = int(tunnel.get("server_port") or 0)
    proxy_name = str(tunnel.get("proxy_name") or "")
    secret_key = str(tunnel.get("secret_key") or "")
    local_port = int(tunnel.get("local_port") or 22)
    if not (auth_token and server_addr and server_port and proxy_name and secret_key):
        _log("隧道配置不完整，跳过")
        return

    sig = json.dumps({"a": server_addr, "p": server_port, "t": auth_token,
                      "n": proxy_name, "s": secret_key, "l": local_port},
                     sort_keys=True)
    if _frpc_alive() and sig == _frpc_sig:
        return
    _stop_frpc()

    cfg_path = Path(cfg.get("frpc_config") or (Config.DATA_DIR / "ptm" / "frpc.toml"))
    if not cfg_path.is_absolute():
        cfg_path = Config.ATHENA2_ROOT / cfg_path
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        f'serverAddr = "{server_addr}"\n'
        f'serverPort = {server_port}\n'
        f'auth.token = "{auth_token}"\n'
        f'log.to = "{cfg_path.with_suffix(".log")}"\n'
        f'log.level = "info"\n\n'
        f'[[proxies]]\n'
        f'name = "{proxy_name}"\n'
        f'type = "stcp"\n'
        f'secretKey = "{secret_key}"\n'
        f'localIP = "127.0.0.1"\n'
        f'localPort = {local_port}\n'
    )
    cfg_path.write_text(content, encoding="utf-8")
    log_path = cfg_path.with_suffix(".out")
    try:
        lf = open(log_path, "ab")
        _frpc_proc = subprocess.Popen([str(frpc_bin), "-c", str(cfg_path)],
                                      stdout=lf, stderr=lf, stdin=subprocess.DEVNULL)
        _frpc_sig = sig
        _log(f"已启动 frpc SSH 隧道: {proxy_name} -> 127.0.0.1:{local_port} "
             f"(pid={_frpc_proc.pid})")
    except Exception as e:
        _log(f"启动 frpc 失败: {e}")
        _frpc_proc = None
        _frpc_sig = ""


# ---------------------------------------------------------------------------
# optional command execution
# ---------------------------------------------------------------------------
def _run_commands(base: str, token: str, cfg: dict,
                  whitelist: list | None = None) -> None:
    if not cfg.get("allow_commands"):
        return
    allowed = {str(x.get("command") or "") for x in (whitelist or [])
               if isinstance(x, dict)}
    res = _http_json(base + "/api/agent/commands/poll", "POST", {},
                     {"X-Agent-Token": token}, timeout=8)
    for cmd in res.get("commands") or []:
        cid = cmd.get("id")
        command = str(cmd.get("command") or "")
        timeout = max(1, min(int(cmd.get("timeout") or 60), 600))
        if allowed and command not in allowed:
            try:
                _http_json(base + f"/api/agent/commands/{cid}/result", "POST",
                           {"rc": 126, "output": "", "error": "命令不在白名单中"},
                           {"X-Agent-Token": token}, timeout=10)
            except Exception:
                pass
            continue
        if not allowed:
            try:
                _http_json(base + f"/api/agent/commands/{cid}/result", "POST",
                           {"rc": 126, "output": "", "error": "白名单为空，拒绝执行"},
                           {"X-Agent-Token": token}, timeout=10)
            except Exception:
                pass
            continue
        try:
            r = subprocess.run(command, shell=True, cwd=str(Config.ATHENA2_ROOT),
                               capture_output=True, text=True, timeout=timeout,
                               errors="replace")
            result = {"rc": r.returncode,
                      "output": (r.stdout or "")[-200_000:],
                      "error": (r.stderr or "")[-20_000:]}
        except subprocess.TimeoutExpired:
            result = {"rc": 124, "output": "", "error": f"命令超时 {timeout}s"}
        except Exception as e:
            result = {"rc": 1, "output": "", "error": str(e)}
        try:
            _http_json(base + f"/api/agent/commands/{cid}/result", "POST", result,
                       {"X-Agent-Token": token}, timeout=10)
        except Exception as e:
            _log(f"回传命令结果失败 #{cid}: {e}")


# ---------------------------------------------------------------------------
# main loop
# ---------------------------------------------------------------------------
def _loop() -> None:
    cfg = _load_cfg()
    if not cfg.get("enabled"):
        return
    server = str(cfg.get("server_url") or "").rstrip("/")
    enroll_key = str(cfg.get("enroll_key") or "")
    if not server or not enroll_key:
        logger.warning("[ptm] 配置缺少 server_url 或 enroll_key，管理客户端不启动")
        return
    interval = max(5, min(int(cfg.get("interval_seconds") or 20), 300))
    state = _load_state()
    agent_id = str(cfg.get("agent_id") or state.get("agent_id") or "").strip()
    if not agent_id:
        agent_id = str(uuid.uuid4())
        state["agent_id"] = agent_id
        _save_state(state)
    token = str(state.get("token") or "")
    _log(f"启动管理客户端 agent_id={agent_id} server={server}")

    while not _stop.is_set():
        try:
            if not token:
                payload = _build_payload(agent_id)
                reg = _http_json(server + "/api/agent/register", "POST",
                                 {"agent_id": agent_id, "hostname": payload["hostname"],
                                  "payload": payload},
                                 {"X-Enroll-Key": enroll_key}, timeout=15)
                token = str(reg.get("token") or "")
                if token:
                    state["agent_id"] = agent_id
                    state["token"] = token
                    _save_state(state)
                    _log(f"注册成功 agent_id={agent_id}")
            payload = _build_payload(agent_id)
            hb = _http_json(server + "/api/agent/heartbeat", "POST",
                            {"payload": payload}, {"X-Agent-Token": token}, timeout=15)
            _sync_tunnel(hb.get("tunnel") or {}, cfg)
            _run_commands(server, token, cfg, hb.get("whitelist") or [])
        except urllib.error.HTTPError as e:
            if e.code == 401:
                _log("token 失效，重新注册")
                token = ""
                state.pop("token", None)
                _save_state(state)
            else:
                _log(f"管理平台 HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:200]}")
        except Exception as e:
            _log(f"管理平台连接失败: {e}")
        _stop.wait(interval)
    _stop_frpc()


def start() -> None:
    global _thread
    cfg = _load_cfg()
    if not cfg.get("enabled"):
        _log("未启用（cfg/ptm_config.json）")
        return
    with _lock:
        if _thread and _thread.is_alive():
            return
        _stop.clear()
        _thread = threading.Thread(target=_loop, daemon=True, name="ptm-client")
        _thread.start()


def stop() -> None:
    _stop.set()
    _stop_frpc()
