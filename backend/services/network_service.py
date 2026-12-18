"""盒子自身网络配置（netplan eth0 静态地址）

只负责 eth0 的静态四项：IP / 前缀(掩码) / 网关 / DNS。
写入采用**合并**方式：只改这四个字段，mtu / macaddress / 额外路由等原样保留。

取舍说明：
- 盒子上的产测服务以 root 运行（product-test.service User=root），可直接写 netplan。
- 改 IP 会把当前 HTTP 连接掐断，所以 apply 放在后台线程里延迟执行，
  接口先返回「已提交」，前端用新地址重连。
- 写盘前先 netplan generate 校验语法；apply 后自证地址，失败回滚并校验回滚结果。
"""
from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import yaml

from ..config import Config

logger = logging.getLogger(__name__)

NETPLAN_FILE = Path("/etc/netplan/01-netcfg.yaml")
IFACE = "eth0"
APPLY_DELAY = 3          # 秒；给 HTTP 响应留出返回时间
VERIFY_TIMEOUT = 20      # 秒；apply 后等新地址生效的最长时间

# 最近一次应用结果（进程内状态，重启后清空，日志文件里仍可追溯）
_apply_state = {"status": "idle", "message": "", "finished_at": ""}
_apply_lock = threading.Lock()      # apply 线程互斥
_save_lock = threading.Lock()       # 写盘 + 排期互斥，避免两次保存交错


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
    network = data.get("network") or {}
    if not isinstance(network, dict):
        return {}
    return (network.get("ethernets") or {}).get(IFACE) or {}


def _parse_address(entry: str):
    """'10.80.40.68/24' -> (IPv4Address, prefix)"""
    if "/" in entry:
        ip_s, prefix_s = entry.split("/", 1)
        return ipaddress.IPv4Address(ip_s), int(prefix_s)
    return ipaddress.IPv4Address(entry), 24


def _is_default_route(route: dict) -> bool:
    """兼容 `to: default`（netplan ≥0.103）与 `to: 0.0.0.0/0` 两种写法。"""
    to = str((route or {}).get("to", "")).strip()
    return to in ("default", "0.0.0.0/0", "::/0")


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
        if _is_default_route(route) and route.get("via"):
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
        "addresses": [str(a) for a in addresses],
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


def get_ip_for_peer(peer_ip: str) -> str:
    """选一个能直达 peer 的本机地址（u-boot 只能同网段 ARP，用错网口会 ping 不通）。

    用 UDP connect 让内核选路（不实际发包）：device_ip 在 192.168.150.x 时
    会选中 eth1 的地址，而不是默认路由上的 eth0。
    """
    peer_ip = (peer_ip or "").strip()
    if peer_ip:
        try:
            import socket as _socket
            s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
            s.connect((peer_ip, 9))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
    return get_self_ip()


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


def _merge_eth0(block: dict, cfg: dict) -> dict:
    """把归一化配置合并进原 eth0 段，保留 mtu / macaddress / 额外路由等未涉及的键。"""
    block = dict(block or {})
    block["dhcp4"] = False

    # 主地址替换，其它附加地址保留
    new_addr = f"{cfg['address']}/{cfg['prefix']}"
    old_primary = ""
    for a in block.get("addresses") or []:
        try:
            old_primary = str(a).split("/")[0]
            break
        except Exception:
            continue
    extras = [a for a in (block.get("addresses") or []) if str(a).split("/")[0] != old_primary]
    block["addresses"] = [new_addr] + [a for a in extras if str(a) != new_addr]

    # 默认路由替换，其它静态路由保留；老写法 gateway4 清掉避免冲突
    routes = [r for r in (block.get("routes") or []) if not _is_default_route(r)]
    if cfg.get("gateway"):
        routes.insert(0, {"to": "0.0.0.0/0", "via": cfg["gateway"]})
    if routes:
        block["routes"] = routes
    else:
        block.pop("routes", None)
    block.pop("gateway4", None)

    if cfg.get("dns"):
        ns = dict(block.get("nameservers") or {})
        ns["addresses"] = list(cfg["dns"])
        block["nameservers"] = ns
    return block


def _write_atomic(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + os.replace，避免写一半断电留下残文件。"""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _netplan_generate() -> tuple[bool, str]:
    """只校验语法/语义，不改动网络。"""
    try:
        res = subprocess.run(["netplan", "generate"], capture_output=True, text=True, timeout=60)
        out = ((res.stdout or "") + (res.stderr or "")).strip()
        return res.returncode == 0, out
    except Exception as e:
        return False, str(e)


def save_eth0(payload: dict) -> dict:
    """写入 netplan（只合并 eth0 的四个字段），返回待应用的配置；apply 由后台线程做。"""
    cfg = normalize_payload(payload)
    if _apply_state.get("status") == "applying":
        raise ValueError("上一次网络变更还在应用中，请稍后再试")

    with _save_lock:
        data = _load_netplan()
        network = data.get("network")
        if not isinstance(network, dict):
            raise ValueError("netplan 的 network 段格式异常")
        ethernets = network.setdefault("ethernets", {})
        if not isinstance(ethernets, dict) or IFACE not in ethernets:
            raise ValueError(f"netplan 中不存在 {IFACE} 配置")

        old_ip = get_live_ip()
        backup = NETPLAN_FILE.with_name(
            f"{NETPLAN_FILE.name}.bak.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        shutil.copy2(NETPLAN_FILE, backup)

        ethernets[IFACE] = _merge_eth0(ethernets.get(IFACE) or {}, cfg)
        text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
        _write_atomic(NETPLAN_FILE, text)

        # 写盘后先做语法校验，不通过立刻恢复备份，绝不带着坏配置去 apply
        ok, out = _netplan_generate()
        if not ok:
            try:
                shutil.copy2(backup, NETPLAN_FILE)
            except Exception as e:
                _log(f"恢复备份失败: {e}")
            _log(f"netplan generate 校验失败，已回滚文件: {out}")
            raise ValueError(f"netplan 配置校验失败: {out or 'generate 返回非 0'}")

    _log(f"写入 {NETPLAN_FILE}: {IFACE} {cfg['address']}/{cfg['prefix']} "
         f"gw={cfg['gateway'] or '-'} dns={','.join(cfg['dns']) or '-'}（备份 {backup.name}）")
    return {"config": cfg, "backup": str(backup), "old_ip": old_ip}


def _run_netplan_apply() -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["netplan", "apply"], capture_output=True, text=True, timeout=60
        )
        out = (res.stdout or "") + (res.stderr or "")
        return res.returncode == 0, out.strip()
    except Exception as e:
        return False, str(e)


def _wait_ip(expected: str, timeout: int = VERIFY_TIMEOUT) -> str:
    deadline = time.time() + timeout
    landed = ""
    while time.time() < deadline:
        landed = get_live_ip()
        if landed == expected:
            return landed
        time.sleep(1)
    return landed


def apply_in_background(expected_ip: str, backup: Path, old_ip: str = "",
                        delay: int = APPLY_DELAY) -> None:
    """延迟 apply；失败或地址没生效则回滚到备份配置，并校验回滚结果。"""

    def worker():
        with _apply_lock:
            _set_state("applying", f"{delay}s 后应用 {expected_ip}")
            time.sleep(delay)
            ok, out = _run_netplan_apply()
            _log(f"netplan apply code_ok={ok} {out}")

            landed = _wait_ip(expected_ip) if ok else ""
            if ok and landed == expected_ip:
                _set_state("ok", f"已生效: {expected_ip}")
                _log(f"应用成功: {IFACE} 当前地址 {landed}")
                return

            _log(f"应用失败或地址未生效（期望 {expected_ip}，实际 {landed or '无'}），回滚")
            try:
                shutil.copy2(backup, NETPLAN_FILE)
                ok2, out2 = _run_netplan_apply()
                _log(f"回滚 apply code_ok={ok2} {out2}")
                restored = _wait_ip(old_ip) if old_ip else get_live_ip()
                if ok2 and (not old_ip or restored == old_ip):
                    _set_state("rolled_back", f"已回滚到原地址 {restored}")
                else:
                    _set_state("failed",
                               f"回滚未完全生效（期望 {old_ip or '原配置'}，实际 {restored or '无'}），"
                               "请现场检查接线/地址后重试")
            except Exception as e:
                _set_state("failed", f"回滚失败: {e}")
                _log(f"回滚失败: {e}")

    threading.Thread(target=worker, daemon=True, name="netplan-apply").start()
