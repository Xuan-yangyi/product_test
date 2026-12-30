"""三路相机 IP 的读写与冲突校验（调机预览「相机设置」用）。

为什么单独一层：
  * `cfg/camera_config.json` 里每个角色存两条 URL（rtsp / snapshot），网页只想改 IP，
    账号、码流路径、屏幕 ROI 等必须原样保留。
  * 一个工位用三台相机；多工位并列时同网段会有多组相机。三个 IP 撞车会让预览和识别
    串台（多工位最常见的现场故障），所以保存前必须校验三者互不相同。
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlsplit, urlunsplit

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "camera_config.json"

ROLES = ("front", "back", "screen")
LABELS = {"front": "正面", "back": "背面", "screen": "屏幕"}

# 与 sn_monitor/camera_config.py 的 DEFAULTS 保持一致：配置里缺角色时用它兜底，
# 保证页面上永远有三条可编辑记录，不会因为文件内容不全而少一行。
DEFAULTS: Dict[str, Dict[str, str]] = {
    "front": {"rtsp": "rtsp://admin:123456@192.168.150.9:554/stream2",
              "snapshot": "http://192.168.150.9/cgi-bin/snapshot"},
    "screen": {"rtsp": "rtsp://192.168.150.10:554/stream1",
               "snapshot": "http://192.168.150.10/cgi-bin/snapshot"},
    "back": {"rtsp": "rtsp://admin:123456@192.168.150.8:554/stream1",
             "snapshot": "http://192.168.150.8/cgi-bin/snapshot"},
}


# ---------------------------------------------------------------- 地址解析
def host_of(url: str) -> str:
    """取 URL 里的主机名；解析不了返回空串。"""
    try:
        return (urlsplit((url or "").strip()).hostname or "").strip()
    except ValueError:
        return ""


def with_host(url: str, ip: str) -> str:
    """把 URL 的主机名换成 ip，保留协议、账号、端口和路径。"""
    url = (url or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.hostname:
        return url
    userinfo = ""
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += ":" + parts.password
        userinfo += "@"
    netloc = userinfo + ip + (":%d" % parts.port if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


# ---------------------------------------------------------------- 读写配置
def _load_raw() -> Dict[str, Any]:
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:                      # 配置损坏也不能让页面 500
        logger.warning("读取 %s 失败：%s", CONFIG_PATH, exc)
        return {}


def _merged() -> Dict[str, Any]:
    """默认值 + 文件内容；文件里其它键（如 _comment）原样保留。"""
    raw = _load_raw()
    cfg: Dict[str, Any] = {}
    for role in ROLES:
        merged = dict(DEFAULTS[role])
        if isinstance(raw.get(role), dict):
            merged.update(raw[role])
        cfg[role] = merged
    for key, val in raw.items():
        if key not in cfg:
            cfg[key] = val
    return cfg


def _write(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    tmp.replace(CONFIG_PATH)


def snapshot() -> Dict[str, Any]:
    cfg = _merged()
    return {
        "ok": True,
        "config_path": str(CONFIG_PATH),
        "devices": [
            {
                "role": role,
                "label": LABELS[role],
                "ip": host_of(cfg[role].get("rtsp", ""))
                      or host_of(cfg[role].get("snapshot", "")),
                "rtsp": cfg[role].get("rtsp", ""),
                "snapshot": cfg[role].get("snapshot", ""),
            }
            for role in ROLES
        ],
    }


# ---------------------------------------------------------------- 校验与保存
def _parse_ip(role: str, value: Any) -> str:
    ip = str((value.get("ip") if isinstance(value, dict) else value) or "").strip()
    label = LABELS[role]
    if not ip:
        raise ValueError("%s相机 IP 不能为空" % label)
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        raise ValueError("%s相机 IP 格式不对：%s" % (label, ip))
    if parsed.version != 4:
        raise ValueError("%s相机 IP 只支持 IPv4：%s" % (label, ip))
    return str(parsed)


def update(payload: Dict[str, Any], client: str = "") -> Dict[str, Any]:
    """改 IP 并落盘。返回新的三路配置 + 实际改写的字段。

    client="qt" 表示修改来自 HDMI 控制台自己：它保存后会就地切源，
    不需要（也不能）重启控制台，否则整屏黑一下，看起来像崩溃。
    """
    if not isinstance(payload, dict) or not payload:
        raise ValueError("请求体必须是包含相机角色的 JSON 对象")

    changes: Dict[str, str] = {}
    for role, value in payload.items():
        if role not in ROLES:
            raise ValueError("未知的相机角色：%s（只支持 front/back/screen）" % role)
        changes[role] = _parse_ip(role, value)

    cfg = _merged()
    final_ips = {role: host_of(cfg[role].get("rtsp", "")) for role in ROLES}
    final_ips.update(changes)

    # 冲突校验：三路必须指向不同设备，否则多工位时预览/识别会串台
    seen: Dict[str, str] = {}
    for role in ROLES:
        ip = final_ips[role]
        if not ip:
            raise ValueError("%s相机地址里解析不到 IP，请先在配置文件中补全" % LABELS[role])
        if ip in seen:
            raise ValueError("%s与%s相机 IP 相同（%s），三路必须不同"
                             % (LABELS[seen[ip]], LABELS[role], ip))
        seen[ip] = role

    changed: List[str] = []
    for role, ip in changes.items():
        for key in ("rtsp", "snapshot"):
            old = cfg[role].get(key) or ""
            new = with_host(old, ip)
            if new and new != old:
                cfg[role][key] = new
                changed.append("%s.%s" % (role, key))

    if changed:
        _write(cfg)

    result: Dict[str, Any] = dict(snapshot())
    result["changed"] = changed
    result["restart_required"] = bool(changed)
    if changed:
        result["apply"] = _apply(CONFIG_PATH, set(changes), client)
    return result


# ---------------------------------------------------------------- 下发（尽力而为）
def _apply(config_path: Path, roles: set, client: str = "") -> Dict[str, Any]:
    """把手改的配置同步到 mediamtx / systemd drop-in。

    .57 开发机上通常既没有 /data/product_test/mediamtx.yml 也没有写 /etc 的权限，
    所以这里只尽力而为：失败只回报原因，不影响「已经保存」这个事实。
    """
    script = (Path(__file__).resolve().parents[2]
              / "sn_monitor" / "deploy" / "apply_camera_config.py")
    if not script.is_file():
        return {"ok": False, "reason": "apply_camera_config.py 不存在"}
    cmd = [sys.executable, str(script), "--config", str(config_path)]
    if os.access("/etc/systemd/system", os.W_OK):
        cmd.append("--systemd")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception as exc:
        return {"ok": False, "reason": "调用下发脚本失败：%s" % exc}
    out = (proc.stdout or "").strip()
    restarted = _restart_services(roles, client)
    return {
        "ok": proc.returncode == 0,
        "output": out.splitlines()[-6:],
        "restarted": restarted,
        "reason": (proc.stderr or "").strip().splitlines()[-2:] if proc.returncode else "",
    }


# 写完 drop-in / mediamtx.yml 只是「配置生效」的一半：服务不重启仍跑旧地址。
# 盒子上后端以 root 运行，可以顺手重启；.57 这类非 root 环境跳过并如实回报。
#
# 按「改了哪一路」只重启真正需要的那几个，减少无关中断：
#   front/back：网页中继(relay/supervisor，推 cam_front/cam_back) + SN 识别(--rtsp/--rtsp2)
#   screen    ：mediamtx 的 cam_screen_raw.source
#   console   ：只在**网页**改 IP 时重启（控制台自己感知不到配置变化）；
#               从控制台发起时它自己会就地切源，重启会让整屏黑一下、像崩溃。
_RESTART_BY_ROLE = {
    "front": ("pt-preview-relay", "pt-preview-supervisor", "product-test-sn-monitor"),
    "back": ("pt-preview-relay", "pt-preview-supervisor", "product-test-sn-monitor"),
    "screen": ("product-test-mediamtx",),
}


def _restart_services(roles: set, client: str = "") -> List[str]:
    if os.geteuid() != 0:
        return []
    wanted: List[str] = []
    for role in ("front", "back", "screen"):
        if role not in roles:
            continue
        for unit in _RESTART_BY_ROLE.get(role, ()):
            if unit not in wanted:
                wanted.append(unit)
    if wanted and client != "qt":
        wanted.append("product-test-console")
    units = [u for u in wanted
             if Path("/etc/systemd/system/%s.service" % u).exists()
             or Path("/lib/systemd/system/%s.service" % u).exists()
             or Path("/usr/lib/systemd/system/%s.service" % u).exists()]
    if not units:
        return []
    try:
        subprocess.run(["systemctl", "daemon-reload"],
                       capture_output=True, text=True, timeout=30)
        subprocess.run(["systemctl", "try-restart", *units],
                       capture_output=True, text=True, timeout=40)
    except Exception as exc:
        logger.warning("重启中继服务失败：%s", exc)
        return []
    return units
