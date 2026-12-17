"""盒子自身网络配置（netplan eth0 静态地址）

只负责 eth0 的静态四项：IP / 前缀(掩码) / 网关 / DNS。
其余网口（eth1 相机网口等）原样保留，不做任何改动。

取舍说明：
- 盒子上的产测服务以 root 运行（product-test.service User=root），可直接写 netplan。
- 改 IP 会把当前 HTTP 连接掐断，所以 apply 放在后台线程里延迟执行，
  接口先返回「已提交」，前端用新地址重连。
- apply 后要自证：检查 eth0 上是否真的拿到新地址，失败则回滚备份。
"""
from __future__ import annotations

import ipaddress
import logging
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml

from ..config import Config

logger = logging.getLogger(__name__)

NETPLAN_FILE = Path("/etc/netplan/01-netcfg.yaml")
IFACE = "eth0"
APPLY_DELAY = 3          # 秒；给 HTTP 响应留出返回时间
VERIFY_TIMEOUT = 20      # 秒；apply 后等新地址生效的最长时间

# 最近一次应用结果（进程内状态，重启后清空，日志文件里仍可追溯）
_apply_state = {"status": "idle", "message": "", "finished_at": ""}
_apply_lock = threading.Lock()


def _log_path() -> Path:
    path = Config.LOG_DIR / "network-apply.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return path


def _log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    logger.info(msg)
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _set_state(status: str, message: str) -> None:
    global _apply_state
    _apply_state = {
        "status": status,
        "message": message,
        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def get_apply_state() -> dict:
    return dict(_apply_state)


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

def _load_netplan() -> dict:
    if not NETPLAN_FILE.exists():
        raise FileNotFoundError(f"netplan 文件不存在: {NETPLAN_FILE}")
    with open(NETPLAN_FILE, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError("netplan 文件格式异常")
    return data


def _iface_cfg(data: dict) -> dict:
    return ((data.get("network") or {}).get("ethernets") or {}).get(IFACE) or {}


def _parse_address(entry: str):
    """'10.80.40.68/24' -> (IPv4Address, prefix)"""
    if "/" in entry:
        ip_s, prefix_s = entry.split("/", 1)
        return ipaddress.IPv4Address(ip_s), int(prefix_s)
    return ipaddress.IPv4Address(entry), 24


def get_eth0() -> dict:
    """读取当前 eth0 静态配置；文件不可读时返回空配置而不是抛错。"""
    try:
        cfg = _iface_cfg(_load_netplan())
    except Exception as e:
        logger.warning(f"读取 netplan 失败: {e}")
        return {"available": False, "error": str(e), "iface": IFACE}

    addresses = cfg.get("addresses") or []
    address, prefix, netmask = "", 24, ""
    if addresses:
        try:
            ip, prefix = _parse_address(str(addresses[0]))
            address = str(ip)
            netmask = str(ipaddress.IPv4Network(f"0.0.0.0/{prefix}").netmask)
        except Exception as e:
            logger.warning(f"解析 eth0 地址失败: {e}")

    gateway = ""
    for route in cfg.get("routes") or []:
        if str(route.get("to", "")).startswith("default") and route.get("via"):
            gateway = str(route["via"])
            break
    if not gateway and cfg.get("gateway4"):
        gateway = str(cfg["gateway4"])

    dns = ((cfg.get("nameservers") or {}).get("addresses") or [])

    return {
        "available": True,
        "iface": IFACE,
        "address": address,
        "prefix": prefix,
        "netmask": netmask,
        "gateway": gateway,
        "dns": [str(d) for d in dns],
        "dhcp4": bool(cfg.get("dhcp4", False)),
        "current_ip": get_live_ip(),
    }


def get_live_ip() -> str:
    """eth0 当前运行时地址（不是配置里的值）。"""
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "dev", IFACE],
            capture_output=True, text=True, timeout=5,
        ).stdout
        for token in out.split():
            if token.count(".") == 3 and "/" in token:
                return token.split("/")[0]
    except Exception:
        pass
    return ""


def get_self_ip() -> str:
    """盒子自身业务地址，供需要「本机地址」的模块使用。

    优先取 eth0 运行时地址，其次 netplan 配置，最后用 UDP 探测默认出口地址。
    """
    ip = get_live_ip()
    if ip:
        return ip
    try:
        cfg = get_eth0()
        if cfg.get("address"):
            return cfg["address"]
    except Exception:
        pass
    try:
        import socket as _socket
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        s.connect(("10.80.40.1", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


# ---------------------------------------------------------------------------
# 校验与保存
# ---------------------------------------------------------------------------

def normalize_payload(payload: dict) -> dict:
    """校验并归一化前端提交的配置；非法输入直接抛 ValueError（由 API 转 400）。"""
    address_s = str(payload.get("address") or "").strip()
    if not address_s:
        raise ValueError("IP 地址不能为空")
    try:
        ip = ipaddress.IPv4Address(address_s)
    except Exception:
        raise ValueError(f"IP 地址非法: {address_s}")
    if ip.is_loopback or ip.is_multicast or ip.is_unspecified:
        raise ValueError(f"IP 地址不可用: {address_s}")

    prefix = payload.get("prefix")
    netmask = str(payload.get("netmask") or "").strip()
    if prefix in (None, ""):
        if netmask:
            try:
                prefix = ipaddress.IPv4Network(f"0.0.0.0/{netmask}").prefixlen
            except Exception:
                raise ValueError(f"子网掩码非法: {netmask}")
        else:
            prefix = 24
    try:
        prefix = int(prefix)
    except Exception:
        raise ValueError(f"前缀长度非法: {payload.get('prefix')}")
    if not 1 <= prefix <= 30:
        raise ValueError(f"前缀长度超出范围: {prefix}")

    net = ipaddress.IPv4Network(f"{ip}/{prefix}", strict=False)

    gateway_s = str(payload.get("gateway") or "").strip()
    gateway = None
    if gateway_s:
        try:
            gateway = ipaddress.IPv4Address(gateway_s)
        except Exception:
            raise ValueError(f"网关非法: {gateway_s}")
        if gateway not in net:
            raise ValueError(f"网关 {gateway} 不在 {net} 网段内")

    dns_in = payload.get("dns") or []
    if isinstance(dns_in, str):
        dns_in = [d.strip() for d in dns_in.split(",") if d.strip()]
    dns = []
    for d in dns_in:
        d = str(d).strip()
        if not d:
            continue
        try:
            ipaddress.IPv4Address(d)
        except Exception:
            raise ValueError(f"DNS 非法: {d}")
        dns.append(d)

    return {
        "address": str(ip),
        "prefix": prefix,
        "netmask": str(net.netmask),
        "network": str(net),
        "gateway": str(gateway) if gateway else "",
        "dns": dns,
    }


def _render_eth0(cfg: dict) -> dict:
    """把归一化配置渲染成 netplan 的 eth0 段。"""
    block = {
        "dhcp4": False,
        "addresses": [f"{cfg['address']}/{cfg['prefix']}"],
        "optional": True,
    }
    if cfg.get("gateway"):
        block["routes"] = [{"to": "default", "via": cfg["gateway"]}]
    if cfg.get("dns"):
        block["nameservers"] = {"addresses": list(cfg["dns"])}
    return block


def save_eth0(payload: dict) -> dict:
    """写入 netplan（只改 eth0），返回待应用的配置；真正 apply 由后台线程做。"""
    cfg = normalize_payload(payload)
    data = _load_netplan()
    ethernets = data.setdefault("network", {}).setdefault("ethernets", {})
    if IFACE not in ethernets:
        raise ValueError(f"netplan 中不存在 {IFACE} 配置")

    backup = NETPLAN_FILE.with_name(
        f"{NETPLAN_FILE.name}.bak.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    )
    shutil.copy2(NETPLAN_FILE, backup)

    ethernets[IFACE] = _render_eth0(cfg)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    with open(NETPLAN_FILE, "w", encoding="utf-8") as f:
        f.write(text)

    _log(f"写入 {NETPLAN_FILE}: {IFACE} {cfg['address']}/{cfg['prefix']} "
         f"gw={cfg['gateway'] or '-'} dns={','.join(cfg['dns']) or '-'}（备份 {backup.name}）")
    return {"config": cfg, "backup": str(backup)}


def _run_netplan_apply() -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["netplan", "apply"], capture_output=True, text=True, timeout=60
        )
        out = (res.stdout or "") + (res.stderr or "")
        return res.returncode == 0, out.strip()
    except Exception as e:
        return False, str(e)


def apply_in_background(expected_ip: str, backup: Path, delay: int = APPLY_DELAY) -> None:
    """延迟 apply；失败或地址没生效则回滚到备份配置。"""

    def worker():
        with _apply_lock:
            _set_state("applying", f"{delay}s 后应用 {expected_ip}")
            time.sleep(delay)
            ok, out = _run_netplan_apply()
            _log(f"netplan apply 返回 code={ok} {out}")

            landed = ""
            deadline = time.time() + VERIFY_TIMEOUT
            while time.time() < deadline:
                landed = get_live_ip()
                if landed == expected_ip:
                    break
                time.sleep(1)

            if ok and landed == expected_ip:
                _set_state("ok", f"已生效: {expected_ip}")
                _log(f"应用成功: {IFACE} 当前地址 {landed}")
                return

            _log(f"应用失败或地址未生效（期望 {expected_ip}，实际 {landed or '无'}），回滚")
            try:
                shutil.copy2(backup, NETPLAN_FILE)
                ok2, out2 = _run_netplan_apply()
                _log(f"回滚 apply code={ok2} {out2}")
                time.sleep(3)
                _set_state("rolled_back", f"已回滚到原配置（当前 {get_live_ip() or '未知'}）")
            except Exception as e:
                _set_state("failed", f"回滚失败: {e}")
                _log(f"回滚失败: {e}")

    threading.Thread(target=worker, daemon=True, name="netplan-apply").start()
