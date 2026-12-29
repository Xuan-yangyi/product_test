#!/usr/bin/env python3
"""把 cfg/camera_config.json 应用到 mediamtx.yml 与 systemd drop-in。

用法：
  python3 apply_camera_config.py [--config PATH] [--mediamtx PATH] [--systemd]
不传 --config 时按 PT_CAMERA_CONFIG → /data/product_test/cfg/camera_config.json。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import camera_config  # noqa: E402


def rewrite_mediamtx(path: Path, cfg: dict) -> list[str]:
    text = path.read_text(encoding="utf-8")
    orig = text
    screen = cfg["screen"]["rtsp"]
    front = cfg["front"]["rtsp"]
    # 仅替换这两个 path 的 source 行
    def repl_block(name: str, url: str, body: str) -> str:
        pat = re.compile(
            rf"(^  {re.escape(name)}:\n(?:    [^\n]*\n)*?    source: )\S+",
            re.M)
        return pat.sub(lambda m: m.group(1) + url, body, count=1)

    text = repl_block("cam_screen_raw", screen, text)
    text = repl_block("cam_front_passthrough", front, text)
    changes = []
    if text != orig:
        path.write_text(text, encoding="utf-8")
        changes.append(str(path))
    return changes


def write_dropin(path: Path, envs: dict[str, str]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "[Service]\n" + "".join(f"Environment={k}={v}\n"
                                   for k, v in envs.items())
    path.write_text(body, encoding="utf-8")
    return str(path)


def _with_host(url: str, ip: str) -> str:
    """只换主机名，保留协议/账号/端口/路径（背面面板用 stream2，不能被配置里的 stream1 覆盖）。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.hostname or not ip:
        return url
    userinfo = ""
    if parts.username:
        userinfo = parts.username + ((":" + parts.password) if parts.password else "") + "@"
    netloc = userinfo + ip + (":%d" % parts.port if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def console_dropin(root: Path, cfg: dict) -> list[str]:
    """控制台的三路地址写在单元 Environment 里，改配置后必须同步，否则重启会退回旧 IP。"""
    unit = root / "product-test-console.service"
    if not unit.is_file():
        return []
    text = unit.read_text(encoding="utf-8")
    envs = {}
    for role in ("front", "back", "screen"):
        key = "PT_CAMERA_%s_RTSP" % role.upper()
        m = re.search(r"^Environment=%s=(\S+)" % key, text, re.M)
        if not m:
            continue
        ip = (cfg.get(role) or {}).get("rtsp", "")
        ip = urlsplit(ip).hostname or "" if ip else ""
        if not ip:
            continue
        envs[key] = _with_host(m.group(1), ip)
    if not envs:
        return []
    path = root / "product-test-console.service.d" / "camera.conf"
    return [write_dropin(path, envs)]


def sn_monitor_unit(root: Path, cfg: dict) -> list[str]:
    """识别服务的地址写在 ExecStart 的 --rtsp/--rtsp2 里。

    只换主机名、不动码流：识别要主码流(stream1)，预览配置里是子码流(stream2)，
    整条替换会让识别拿到 640x480 的小图。
    """
    unit = root / "product-test-sn-monitor.service"
    if not unit.is_file():
        return []
    text = unit.read_text(encoding="utf-8")
    orig = text
    for flag, role in (("--rtsp", "front"), ("--rtsp2", "back")):
        m = re.search(r"(%s\s+)(\S+)" % re.escape(flag), text)
        if not m:
            continue
        host = urlsplit((cfg.get(role) or {}).get("rtsp", "")).hostname or ""
        if not host:
            continue
        text = text[:m.start(2)] + _with_host(m.group(2), host) + text[m.end(2):]
    if text != orig:
        unit.write_text(text, encoding="utf-8")
        return [str(unit)]
    return []


def apply_systemd(cfg: dict, root: Path = Path("/etc/systemd/system")) -> list[str]:
    written = []
    relay = root / "pt-preview-relay.service.d" / "override.conf"
    sup = root / "pt-preview-supervisor.service.d" / "override.conf"
    if (root / "pt-preview-relay.service").exists() or relay.exists():
        written.append(write_dropin(relay, {
            "PREVIEW_RTSP_FRONT": cfg["front"]["rtsp"],
            "PREVIEW_RTSP_BACK": cfg["back"]["rtsp"],
        }))
    if (root / "pt-preview-supervisor.service").exists() or sup.exists():
        written.append(write_dropin(sup, {
            "FRONT_RTSP": cfg["front"]["rtsp"],
            "BACK_RTSP": cfg["back"]["rtsp"],
        }))
    written += console_dropin(root, cfg)
    written += sn_monitor_unit(root, cfg)
    return written


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--mediamtx", default="/data/product_test/mediamtx.yml")
    ap.add_argument("--systemd", action="store_true")
    args = ap.parse_args()
    if args.config:
        import os
        os.environ["PT_CAMERA_CONFIG"] = args.config
    cfg = camera_config.load()
    changed = []
    mt = Path(args.mediamtx)
    if mt.is_file():
        changed += rewrite_mediamtx(mt, cfg)
    if args.systemd:
        changed += apply_systemd(cfg)
    print("front:", cfg["front"]["rtsp"])
    print("screen:", cfg["screen"]["rtsp"])
    print("back:", cfg["back"]["rtsp"])
    print("updated:", ", ".join(changed) if changed else "(no change)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
