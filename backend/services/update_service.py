"""软件 OTA 升级

- 从内网/指定服务器读取版本清单 JSON，比较当前 VERSION
- 手动检查或后台定期检查；发现新版本由前端弹窗提示
- 升级交给独立的 scripts/ota_update.py（systemd-run 启动，不受主服务重启影响）
- 升级失败自动回滚旧版本，回滚后旧版本继续可用

清单格式：
{
  "version": "2.2.1",
  "url": "http://123.56.73.173/product-test-ota/product_test_ota_2.2.1_arm64v8.tar.gz",
  "sha256": "....",
  "size": 12345678,
  "notes": "更新内容...",
  "released_at": "2026-12-23"
}
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "update_config.json"
OTA_DIR = Config.DATA_DIR / "ota"
STATUS_PATH = OTA_DIR / "status.json"
VERSION_PATH = Config.ATHENA2_ROOT / "VERSION"

DEFAULT_CONFIG = {
    "manifest_url": "http://123.56.73.173/product-test-ota/product_test_update.json",
    "auto_check": True,
    "interval_hours": 6,
}

_BUSY_STATES = ("downloading", "verifying", "extracting", "backing_up",
                "installing", "restarting", "rolling_back")
_lock = threading.Lock()
_scheduler_started = False
_cache = {"checked_at": 0.0, "manifest": None, "error": ""}


def current_version() -> str:
    try:
        v = VERSION_PATH.read_text(encoding="utf-8").strip()
        return v or "0.0.0"
    except Exception:
        return "0.0.0"


def _version_tuple(v: str) -> tuple:
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(x) for x in nums[:4]) if nums else (0,)


def _load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) or {}
        cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    except Exception:
        pass
    return cfg


def _save_config(cfg: dict) -> dict:
    data = {
        "manifest_url": str(cfg.get("manifest_url") or DEFAULT_CONFIG["manifest_url"]).strip(),
        "auto_check": bool(cfg.get("auto_check", True)),
        "interval_hours": max(0.25, float(cfg.get("interval_hours") or 6)),
    }
    if not data["manifest_url"].startswith(("http://", "https://")):
        raise ValueError("版本清单地址必须是 http(s) URL")
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    return data


def update_config(payload: dict) -> dict:
    cfg = _load_config()
    if "manifest_url" in payload:
        cfg["manifest_url"] = payload["manifest_url"]
    if "auto_check" in payload:
        cfg["auto_check"] = payload["auto_check"]
    if "interval_hours" in payload:
        cfg["interval_hours"] = payload["interval_hours"]
    return _save_config(cfg)


def public_config() -> dict:
    return {**_load_config(), "current_version": current_version()}


def fetch_manifest(url: str, timeout: float = 12) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="ignore")
    data = json.loads(raw)
    if not isinstance(data, dict) or not data.get("version"):
        raise RuntimeError("版本清单格式错误：缺少 version")
    if not data.get("url"):
        raise RuntimeError("版本清单格式错误：缺少 url")
    return data


def check_update(force: bool = False) -> dict:
    cfg = _load_config()
    url = cfg["manifest_url"]
    try:
        m = fetch_manifest(url)
        latest = str(m.get("version") or "")
        available = _version_tuple(latest) > _version_tuple(current_version())
        result = {
            "ok": True,
            "current_version": current_version(),
            "latest_version": latest,
            "available": available,
            "url": m.get("url") or "",
            "sha256": str(m.get("sha256") or ""),
            "size": int(m.get("size") or 0),
            "notes": str(m.get("notes") or ""),
            "released_at": str(m.get("released_at") or ""),
            "manifest_url": url,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }
        with _lock:
            _cache.update(checked_at=time.time(), manifest=result, error="")
        return result
    except Exception as e:
        with _lock:
            _cache.update(checked_at=time.time(), error=str(e))
        raise RuntimeError(f"检查更新失败：{e}")


def _read_status() -> dict:
    try:
        data = json.loads(STATUS_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        data = {}
    if not data:
        data = {"state": "idle", "percent": 0, "message": "未开始"}
    data.setdefault("state", "idle")
    data.setdefault("percent", 0)
    data.setdefault("message", "")
    return data


def _write_status(data: dict) -> None:
    OTA_DIR.mkdir(parents=True, exist_ok=True)
    data = {**data, "updated_at": datetime.now().isoformat(timespec="seconds")}
    tmp = STATUS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS_PATH)


def _active_tests() -> list[str]:
    """返回正在运行的测试名称；有测试时禁止升级（会重启服务）。"""
    active: list[str] = []
    try:
        from .production.station_loop import get_station_task_manager
        for t in get_station_task_manager().list():
            if t.get("status") in ("running", "pausing", "paused", "interrupted"):
                active.append(f"工位任务 {t.get('name') or t.get('station_ip') or t.get('id')}")
    except Exception:
        pass
    try:
        from .production.flow_manager import get_flow_manager
        for f in get_flow_manager().list(50):
            if f.get("status") == "running":
                active.append(f"生产流程 {f.get('flow_id')}")
    except Exception:
        pass
    try:
        from ..api.dependencies import get_test_manager
        for t in get_test_manager().get_all_tests() or []:
            if t.get("status") in ("running", "paused", "pausing"):
                active.append(f"测试 {t.get('test_id')}")
    except Exception:
        pass
    return active


def status() -> dict:
    st = _read_status()
    with _lock:
        cached = dict(_cache.get("manifest") or {})
        err = _cache.get("error") or ""
        checked_at = _cache.get("checked_at") or 0
    if cached:
        # 缓存可能来自升级前进程/旧版本；始终按当前 VERSION 重新判断
        cached["current_version"] = current_version()
        cached["available"] = (_version_tuple(cached.get("latest_version"))
                               > _version_tuple(current_version()))
    busy = st.get("state") in _BUSY_STATES
    active = [] if busy else _active_tests()
    return {
        **st,
        "current_version": current_version(),
        "update": cached,
        "check_error": err,
        "checked_at": (datetime.fromtimestamp(checked_at).isoformat(timespec="seconds")
                       if checked_at else ""),
        "busy": busy,
        "active_tests": active,
        "can_update": (not busy) and (not active),
        "config": _load_config(),
    }


def start_update() -> dict:
    st = _read_status()
    if st.get("state") in _BUSY_STATES:
        raise ValueError("升级正在进行中")
    active = _active_tests()
    if active:
        raise ValueError("有测试任务正在运行，暂不能升级：" + "；".join(active[:5]))

    with _lock:
        m = dict(_cache.get("manifest") or {})
    if not m or not m.get("available"):
        m = check_update(force=True)
    if not m.get("available"):
        raise ValueError(f"当前已是最新版本 {current_version()}")
    if not m.get("sha256"):
        raise ValueError("版本清单缺少 sha256，拒绝升级")

    script = Config.ATHENA2_ROOT / "scripts" / "ota_update.py"
    if not script.is_file():
        raise RuntimeError(f"升级脚本不存在: {script}")
    OTA_DIR.mkdir(parents=True, exist_ok=True)
    _write_status({"state": "starting", "percent": 0,
                   "message": f"准备升级到 {m['latest_version']}",
                   "version": m["latest_version"], "error": ""})

    args = [sys.executable, str(script),
            "--root", str(Config.ATHENA2_ROOT),
            "--version", str(m["latest_version"]),
            "--url", str(m["url"]),
            "--sha256", str(m["sha256"]),
            "--status", str(STATUS_PATH),
            "--service", "product-test",
            "--health-url", "http://127.0.0.1:8099/api/health"]
    unit = f"product-test-ota-{int(time.time())}"
    cmd = ["systemd-run", f"--unit={unit}", "--collect", "--property=Type=oneshot",
           "--property=StandardOutput=journal", "--property=StandardError=journal"] + args
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, text=True, timeout=15)
    except Exception as e:
        # 兜底：直接脱离会话运行；若主服务重启会杀掉子进程，日志会提示
        logger.warning(f"systemd-run 启动失败，改用独立进程: {e}")
        log = open(OTA_DIR / "updater.log", "a", encoding="utf-8")
        subprocess.Popen(args, start_new_session=True, stdout=log, stderr=log,
                         close_fds=True)
    logger.info(f"OTA 升级已启动: {current_version()} -> {m['latest_version']}")
    return status()


def _scheduler_loop() -> None:
    global _scheduler_started
    while True:
        try:
            cfg = _load_config()
            with _lock:
                last = float(_cache.get("checked_at") or 0)
            if cfg.get("auto_check") and time.time() - last >= float(cfg["interval_hours"]) * 3600:
                try:
                    check_update(force=True)
                except Exception as e:
                    logger.warning(f"定时检查更新失败: {e}")
        except Exception as e:
            logger.warning(f"更新检查循环异常: {e}")
        time.sleep(60)


def start_scheduler() -> None:
    global _scheduler_started
    with _lock:
        if _scheduler_started:
            return
        _scheduler_started = True
    threading.Thread(target=_scheduler_loop, daemon=True, name="ota-check").start()
    logger.info("软件更新检查线程已启动")
