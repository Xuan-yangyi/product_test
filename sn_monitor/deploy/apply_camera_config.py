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
