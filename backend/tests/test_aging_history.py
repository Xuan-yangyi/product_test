"""老化历史：按产测码/工单/Device SN 查询、终端摘要、旧记录回填。"""
from datetime import datetime

import pytest
from sqlalchemy import text

from backend.config import Config
from backend.services.result_service import ResultService


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    return ResultService()


def _write_log(tmp_path, test_id):
    (tmp_path / f"aging_{test_id}.log").write_text(
        "Aging: 10s  Temp: 36.0°C\n"
        "AGING_PASS_TPU: run loops: 10\n"
        "AGING_PASS_VPU_DECODER: run loops: 10\n"
        "AGING_PASS_JPU: run loops: 10\n"
        "Aging: 30s  Temp: 38.0°C\n"
        "AGING_PASS_ALL\n"
        "END elapsed=60s\n",
        encoding="utf-8",
    )


def _task(test_id="t1", status="completed"):
    now = datetime.now()
    return {
        "test_id": test_id,
        "test_type": "se13_aging_test",
        "product_model": "SE13",
        "serial_number": "HQDZTE0BFABBE0000",
        "device_ip": "10.80.40.55",
        "cluster_id": "c1",
        "status": status,
        "created_at": now,
        "finished_at": now if status != "running" else None,
        "params": {
            "test_code": "AX4C35AZ",
            "wo_no": "HQSN20261225001-ZB",
            "device_sn": "HQDZTE0BFABBE0000",
            "aging_time": 60,
        },
    }


def test_completed_aging_fills_history_fields(svc, tmp_path):
    _write_log(tmp_path, "t1")
    assert svc.save_test_result(_task()) is True

    detail = svc.get_test_detail("t1")
    assert detail["test_code"] == "AX4C35AZ"
    assert detail["wo_no"] == "HQSN20261225001-ZB"
    assert detail["device_sn"] == "HQDZTE0BFABBE0000"
    assert detail["aging_time"] == 60
    assert detail["max_temp"] == 38.0
    assert detail["temp_samples"] == 2
    assert detail["module_summary"].get("TPU") == 1
    # 60s 只跑完 TPU/VPU_DECODER/JPU，缺 VPSS×2/CPU，不能再判 PASS
    assert detail["ai_level"] == "INCONCLUSIVE"


def test_query_by_test_code_and_device_sn(svc, tmp_path):
    _write_log(tmp_path, "t1")
    svc.save_test_result(_task("t1"))
    _write_log(tmp_path, "t2")
    task2 = _task("t2")
    task2["params"]["test_code"] = "OTHER123"
    task2["params"]["device_sn"] = "OTHER-SN"
    task2["serial_number"] = "OTHER-SN"
    svc.save_test_result(task2)

    res = svc.query_results({"test_type": "%aging%", "test_code": "AX4C35AZ"})
    assert res["total"] == 1
    assert res["items"][0]["test_id"] == "t1"

    res = svc.query_results({"test_type": "%aging%", "device_sn": "OTHER-SN"})
    assert res["total"] == 1
    assert res["items"][0]["test_id"] == "t2"

    res = svc.query_results({"test_type": "%aging%", "wo_no": "HQSN2026"})
    assert res["total"] == 2


def test_backfill_old_param_only_records(svc, tmp_path):
    task = _task("t1", status="running")
    assert svc.save_test_result(task) is True

    # 模拟旧记录：列被清空，信息只在 params 里
    session = svc._session_factory()
    try:
        session.execute(text(
            "UPDATE web_test_records SET test_code='', wo_no='', device_sn='' "
            "WHERE test_id='t1'"))
        session.commit()
    finally:
        session.close()

    dry = svc.backfill_aging_history(dry_run=True)
    assert dry["scanned"] == 1 and dry["updated"] == 1
    detail = svc.get_test_detail("t1")
    assert detail["test_code"] == ""  # dry-run 不写

    done = svc.backfill_aging_history(dry_run=False)
    assert done["updated"] == 1
    detail = svc.get_test_detail("t1")
    assert detail["test_code"] == "AX4C35AZ"
    assert detail["device_sn"] == "HQDZTE0BFABBE0000"
