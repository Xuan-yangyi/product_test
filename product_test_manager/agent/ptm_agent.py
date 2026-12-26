#!/usr/bin/env python3
"""PTM 设备 Agent（仅用 Python 标准库）。

- 首次用 enroll_key 注册，保存 token
- 每 20 秒心跳：本机 OEM 身份、产品版本、工位/挂载 DUT 身份、系统指标
- 轮询远程命令并回传输出

配置文件：/etc/ptm-agent/config.json
状态文件：/var/lib/ptm-agent/state.json
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("PTM_AGENT_CONFIG", "/etc/ptm-agent/config.json"))
STATE_PATH = Path(os.environ.get("PTM_AGENT_STATE", "/var/lib/ptm-agent/state.json"))
AGENT_VERSION = "1.0.0"
HEARTBEAT = 20


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def http_json(url: str, method: str = "GET", body: dict | None = None,
              headers: dict | None = None, timeout: float = 15) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"Accept": "application/json", "User-Agent": f"ptm-agent/{AGENT_VERSION}"}
    if data is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="ignore")
    return json.loads(raw) if raw else {}


def read_oem() -> dict:
    path = Path("/factory/OEMconfig.ini")
    fields = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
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
    }


def sh(cmd: str, timeout: float = 5) -> str:
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def local_ip() -> str:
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


def product_test_info() -> dict:
    root = Path("/data/product_test")
    version = ""
    try:
        version = (root / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        pass
    active = sh("systemctl is-active product-test.service", 5) or "unknown"
    stations = []
    try:
        cfg = json.loads((root / "cfg" / "station_config.json").read_text(encoding="utf-8"))
        stations = cfg.get("stations") or []
    except Exception:
        pass
    return {"active": active, "version": version,
            "station_count": len(stations), "stations": stations}


def bound_devices(stations: list[dict]) -> list[dict]:
    """通过本机 product-test 的 OEM 接口读取各工位 DUT 身份。"""
    out = []
    for s in stations:
        ip = str(s.get("ip") or "").strip()
        if not ip:
            continue
        try:
            url = ("http://127.0.0.1:8099/api/v1/oem/device-info?device_ip="
                   + urllib.parse.quote(ip))
            d = http_json(url, timeout=4)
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


def metrics() -> dict:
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


def build_payload(agent_id: str) -> dict:
    pt = product_test_info()
    identity = read_oem()
    return {
        "agent_id": agent_id,
        "agent_version": AGENT_VERSION,
        "hostname": socket.gethostname(),
        "ip": local_ip(),
        "os": platform.platform(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "identity": identity,
        "product_test": pt,
        "bound_devices": bound_devices(pt.get("stations") or []),
        "metrics": metrics(),
    }


def register(server: str, enroll_key: str, agent_id: str) -> str:
    payload = build_payload(agent_id)
    res = http_json(server.rstrip("/") + "/api/agent/register", "POST",
                    {"agent_id": agent_id, "hostname": payload["hostname"],
                     "payload": payload},
                    {"X-Enroll-Key": enroll_key}, timeout=20)
    token = res.get("token") or ""
    if not token:
        raise RuntimeError("注册返回没有 token")
    save_json(STATE_PATH, {"agent_id": agent_id, "token": token})
    log(f"注册成功 agent_id={agent_id}")
    return token


def run_command(cmd: dict, allow_exec: bool) -> dict:
    cid = cmd.get("id")
    command = str(cmd.get("command") or "")
    timeout = max(1, min(int(cmd.get("timeout") or 60), 600))
    if not allow_exec:
        result = {"rc": 126, "output": "", "error": "Agent 未允许远程命令 (allow_exec=false)"}
    else:
        log(f"执行命令 #{cid}: {command}")
        try:
            r = subprocess.run(command, shell=True, cwd="/data/product_test",
                               capture_output=True, text=True, timeout=timeout,
                               errors="replace")
            result = {"rc": r.returncode,
                      "output": (r.stdout or "")[-200_000:],
                      "error": (r.stderr or "")[-20_000:]}
        except subprocess.TimeoutExpired:
            result = {"rc": 124, "output": "", "error": f"命令超时 {timeout}s"}
        except Exception as e:
            result = {"rc": 1, "output": "", "error": str(e)}
    return result


def main() -> int:
    cfg = load_json(CONFIG_PATH)
    server = str(cfg.get("server") or "").rstrip("/")
    enroll_key = str(cfg.get("enroll_key") or "")
    if not server or not enroll_key:
        log(f"配置不完整: {CONFIG_PATH} (需要 server / enroll_key)")
        return 2
    allow_exec = bool(cfg.get("allow_exec", True))
    state = load_json(STATE_PATH)
    agent_id = str(cfg.get("agent_id") or state.get("agent_id") or "").strip()
    if not agent_id:
        agent_id = str(uuid.uuid4())
        cfg["agent_id"] = agent_id
        save_json(CONFIG_PATH, cfg)
    token = str(state.get("token") or "")
    log(f"启动 agent_id={agent_id} server={server}")
    while True:
        try:
            if not token:
                token = register(server, enroll_key, agent_id)
            payload = build_payload(agent_id)
            res = http_json(server + "/api/agent/heartbeat", "POST",
                            {"payload": payload},
                            {"X-Agent-Token": token}, timeout=20)
            log(f"心跳 OK {res.get('server_time', '')}")
            cmds = http_json(server + "/api/agent/commands/poll", "POST", {},
                             {"X-Agent-Token": token}, timeout=15).get("commands") or []
            for cmd in cmds:
                result = run_command(cmd, allow_exec)
                http_json(server + f"/api/agent/commands/{cmd['id']}/result", "POST",
                          result, {"X-Agent-Token": token}, timeout=20)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                log("token 失效，重新注册")
                token = ""
                try:
                    STATE_PATH.unlink()
                except Exception:
                    pass
            else:
                log(f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}")
        except Exception as e:
            log(f"连接管理平台失败: {e}")
        time.sleep(HEARTBEAT)


if __name__ == "__main__":
    sys.exit(main())
