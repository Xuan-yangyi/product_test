"""离线结果 JSON 也要带 fail_items，便于售后/IDH 直接读失败项。"""
import json
from datetime import datetime

from backend.services import result_export


def test_export_includes_fail_items(monkeypatch, tmp_path):
    monkeypatch.setattr(result_export, "_binding_for_test", lambda _tid: {})
    monkeypatch.setattr(result_export.storage_service, "data_root",
                        lambda: tmp_path)
    now = datetime(2026, 1, 2, 3, 4, 5)
    task = {
        "test_id": "t-fi",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "status": "failed",
        "created_at": now,
        "finished_at": now,
        "steps": [
            {"step_index": 0, "step_name": "chip_check",
             "step_label": "芯片检查", "result": "fail",
             "duration_ms": 10, "message": "寄存器值不符"},
            {"step_index": 1, "step_name": "usb_check",
             "step_label": "USB检测", "result": "pass",
             "duration_ms": 10, "message": ""},
        ],
    }

    path = result_export.save_test_result(task, {"results": task["steps"]})
    record = json.loads(open(path, encoding="utf-8").read())

    assert record["fail_items"] == ["芯片检查: 寄存器值不符"]
