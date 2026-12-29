#!/usr/bin/env python3
"""历史回填：接口循环 pass 过的设备，补 OEM 绑定记录并把号池置 used。

背景：2026-12-29 之前 interface_loop 只生成 oem_<IP>.bin，从不写
oem_sn_pool / oem_bindings，导致资源模块「OEM 数据」里这些板子一直是 unused、
没有使用时间/归属型号。新代码已在烧录时回写；本脚本处理存量。

默认 dry-run，只打印将补哪些行；确认后加 --apply 执行。

用法（在平台后端目录，用服务同一数据目录）：
    python3 scripts/backfill_oem_bindings.py            # 预演
    python3 scripts/backfill_oem_bindings.py --apply    # 执行
"""
from __future__ import annotations

import argparse
import json
import sqlite3

from backend.config import Config
from backend.services.oem_service import get_oem_service


def _rows() -> list[dict]:
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=15)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute("""
            SELECT r.task_id, r.device_sn, r.test_id, r.finished_at,
                   t.line, t.product_model, t.station_ip, t.wo_no,
                   t.order_type, t.oem_config
              FROM interface_loop_runs r
              JOIN interface_loop_tasks t ON t.id = r.task_id
             WHERE r.passed = 1
               AND COALESCE(r.device_sn, '') <> ''
               AND COALESCE(t.order_type, 'production') <> 'rework'
               AND NOT EXISTS (
                   SELECT 1 FROM oem_bindings b
                    WHERE b.sn1 = r.device_sn
                      AND b.result IN ('pass', 'fail', 'burned'))
             ORDER BY r.id
        """).fetchall()
        return [dict(x) for x in rows]
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写入（默认只预演）")
    args = ap.parse_args()

    rows = _rows()
    print(f"待回填 {len(rows)} 条")
    for r in rows:
        line = str(r.get("line") or "SE13")
        ds = str(r.get("device_sn") or "")
        model = str(r.get("product_model") or line)
        print(f"  {line:4} {ds:24} model={model:16} test_id={r.get('test_id') or '-'}")
        if not args.apply:
            continue
        pf = {"product": model}
        try:
            raw = r.get("oem_config") or "{}"
            cfg = json.loads(raw) if isinstance(raw, str) else (raw or {})
            for k in ("product_type", "module_type", "dts_type", "product",
                      "chip", "hw_version", "vender"):
                if str(cfg.get(k) or "").strip():
                    pf[k] = str(cfg[k]).strip()
        except Exception:
            pass
        if not pf.get("product"):
            pf["product"] = model
        res = get_oem_service().mark_used_from_loop(
            line=line, sn0=ds, sn1=ds, mac0="", mac1="",
            product_fields=pf,
            device_ip=str(r.get("station_ip") or ""),
            test_id=str(r.get("test_id") or ""),
            batch=str(r.get("wo_no") or ""),
            result="pass")
        print(f"    -> {res}")
    if not args.apply:
        print("预演结束；确认无误后加 --apply 执行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
