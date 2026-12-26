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
import time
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


# ---------------------------------------------------------------------------
# 磁盘 / 日志 / 备份 上限与告警（P1-8）
# ---------------------------------------------------------------------------
_STORAGE_LIMITS_DEFAULT = {
    "disk_warn_percent": 85,
    "disk_critical_percent": 95,
    "log_dir_max_mb": 2048,
    "backups_max_count": 40,
    "results_db_max_mb": 2048,
}
_STATUS_CACHE: Optional[dict] = None
_STATUS_CACHE_TS = 0.0


def _limits() -> dict:
    import json
    limits = dict(_STORAGE_LIMITS_DEFAULT)
    path = Config.CFG_DIR / "storage_config.json"
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in limits:
                    if k in data:
                        limits[k] = data[k]
    except Exception as e:
        logger.warning(f"读取 storage_config.json 失败（用默认值）: {e}")
    return limits


def _dir_bytes(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    except Exception:
        pass
    return total


def _mb(n: int) -> float:
    return round(n / 1024 / 1024, 2)


def storage_status(force: bool = False) -> dict:
    """返回磁盘/日志/DB/备份占用与超限告警，供状态栏和 API 使用。"""
    global _STATUS_CACHE, _STATUS_CACHE_TS
    now = time.time()
    if (not force) and _STATUS_CACHE and now - _STATUS_CACHE_TS < 30:
        return _STATUS_CACHE
    limits = _limits()
    root = Config.ATHENA2_ROOT
    try:
        usage = shutil.disk_usage(str(root))
        total_gb = round(usage.total / 2**30, 1)
        free_gb = round(usage.free / 2**30, 1)
        used_percent = round(usage.used * 100.0 / usage.total, 1) if usage.total else 0.0
    except Exception:
        total_gb = free_gb = 0.0
        used_percent = 0.0

    log_dir = Config.LOG_DIR
    log_mb = _mb(_dir_bytes(log_dir))
    db_path = Config.DATA_DIR / "results.db"
    try:
        db_mb = _mb(db_path.stat().st_size) if db_path.exists() else 0.0
    except OSError:
        db_mb = 0.0
    backups = root / "backups"
    try:
        backups_count = sum(1 for p in backups.iterdir()) if backups.is_dir() else 0
    except OSError:
        backups_count = 0

    warnings = []
    level = "ok"
    if used_percent >= float(limits["disk_critical_percent"]):
        level = "critical"
        warnings.append(
            f"磁盘使用 {used_percent}%（阈值 {limits['disk_critical_percent']}%）")
    elif used_percent >= float(limits["disk_warn_percent"]):
        level = "warn"
        warnings.append(
            f"磁盘使用 {used_percent}%（阈值 {limits['disk_warn_percent']}%）")
    if log_mb >= float(limits["log_dir_max_mb"]):
        level = "critical" if level == "critical" else "warn"
        warnings.append(f"日志目录 {log_mb}MB（上限 {limits['log_dir_max_mb']}MB）")
    if db_mb >= float(limits["results_db_max_mb"]):
        level = "critical" if level == "critical" else "warn"
        warnings.append(f"results.db {db_mb}MB（上限 {limits['results_db_max_mb']}MB）")
    if backups_count >= int(limits["backups_max_count"]):
        level = "critical" if level == "critical" else "warn"
        warnings.append(
            f"备份目录 {backups_count} 项（上限 {limits['backups_max_count']}）")

    out = {
        "level": level,
        "warnings": warnings,
        "disk": {"total_gb": total_gb, "free_gb": free_gb,
                 "used_percent": used_percent},
        "log_mb": log_mb,
        "results_db_mb": db_mb,
        "backups_count": backups_count,
        "limits": limits,
    }
    _STATUS_CACHE = out
    _STATUS_CACHE_TS = now
    return out
