"""测试结果落盘：除 SQLite 外，再写一份文件到「数据保存位置」。

为什么要有文件：
- 盒子换机/清库时结果还在；
- 产线可以把 SSD 拔下来直接带走结果；
- 文件里带 SN/MAC 与 OEM 批次，便于和 IDH 对账。

目录：<数据保存位置>/test_results/<test_type>/<YYYY-MM-DD>/<test_id>.json
汇总：<数据保存位置>/test_results/index.csv（每条测试追加一行）
"""
from __future__ import annotations

import csv
import json
import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from ..config import Config
from . import storage_service

logger = logging.getLogger(__name__)

CSV_HEADER = ["test_id", "finished_at", "test_type", "product_model", "device_ip",
              "sn", "mac", "batch", "status", "passed", "failed", "skipped", "duration_seconds"]


def _binding_for_test(test_id: str) -> dict:
    """按 test_id 取 OEM 绑定里的 SN/MAC/批次（没有就返回空）。"""
    if not test_id:
        return {}
    try:
        con = sqlite3.connect(str(Config.DATA_DIR / "results.db"), timeout=10)
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(
                "SELECT sn0, sn1, mac0, mac1, batch FROM oem_bindings WHERE test_id=? "
                "ORDER BY id DESC LIMIT 1", (test_id,)).fetchone()
            return dict(row) if row else {}
        finally:
            con.close()
    except Exception:
        return {}


def save_test_result(task: dict, status: dict | None = None) -> str:
    """把一次测试的最终结果写成 JSON + 追加 CSV。失败只记日志，不影响测试主流程。"""
    try:
        test_id = str(task.get("test_id") or "")
        if not test_id:
            return ""
        test_type = str(task.get("test_type") or "unknown")
        finished = task.get("finished_at") or datetime.now()
        if isinstance(finished, datetime):
            finished = finished.isoformat(timespec="seconds")
        finished = str(finished)
        day = finished[:10] if len(finished) >= 10 else datetime.now().strftime("%Y-%m-%d")

        bind = _binding_for_test(test_id)
        steps = []
        for r in (status or {}).get("results", []) or []:
            steps.append({
                "name": r.get("name"),
                "result": r.get("result"),
                "duration": r.get("duration"),
                "message": (r.get("message") or "")[:1000],
            })

        record = {
            "test_id": test_id,
            "test_type": test_type,
            "product_model": task.get("product_model", ""),
            "device_ip": task.get("device_ip", ""),
            "status": task.get("status", ""),
            "passed": task.get("passed", 0),
            "failed": task.get("failed", 0),
            "skipped": task.get("skipped", 0),
            "total_steps": task.get("total_steps", len(steps)),
            "duration_seconds": task.get("duration_seconds", 0),
            "created_at": str(task.get("created_at", "")),
            "finished_at": finished,
            "sn": bind.get("sn0") or task.get("serial_number") or task.get("board_sn") or "",
            "sn1": bind.get("sn1", ""),
            "mac": bind.get("mac0", ""),
            "mac1": bind.get("mac1", ""),
            "batch": bind.get("batch", ""),
            "steps": steps,
        }

        root = storage_service.data_root() / "test_results"
        out_dir = root / test_type / day
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{test_id}.json"
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, indent=2)
        tmp.replace(path)

        # 汇总 CSV：追加一行，方便用 Excel 直接看
        csv_path = root / "index.csv"
        new_file = not csv_path.exists()
        with open(csv_path, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(CSV_HEADER)
            w.writerow([record["test_id"], record["finished_at"], record["test_type"],
                        record["product_model"], record["device_ip"], record["sn"], record["mac"],
                        record["batch"], record["status"], record["passed"], record["failed"],
                        record["skipped"], record["duration_seconds"]])
        return str(path)
    except Exception as e:
        logger.warning(f"测试结果落盘失败（忽略）: {e}")
        return ""
