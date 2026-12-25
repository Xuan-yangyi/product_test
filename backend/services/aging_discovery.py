"""老化测试设备发现：扫描工位网段，按工单 Device SN 匹配在线设备。"""
from __future__ import annotations

import logging
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Iterable

from ..config import Config

logger = logging.getLogger(__name__)


def _network_segment_fallback() -> str:
    """cfg/network_config.yaml 的 network_segment，兼容旧的 "192.168.1." 写法。"""
    path = Config.CFG_DIR / "network_config.yaml"
    try:
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return str(data.get("network_segment") or "").strip()
    except Exception:
        return ""


def parse_subnet(text: str) -> tuple[str, int] | None:
    """从 `ip -4 -o addr` 输出或配置网段解析 (base, prefix)。

    base 是前三段（/24 枚举用），例如 192.168.66.139/24 -> ("192.168.66", 24)。
    """
    m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)", text or "")
    if m:
        ip, prefix = m.group(1), int(m.group(2))
        return ".".join(ip.split(".")[:3]), prefix
    m = re.search(r"(\d+\.\d+\.\d+)\.?(?:\s|$)", (text or "").strip())
    if m:
        return m.group(1), 24
    return None


def interface_subnet(interface: str = "eth0") -> dict:
    """取接口 inet；取不到回退 network_config.yaml。返回 {subnet, source}。"""
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "dev", interface],
            capture_output=True, text=True, timeout=5)
        parsed = parse_subnet(out.stdout)
        if parsed:
            base, prefix = parsed
            return {"subnet": f"{base}.0/{prefix}", "base": base,
                    "prefix": prefix, "source": interface}
    except Exception as e:
        logger.warning("读取 %s 网段失败: %s", interface, e)
    fallback = _network_segment_fallback()
    parsed = parse_subnet(fallback)
    if parsed:
        base, prefix = parsed
        return {"subnet": f"{base}.0/{prefix}", "base": base,
                "prefix": prefix, "source": "network_config.yaml"}
    return {"subnet": "", "base": "", "prefix": 0, "source": ""}


def enumerate_hosts(base: str, own_ip: str = "") -> list[str]:
    """/24 主机枚举（排除网络地址、广播和自身）。"""
    if not base:
        return []
    return [f"{base}.{i}" for i in range(1, 255) if f"{base}.{i}" != own_ip]


def enumerate_range(start_ip: str, end_ip: str,
                    own_ip: str = "") -> tuple[list[str], str]:
    """手动 IP 范围枚举，返回 (ips, 显示用 subnet 文本)。"""
    import ipaddress
    try:
        start = ipaddress.ip_address(str(start_ip or "").strip())
        end = ipaddress.ip_address(str(end_ip or "").strip())
    except ValueError:
        raise ValueError("起始/结束 IP 格式非法")
    if start.version != 4 or end.version != 4 or int(end) < int(start):
        raise ValueError("IP 范围非法（需要 IPv4 且结束 IP 不小于起始 IP）")
    count = int(end) - int(start) + 1
    if count > 1024:
        raise ValueError(f"单次最多扫描 1024 个地址，当前 {count} 个")
    ips = [str(ipaddress.ip_address(int(start) + i))
           for i in range(count)]
    if own_ip:
        ips = [ip for ip in ips if ip != own_ip]
    return ips, f"{start_ip}-{end_ip}"


def _own_ip(interface: str) -> str:
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "dev", interface],
            capture_output=True, text=True, timeout=5)
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", out.stdout)
        return m.group(1) if m else ""
    except Exception:
        return ""


def expected_device_sns(test_code: str, wo_no: str = "",
                        device_sns: Iterable[str] | None = None) -> list[str]:
    """期望 SN 优先级：请求参数 > 本地工单快照 > IDH 拉取。"""
    if device_sns:
        out = []
        for s in device_sns:
            s = str(s or "").strip()
            if s and s not in out:
                out.append(s)
        return out
    from . import idh_service
    items = idh_service._work_order_claim_items(test_code, wo_no)
    return [str(i.get("device_sn") or "").strip() for i in items
            if str(i.get("device_sn") or "").strip()]


def match_device(oem: dict, expected: set[str]) -> tuple[str, str]:
    """返回 (device_sn, matched_sn)；DEVICE_SN(sn1) 优先，空则 SN(sn0)。"""
    ds = str(oem.get("sn1") or oem.get("sn0") or "").strip()
    sn = str(oem.get("sn0") or "").strip()
    return ds, (ds if ds in expected else "")


def find_by_device_sn(device_sn: str, interface: str = "eth0",
                      start_ip: str = "", end_ip: str = "",
                      timeout: int = 2) -> str:
    """按 Device SN 扫描当前网段，返回设备现在的 IP；找不到返回空串。

    老化包重传前如果发现设备不可达，用它确认是不是 IP 变了。
    """
    ds = str(device_sn or "").strip()
    if not ds:
        return ""
    own_ip = _own_ip(interface)
    if start_ip and end_ip:
        ips, _ = enumerate_range(start_ip, end_ip, own_ip)
    else:
        net = interface_subnet(interface)
        ips = enumerate_hosts(net["base"], own_ip)
    if not ips:
        return ""

    from .device_manager import DeviceManager
    from .oem_service import get_oem_service

    alive = [d["ip"] for d in
             DeviceManager().batch_scan_ips(ips, timeout=timeout, light=True)]
    if not alive:
        return ""

    def probe(ip: str) -> str:
        try:
            oem = get_oem_service().read_device_oem(ip, timeout=5)
            got = str(oem.get("sn1") or oem.get("sn0") or "").strip()
            return ip if got == ds else ""
        except Exception:
            return ""

    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(probe, ip) for ip in alive]
        for future in as_completed(futures):
            ip = future.result()
            if ip:
                return ip
    return ""


def discover(test_code: str, wo_no: str = "", interface: str = "eth0",
             timeout: int = 2, device_sns: list[str] | None = None,
             start_ip: str = "", end_ip: str = "") -> dict:
    """扫描网段并在线上设备里匹配工单 Device SN。

    start_ip/end_ip 都给定时扫描该范围（例如 10.80.40.1 ~ 10.80.40.254），
    否则扫描 interface（默认 eth0）所在 /24。
    """
    t0 = time.time()
    expected = expected_device_sns(test_code, wo_no, device_sns)
    expected_set = set(expected)
    own_ip = _own_ip(interface)
    if start_ip and end_ip:
        ips, subnet_text = enumerate_range(start_ip, end_ip, own_ip)
        net = {"subnet": subnet_text, "base": "", "prefix": 0,
               "source": "manual"}
    else:
        net = interface_subnet(interface)
        ips = enumerate_hosts(net["base"], own_ip)

    from .device_manager import DeviceManager
    from .oem_service import get_oem_service

    alive_rows = DeviceManager().batch_scan_ips(ips, timeout=timeout, light=True)
    alive_ips = [d["ip"] for d in alive_rows]

    def probe(ip: str) -> dict:
        try:
            oem = get_oem_service().read_device_oem(ip, timeout=5)
            ds, matched_sn = match_device(oem, expected_set)
            row = {
                "ip": ip,
                "device_sn": ds,
                "sn": str(oem.get("sn0") or "").strip(),
                "mac0": str(oem.get("mac0") or "").strip(),
                "mac1": str(oem.get("mac1") or "").strip(),
                "product_type": str(oem.get("product_type") or "").strip(),
                "module_type": str(oem.get("module_type") or "").strip(),
                "dts_type": str(oem.get("dts_type") or "").strip(),
            }
            if matched_sn:
                return {"matched": row, "unmatched": None}
            reason = "Device SN 不在本工单" if ds else "OEM 区没有 DEVICE_SN"
            return {"matched": None, "unmatched": {**row, "reason": reason}}
        except Exception as e:
            return {"matched": None,
                    "unmatched": {"ip": ip, "device_sn": "", "sn": "",
                                  "reason": f"SSH/OEM 读取失败: {str(e)[:120]}"}}

    matched, unmatched = [], []
    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(probe, ip) for ip in alive_ips]
        for f in as_completed(futures):
            r = f.result()
            if r["matched"]:
                matched.append(r["matched"])
            else:
                unmatched.append(r["unmatched"])
    matched.sort(key=lambda x: x["ip"])
    unmatched.sort(key=lambda x: x["ip"])
    matched_sns = {m["device_sn"] for m in matched}
    missing = [s for s in expected if s not in matched_sns]
    return {
        "interface": interface,
        "subnet": net["subnet"],
        "subnet_source": net["source"],
        "scanned": len(ips),
        "alive": len(alive_ips),
        "expected": len(expected),
        "expected_sns": expected,
        "matched": matched,
        "unmatched": unmatched,
        "missing": missing,
        "duration_seconds": round(time.time() - t0, 2),
    }
