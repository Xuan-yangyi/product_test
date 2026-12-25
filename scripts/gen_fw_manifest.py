#!/usr/bin/env python3
"""从一块已烧录目标固件的板子读取 bm_version，生成固件包内的 fw_version.json。

示例：
    python3 scripts/gen_fw_manifest.py --ip 10.80.40.55 --line SE13 \
        --out data/Firmware/SE13/fw_version.json

只写入 SDK / libsophon / U-Boot / Kernel；U-Boot、Kernel 保留完整 commit，
BL2/BL31 不写入（接口测试不判断）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.engine.ssh_client import SSHClient  # noqa: E402
from backend.services import firmware_version as fwv  # noqa: E402


def _read_bm_version(args) -> str:
    if args.from_file:
        return Path(args.from_file).read_text(encoding="utf-8", errors="ignore")
    ssh = SSHClient()
    if not ssh.connect(args.ip, user=args.user, password=args.password,
                       timeout=args.timeout):
        raise SystemExit(f"SSH 连接 {args.ip} 失败")
    try:
        out, err, _code = ssh.exec_cmd("bm_version", timeout=30)
        if not (out or "").strip():
            out, err, _code = ssh.exec_cmd(
                "bm_version", timeout=30, sudo=True, sudo_password=args.password)
        return (out or "") + "\n" + (err or "")
    finally:
        ssh.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", help="已烧录目标固件的板子 IP")
    ap.add_argument("--user", default="linaro")
    ap.add_argument("--password", default="linaro")
    ap.add_argument("--timeout", type=int, default=10)
    ap.add_argument("--line", default="SE13")
    ap.add_argument("--from-file", help="直接读取已保存的 bm_version 文本")
    ap.add_argument("--out", required=True, help="输出 fw_version.json 路径")
    args = ap.parse_args()
    if not args.from_file and not args.ip:
        ap.error("--ip 或 --from-file 至少提供一个")

    text = _read_bm_version(args)
    actual = fwv.parse_bm_version(text)
    missing = [k for k in fwv.REQUIRED_FIELDS if not actual.get(k)]
    if missing:
        print(f"bm_version 未解析到必填字段: {', '.join(missing)}", file=sys.stderr)
        print(text[-1000:], file=sys.stderr)
        return 2

    data = {"line": args.line}
    for key in fwv.OPTIONAL_FIELDS + fwv.REQUIRED_FIELDS:
        if actual.get(key):
            data[key] = actual[key]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(f"已生成 {out}")
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
