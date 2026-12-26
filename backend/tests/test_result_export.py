"""结果落盘 JSON/CSV 字段名必须与结果详情 API/executor 一致。"""
import csv
import json
from datetime import datetime, timedelta

from backend.services import result_export


def _task(**kw):
    now = datetime(2026, 1, 2, 3, 4, 5)
    task = {
        "test_id": "t-export",
        "test_type": "se13_interface_test",
        "product_model": "SE13",
        "device_ip": "192.168.1.9",
        "status": "failed",
        "passed": 1,
        "failed": 1,
        "skipped": 2,
        "total_steps": 4,
        "duration_seconds": 12.5,
        "created_at": now,
        "finished_at": now + timedelta(seconds=12),
        "serial_number": "SN-TASK",
        "device_sn": "DEV-TASK",
        "board_sn": "BOARD-TASK",
        "test_code": "AX4C35AZ",
        "wo_no": "WO-1",
        "station_no": "1",
        "error": "芯片检查: 寄存器值不符",
        "steps": [
            {"step_index": 0, "step_name": "chip_check",
             "step_label": "芯片检查", "result": "fail",
             "duration_ms": 123, "message": "寄存器值不符"},
            {"step_index": 1, "step_name": "led_check",
             "step_label": "LED", "result": "pass",
             "duration_ms": 45, "message": ""},
        ],
    }
    task.update(kw)
    return task


def _patch(monkeypatch, tmp_path, bind=None):
    monkeypatch.setattr(result_export, "_binding_for_test",
                        lambda _tid: bind or {})
    monkeypatch.setattr(result_export.storage_service, "data_root",
                        lambda: tmp_path)


def test_export_steps_and_top_level_names(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {
        "sn0": "SN-BIND", "sn1": "DEV-BIND",
        "mac0": "E0A509030001", "mac1": "E0A509030002",
        "batch": "IDH-WO-1",
    })
    task = _task()
    path = result_export.save_test_result(task, {"results": task["steps"]})

    record = json.loads(open(path, encoding="utf-8").read())
    assert record["serial_number"] == "SN-TASK"
    assert record["sn"] == "SN-BIND"
    assert record["device_sn"] == "DEV-TASK"
    assert record["sn1"] == "DEV-BIND"
    assert record["mac0"] == "E0A509030001"
    assert record["mac1"] == "E0A509030002"
    assert record["batch"] == "IDH-WO-1"
    assert record["test_code"] == "AX4C35AZ"
    assert record["wo_no"] == "WO-1"
    assert record["station_no"] == "1"
    assert record["error"] == "芯片检查: 寄存器值不符"

    step = record["steps"][0]
    assert step["step_index"] == 0
    assert step["step_name"] == "chip_check"
    assert step["step_label"] == "芯片检查"
    assert step["duration_ms"] == 123
    assert "name" not in step and "duration" not in step

    with open(tmp_path / "test_results" / "index.csv",
              encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0] == result_export.CSV_HEADER
    assert "serial_number" in rows[0]
    assert "duration_seconds" in rows[0]
    assert rows[1][1] == record["finished_at"]
    assert rows[1][5] == "SN-TASK"


def test_export_falls_back_to_task_steps_and_normalizes(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    task = _task(steps=[{
        "name": "legacy_check", "label": "旧步骤",
        "result": "pass", "duration": 88, "message": "ok",
    }])

    path = result_export.save_test_result(task, None)

    record = json.loads(open(path, encoding="utf-8").read())
    assert record["steps"] == [{
        "step_index": None,
        "step_name": "legacy_check",
        "step_label": "旧步骤",
        "result": "pass",
        "duration_ms": 88,
        "message": "ok",
    }]


def test_export_reads_history_fields_from_params(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    task = _task(
        test_code="", wo_no="", station_no="", mac0="", mac1="",
        params={"test_code": "CODE-P", "wo_no": "WO-P", "station_no": "7",
                "mac0": "AABBCCDDEEFF", "mac1": "AABBCCDDEE01"},
    )

    path = result_export.save_test_result(task, {"results": task["steps"]})

    record = json.loads(open(path, encoding="utf-8").read())
    assert record["test_code"] == "CODE-P"
    assert record["wo_no"] == "WO-P"
    assert record["station_no"] == "7"
    assert record["mac0"] == "AABBCCDDEEFF"
    assert record["mac1"] == "AABBCCDDEE01"


def test_export_rotates_old_index_header(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    root = tmp_path / "test_results"
    root.mkdir()
    old = root / "index.csv"
    old.write_text("test_id,sn,mac\nold,SN0,MAC0\n", encoding="utf-8")

    result_export.save_test_result(_task(), {"results": _task()["steps"]})

    backups = list(root.glob("index_legacy_*.csv"))
    assert len(backups) == 1
    assert "old,SN0,MAC0" in backups[0].read_text(encoding="utf-8")
    with open(old, encoding="utf-8", newline="") as f:
        assert next(csv.reader(f)) == result_export.CSV_HEADER
