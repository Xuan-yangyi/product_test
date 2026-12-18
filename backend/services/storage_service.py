"""数据保存位置（测试日志 / 抓拍图 / AI 报告）。

默认都放在 /data（盒子 eMMC），空间有限。后续接 SSD 后，在配置页把「数据保存位置」
切到 SSD 挂载点即可，新产生的日志/抓拍/报告写到新位置；数据库（results.db）仍留在
/data，不动，避免迁移期间丢数据。

目录约定（root 为配置的保存位置）：
    root/log            测试与生产日志
    root/sn_captures    SN 抓拍图
    root/ai_reports     AI 报告 JSON
默认 root = Config.DATA_DIR；为兼容历史，root 为默认值时日志仍用 ATHENA2_ROOT/log。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Optional

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "storage_config.json"
LEGACY_DATA = Config.DATA_DIR
LEGACY_LOG = Config.LOG_DIR

# 这些挂载点不可能是「保存位置」，列出来只会干扰选择
_SKIP_FS = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2",
            "overlay", "squashfs", "debugfs", "tracefs", "securityfs", "pstore",
            "bpf", "autofs", "mqueue", "hugetlbfs", "configfs", "fusectl", "ramfs"}
_SKIP_PREFIX = ("/proc", "/sys", "/dev", "/run", "/snap", "/boot", "/recovery", "/media/root-ro")


def _load() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:
        data = {}
    root = str(data.get("root") or "").strip()
    return {"root": root}


def _save(root: str) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"root": root}, f, ensure_ascii=False, indent=2)
    tmp.replace(CONFIG_PATH)


def data_root() -> Path:
    """当前数据保存根目录（默认 /data/product_test/data）。"""
    root = _load()["root"]
    return Path(root) if root else LEGACY_DATA


def logs_dir() -> Path:
    root = data_root()
    # 默认位置保持历史行为：日志在 ATHENA2_ROOT/log，不强制搬进 data/
    return (LEGACY_LOG if root == LEGACY_DATA else root / "log")


def captures_dir() -> Path:
    """抓拍图根目录（其下按 SN 分目录，DB 里存 sn_captures/... 相对路径）。"""
    return data_root() / "sn_captures"


def reports_dir() -> Path:
    return data_root() / "ai_reports"


def legacy_captures_dir() -> Path:
    return LEGACY_DATA / "sn_captures"


def legacy_reports_dir() -> Path:
    return LEGACY_DATA / "ai_reports"


def apply() -> None:
    """启动/保存后应用：建目录 + 让 Config.LOG_DIR 指向新位置。"""
    root = data_root()
    for d in (captures_dir(), reports_dir(), logs_dir()):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.warning(f"创建存储目录失败 {d}: {e}")
    Config.LOG_DIR = logs_dir()   # 运行期覆盖，后续 Config.LOG_DIR 的读取都会跟随


def _free_gb(path: Path) -> tuple[float, float]:
    try:
        usage = shutil.disk_usage(str(path))
        return round(usage.total / 2**30, 1), round(usage.free / 2**30, 1)
    except Exception:
        return 0.0, 0.0


def _writable(path: Path) -> bool:
    try:
        return path.is_dir() and os.access(str(path), os.W_OK)
    except Exception:
        return False


def list_locations() -> list[dict]:
    """列出可选保存位置：真实可写挂载点 + 当前配置。"""
    seen = set()
    items = []

    def add(path: str, note: str = "") -> None:
        p = Path(path)
        try:
            key = str(p.resolve())
        except Exception:
            return
        if key in seen:
            return
        seen.add(key)
        total, free = _free_gb(p)
        items.append({"path": key, "total_gb": total, "free_gb": free,
                      "writable": _writable(p),
                      "current": key == str(data_root().resolve()),
                      "note": note})

    add(str(LEGACY_DATA), "默认（eMMC /data）")
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mnt, fstype = parts[0], parts[1], parts[2]
                if fstype in _SKIP_FS or mnt.startswith(_SKIP_PREFIX) or mnt == "/":
                    continue
                p = Path(mnt)
                if not _writable(p):
                    continue
                note = "外接存储" if mnt not in ("/data", "/media/root-ro", "/media/root-rw", "/boot", "/recovery") else ""
                add(mnt, note)
    except Exception as e:
        logger.warning(f"读取挂载点失败: {e}")

    items.sort(key=lambda x: (not x["current"], not x["writable"], x["path"]))
    return items


def get_config() -> dict:
    root = data_root()
    total, free = _free_gb(root)
    return {"root": str(root), "default_root": str(LEGACY_DATA),
            "total_gb": total, "free_gb": free,
            "logs_dir": str(logs_dir()), "captures_dir": str(captures_dir()),
            "reports_dir": str(reports_dir()),
            "locations": list_locations()}


def set_root(path: str) -> dict:
    """切换保存位置：必须存在、可写；失败抛 ValueError。"""
    text = (path or "").strip()
    if not text:
        raise ValueError("保存位置不能为空")
    p = Path(text)
    if not p.is_dir():
        raise ValueError(f"目录不存在: {p}")
    if not _writable(p):
        raise ValueError(f"目录不可写: {p}")
    root = str(p.resolve())
    _save(root)
    apply()
    logger.info(f"数据保存位置已切换到 {root}")
    return get_config()
