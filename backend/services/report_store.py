"""AI 报告存储（磁盘持久化 + 内存缓存，TTL 30 分钟）

为什么落盘：服务重启/多实例时，纯内存会导致“刚生成的报告点开就 404”。
文件路径：data/ai_reports/<report_id>.json
"""
import json
import os
import re
import threading
import time
import uuid

from ..config import Config
from . import storage_service

TTL_SECONDS = 30 * 60


# report_id 仅允许十六进制字符和连字符，防止路径穿越
_REPORT_ID_RE = re.compile(r"^[0-9a-fA-F-]{1,64}$")

_lock = threading.Lock()
_cache: dict = {}


def _path(report_id: str):
    """返回报告文件路径；非法 id 或越界路径返回 None"""
    if not isinstance(report_id, str) or not _REPORT_ID_RE.fullmatch(report_id):
        return None
    try:
        d = storage_service.reports_dir()
        base = d.resolve()
        p = (d / f"{report_id}.json").resolve()
        p.relative_to(base)
        return p
    except (ValueError, OSError):
        return None


def _cleanup(now: float) -> None:
    """删除过期报告文件（加锁调用）"""
    try:
        d = storage_service.reports_dir()
        if not d.exists():
            return
        for f in d.glob("*.json"):
            try:
                if now - f.stat().st_mtime > TTL_SECONDS:
                    f.unlink(missing_ok=True)
                    _cache.pop(f.stem, None)
            except Exception:
                pass
    except Exception:
        pass


def save(payload: dict) -> str:
    rid = uuid.uuid4().hex[:12]
    record = {**payload, "report_id": rid, "created_at": time.time()}
    with _lock:
        _cache[rid] = record
        _cleanup(time.time())
        try:
            storage_service.reports_dir().mkdir(parents=True, exist_ok=True)
            path = _path(rid)
            if path is not None:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(record, f, ensure_ascii=False)
        except Exception:
            # 落盘失败不影响主流程（内存里仍可读）
            pass
    return rid


def get(report_id: str):
    now = time.time()
    path = _path(report_id)
    with _lock:
        item = _cache.get(report_id)
        if not item and path is not None:
            try:
                legacy = storage_service.legacy_reports_dir() / f"{report_id}.json"
                if not path.exists() and legacy.exists():
                    path = legacy
                if path.exists():
                    with open(path, "r", encoding="utf-8") as f:
                        item = json.load(f)
                    _cache[report_id] = item
            except Exception:
                item = None

        if not item:
            return None

        age = now - float(item.get("created_at", 0))
        if age > TTL_SECONDS:
            _cache.pop(report_id, None)
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except Exception:
                    pass
            return None

        data = dict(item)

    data["age_seconds"] = int(age)
    data["expires_in"] = max(0, int(TTL_SECONDS - age))
    return data