"""工位号 ↔ 固定 IP 配置（cfg/station_config.json）。

最多 10 个工位；每个工位固定 no/name/ip/enabled。
批量创建生产任务时按工位号解析 IP。
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from ...config import Config

CONFIG_PATH = Config.CFG_DIR / "station_config.json"
MAX_STATIONS = 10
_IP_RE = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")
_lock = threading.Lock()


def _default() -> dict:
    return {"stations": []}


def _valid_ip(ip: str) -> bool:
    m = _IP_RE.match(ip or "")
    return bool(m) and all(0 <= int(x) <= 255 for x in m.groups())


def _normalize(items: list) -> list[dict]:
    out: list[dict] = []
    seen_no: set[int] = set()
    seen_ip: set[str] = set()
    for x in items or []:
        if not isinstance(x, dict):
            continue
        try:
            no = int(x.get("no"))
        except (TypeError, ValueError):
            continue
        if no < 1 or no > MAX_STATIONS or no in seen_no:
            continue
        ip = str(x.get("ip") or "").strip()
        if not _valid_ip(ip) or ip in seen_ip:
            continue
        seen_no.add(no)
        seen_ip.add(ip)
        out.append({
            "no": no,
            "name": str(x.get("name") or f"工位{no}").strip() or f"工位{no}",
            "ip": ip,
            "enabled": bool(x.get("enabled", True)),
        })
    return sorted(out, key=lambda s: s["no"])


def load() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _default()
    except Exception:
        return _default()
    if not isinstance(data, dict):
        return _default()
    return {"stations": _normalize(data.get("stations") or [])}


def save(payload: dict | list) -> dict:
    if isinstance(payload, dict):
        items = payload.get("stations") or []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    out: list[dict] = []
    seen_no: set[int] = set()
    seen_ip: set[str] = set()
    for i, x in enumerate(items):
        if not isinstance(x, dict):
            raise ValueError(f"第 {i + 1} 行格式非法")
        no_s = str(x.get("no") or "").strip()
        ip = str(x.get("ip") or "").strip()
        name = str(x.get("name") or "").strip()
        if not no_s and not ip and not name:
            continue  # 页面上的空行直接跳过
        try:
            no = int(no_s)
        except (TypeError, ValueError):
            raise ValueError(f"第 {i + 1} 行工位号非法")
        if no < 1 or no > MAX_STATIONS:
            raise ValueError(f"工位号 {no} 超出 1~{MAX_STATIONS}")
        if no in seen_no:
            raise ValueError(f"工位号 {no} 重复")
        if not _valid_ip(ip):
            raise ValueError(f"工位 {no} 的 IP 非法: {ip!r}")
        if ip in seen_ip:
            raise ValueError(f"IP {ip} 重复")
        seen_no.add(no)
        seen_ip.add(ip)
        out.append({"no": no, "name": name or f"工位{no}", "ip": ip,
                    "enabled": bool(x.get("enabled", True))})
    if len(out) > MAX_STATIONS:
        raise ValueError(f"最多配置 {MAX_STATIONS} 个工位")
    data = {"stations": sorted(out, key=lambda s: s["no"])}
    with _lock:
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_PATH)
    return data


def get_station(no: int | str) -> dict | None:
    try:
        n = int(no)
    except (TypeError, ValueError):
        return None
    for s in load()["stations"]:
        if s["no"] == n:
            return s
    return None


def enabled_stations() -> list[dict]:
    return [s for s in load()["stations"] if s.get("enabled")]
