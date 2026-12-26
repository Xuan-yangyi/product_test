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
              "serial_number", "device_sn", "mac0", "mac1", "batch",
              "test_code", "wo_no", "station_no", "status", "passed", "failed",
              "skipped", "total_steps", "duration_seconds"]


def _iso(value) -> str:
    """统一时间字段：datetime -> ISO 字符串，其余原样转字符串。"""
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return str(value or "")


def _rotate_stale_csv(csv_path: Path) -> None:
    """旧版本 index.csv 表头与当前 CSV_HEADER 不一致时先备份，避免新行错列。"""
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return
    try:
        with open(csv_path, "r", encoding="utf-8", newline="") as f:
            first = next(csv.reader(f), [])
    except Exception:
        return
    if first == CSV_HEADER:
        return
    backup = csv_path.with_name(
        f"index_legacy_{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv")
    try:
        csv_path.replace(backup)
        logger.warning(f"结果索引表头已变化，旧文件备份为 {backup.name}")
    except Exception as e:
        logger.warning(f"备份旧结果索引失败（忽略）: {e}")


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
        # 步骤字段必须与 executor/结果详情 API 一致：
        # step_index/step_name/step_label/result/duration_ms/message。
        # 旧导出误用了 name/duration，导致离线文件与页面/IDH 对不上。
        raw_steps = ((status or {}).get("results")
                     if status is not None else None)
        if not raw_steps:
            raw_steps = task.get("steps") or []
        steps = []
        for r in raw_steps:
            if not isinstance(r, dict):
                continue
            duration_ms = r.get("duration_ms")
            if duration_ms is None:
                duration_ms = r.get("duration") or 0
            steps.append({
                "step_index": r.get("step_index"),
                "step_name": r.get("step_name") or r.get("name") or "",
                "step_label": r.get("step_label") or r.get("label") or "",
                "result": r.get("result") or "",
                "duration_ms": duration_ms,
                "message": str(r.get("message") or "")[:1000],
            })

        params = task.get("params") or {}
        sn = bind.get("sn0") or task.get("serial_number") or task.get("board_sn") or ""
        serial_number = (task.get("serial_number") or task.get("board_sn")
                         or params.get("serial_number") or bind.get("sn0") or "")
        device_sn = (task.get("device_sn") or params.get("device_sn")
                     or bind.get("sn1") or "")
        sn1 = bind.get("sn1") or device_sn
        mac0 = (bind.get("mac0") or task.get("mac0")
                or params.get("mac0") or "")
        mac1 = (bind.get("mac1") or task.get("mac1")
                or params.get("mac1") or "")
        batch = (bind.get("batch") or task.get("batch")
                 or params.get("batch") or "")
        test_code = (task.get("test_code") or params.get("test_code") or "")
        wo_no = task.get("wo_no") or params.get("wo_no") or ""
        station_no = (task.get("station_no") or params.get("station_no") or "")
        err = str(task.get("error_message") or task.get("error") or "")
        # 失败项摘要：与结果详情/IDH 的 fail_items 对齐，离线文件也能直接看
        fail_items = [str(x) for x in (task.get("fail_items") or [])
                      if str(x).strip()]
        if not fail_items:
            fail_items = [
                f"{s.get('step_label') or s.get('step_name') or '步骤'}: "
                f"{s.get('message') or '失败'}"
                for s in steps if s.get("result") == "fail"
            ]

        record = {
            "test_id": test_id,
            "test_type": test_type,
            "product_model": task.get("product_model", ""),
            "device_ip": task.get("device_ip", ""),
            "status": task.get("status", ""),
            "passed": task.get("passed", 0),
            "failed": task.get("failed", 0),
            "skipped": task.get("skipped", 0),
            "total_steps": task.get("total_steps") or len(steps),
            "duration_seconds": task.get("duration_seconds", 0),
            "error": err,
            "error_message": err,
            "created_at": _iso(task.get("created_at")),
            "finished_at": finished,
            # 与 web_test_records / 结果详情 API 对齐的字段
            "serial_number": serial_number,
            "board_sn": task.get("board_sn") or "",
            "device_sn": device_sn,
            "mac0": mac0,
            "mac1": mac1,
            "batch": batch,
            "test_code": test_code,
            "wo_no": wo_no,
            "station_no": station_no,
            "steps": steps,
            "fail_items": fail_items,
            # 旧导出字段保留，避免已有离线工具/脚本直接读 sn/mac 时中断
            "sn": sn,
            "sn1": sn1,
            "mac": mac0,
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
        root.mkdir(parents=True, exist_ok=True)
        _rotate_stale_csv(csv_path)
        new_file = not csv_path.exists()
        with open(csv_path, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(CSV_HEADER)
            w.writerow([
                record["test_id"], record["finished_at"], record["test_type"],
                record["product_model"], record["device_ip"],
                record["serial_number"], record["device_sn"],
                record["mac0"], record["mac1"], record["batch"],
                record["test_code"], record["wo_no"], record["station_no"],
                record["status"], record["passed"], record["failed"],
                record["skipped"], record["total_steps"],
                record["duration_seconds"],
            ])
        return str(path)
    except Exception as e:
        logger.warning(f"测试结果落盘失败（忽略）: {e}")
        return ""
