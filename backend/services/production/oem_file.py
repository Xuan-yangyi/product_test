"""按工位生成 oem_<IP>.bin（生产/接口任务共用）。

只负责写文件，不做号池/烧录；调用方决定用号池预占号还是设备实际回读值。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from ...config import Config
from . import firmware_service, oem_bin, oem_text
from .flow_manager import (
    OEM_TFTP_DIR, load_config, product_tftp_dir, station_oem_name,
)


def write_station_oem(line: str, station_ip: str, sn0: str, sn1: str,
                      mac0: str = "", mac1: str = "", product: Optional[dict] = None,
                      tftp_root: str = "",
                      preserve_identity: bool = False) -> tuple[list[str], list[str]]:
    """生成并原子写入 oem_<工位IP>.bin。

    preserve_identity=True（返工）：SN0/MAC 留空，仅写 DEVICE_SN=sn1。
    返回 (written_paths, errors)。
    """
    ip = str(station_ip or "").strip()
    if not ip:
        return [], ["station_ip 为空"]
    fields = oem_text.line_fields(
        line, str(sn0 or ""), str(sn1 or ""),
        str(mac0 or ""), str(mac1 or ""), product or {},
        preserve_identity=preserve_identity)
    try:
        blob = oem_bin.build_oem_bin(fields)
    except Exception as e:
        return [], [f"OEM 字段非法: {e}"]

    name = station_oem_name(ip)
    targets = [Path(OEM_TFTP_DIR), product_tftp_dir(line)]
    raw = str(tftp_root or "").strip()
    if raw:
        p = Path(raw)
        if not p.is_absolute():
            p = Config.ATHENA2_ROOT / p
        targets.append(p)
    try:
        pkg = firmware_service.package_dir(load_config())
        if pkg and pkg.is_dir():
            targets.append(pkg)
    except Exception:
        pass

    written, errors, seen = [], [], set()
    for d in targets:
        try:
            d = Path(d).resolve()
            if d in seen:
                continue
            seen.add(d)
            d.mkdir(parents=True, exist_ok=True)
            tmp = d / f".{name}.tmp"
            tmp.write_bytes(blob)
            os.replace(tmp, d / name)
            written.append(str(d / name))
        except Exception as e:
            errors.append(f"{d}: {e}")
    return written, errors
