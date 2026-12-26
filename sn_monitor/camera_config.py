"""相机地址统一读取 `cfg/camera_config.json`。

优先级：环境变量（PREVIEW_RTSP_<NAME> / PT_CAMERA_<NAME>_RTSP）> 配置文件 > 默认值。
默认值只作为最后兜底：front=.9/stream2、screen=.10/stream1、back=.8/stream1。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    "front": {"rtsp": "rtsp://admin:123456@192.168.150.9:554/stream2",
              "snapshot": "http://192.168.150.9/cgi-bin/snapshot"},
    "screen": {"rtsp": "rtsp://192.168.150.10:554/stream1",
               "snapshot": "http://192.168.150.10/cgi-bin/snapshot"},
    "back": {"rtsp": "rtsp://admin:123456@192.168.150.8:554/stream1",
             "snapshot": "http://192.168.150.8/cgi-bin/snapshot"},
}


def config_path() -> Path:
    env = os.environ.get("PT_CAMERA_CONFIG")
    if env:
        return Path(env)
    for p in (Path("/data/product_test/cfg/camera_config.json"),
              Path(__file__).resolve().parents[1] / "cfg" / "camera_config.json"):
        if p.is_file():
            return p
    return Path("/data/product_test/cfg/camera_config.json")


def load() -> dict:
    data: dict = {}
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = raw
    except Exception:
        data = {}
    out = {name: dict(vals) for name, vals in DEFAULTS.items()}
    for name, vals in (data or {}).items():
        if isinstance(vals, dict):
            out.setdefault(name, {}).update(vals)
    return out


def _env(name: str, key: str) -> str:
    for var in (f"PREVIEW_{key.upper()}_{name.upper()}",
                f"PT_CAMERA_{name.upper()}_{key.upper()}"):
        val = (os.environ.get(var) or "").strip()
        if val:
            return val
    return ""


def rtsp(name: str) -> str:
    return _env(name, "rtsp") or str((load().get(name) or {}).get("rtsp") or "")


def snapshot(name: str) -> str:
    return (_env(name, "snapshot")
            or str((load().get(name) or {}).get("snapshot") or ""))
