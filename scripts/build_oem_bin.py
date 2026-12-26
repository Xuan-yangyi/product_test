#!/usr/bin/env python3
"""按工单生成 oem_<工位IP>.bin（供产测/真板模拟使用）。

用法（在 SE9 的 /data/product_test 目录下执行）：

    python3 scripts/build_oem_bin.py \
        --test-code FLOWVAL1 --wo-no HQSN20261226003-ZB \
        --line SM13 --station-ip 192.168.1.10 \
        --out /tmp/oem_sm13.bin

规则：
- 取工单里**第一条没有 claim 的行**（与 interface_loop 的领取顺序一致）
- SE13：只写 DEVICE_SN + 产品字段，SN/MAC 留空（U-Boot 沿用 boot1 原值）
- SM13：写 SN/DEVICE_SN/MAC0/MAC1 + 产品字段
- 字段默认值来自工单 oem_config，缺省回退到产品线默认
- 只写文件，不碰设备；写设备请用 scripts/oem_clear.py restore
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.services import idh_service  # noqa: E402
from backend.services.production import oem_bin, oem_text  # noqa: E402

DB = ROOT / "data" / "results.db"


def _claimed(code: str) -> set[str]:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    try:
        return {r["device_sn"] for r in con.execute(
            "select device_sn from interface_loop_sn_claims where test_code=?",
            (code,))}
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-code", required=True)
    ap.add_argument("--wo-no", required=True)
    ap.add_argument("--line", required=True, choices=["SE13", "SM13"])
    ap.add_argument("--station-ip", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--device-sn", default="", help="指定 DEVICE_SN（默认取第一条未领取行）")
    args = ap.parse_args()

    code = args.test_code.strip().upper()
    line = args.line.upper()
    order = idh_service.fetch_work_order(args.wo_no, code)
    oem_cfg = order.get("oem_config") or {}
    opts = order.get("test_options") or {}
    items = idh_service._work_order_claim_items(code, args.wo_no)
    if not items:
        print("ERROR: 工单没有可用行（检查 test_code/wo_no 或 IDH 连通性）")
        return 2
    used = _claimed(code)
    target = None
    if args.device_sn:
        target = next((x for x in items if x["device_sn"] == args.device_sn), None)
    else:
        target = next((x for x in items if x["device_sn"] not in used), None)
    if not target:
        print(f"ERROR: 没有未领取的 SN（已用 {len(used)} / 共 {len(items)}）")
        return 3

    fields = oem_text.line_fields(
        line, target.get("sn") or "", target["device_sn"],
        target.get("mac0") or "", target.get("mac1") or "", oem_cfg)
    blob = oem_bin.build_oem_bin(fields)
    out = Path(args.out or f"/tmp/oem_{args.station_ip.replace('.', '_')}.bin")
    out.write_bytes(blob)

    print("TARGET:", json.dumps(target, ensure_ascii=False))
    print("FIELDS:", json.dumps(fields, ensure_ascii=False))
    print("ENABLED_OPTIONS:", sum(1 for v in opts.values() if v))
    print("WROTE:", out, len(blob))
    print("PARSE:", json.dumps(oem_bin.parse_oem_bin(blob), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
