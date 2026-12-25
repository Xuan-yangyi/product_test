"""按设备实际 DEVICE_SN 认领工单的 claim 语义。"""
import sqlite3

from backend.config import Config
from backend.services import idh_service


def _setup(tmp_path, mocker, items=None):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(
        idh_service, "_work_order_claim_items",
        return_value=items or [{"device_sn": "DEV1", "sn": "SN1",
                                "mac0": "", "mac1": ""}])
    con = sqlite3.connect(str(tmp_path / "results.db"))
    con.row_factory = sqlite3.Row
    con.execute("""
        CREATE TABLE IF NOT EXISTS interface_loop_sn_claims(
            test_code TEXT NOT NULL, device_sn TEXT NOT NULL, task_id TEXT,
            status TEXT, seq INTEGER DEFAULT 0, updated_at TEXT,
            PRIMARY KEY(test_code, device_sn))
        """)
    con.commit()
    con.close()


def _claim_row(tmp_path):
    con = sqlite3.connect(str(tmp_path / "results.db"))
    con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT task_id,status FROM interface_loop_sn_claims "
        "WHERE test_code='ABCD1234' AND device_sn='DEV1'").fetchone()
    con.close()
    return dict(row) if row else None


def test_claim_value_claims_and_reuses_own(tmp_path, mocker):
    _setup(tmp_path, mocker)
    assert idh_service.claim_work_order_sn_value(
        "ABCD1234", "WO1", "DEV1", "t1") == (True, "claimed")
    assert _claim_row(tmp_path) == {"task_id": "t1", "status": "in_progress"}
    assert idh_service.claim_work_order_sn_value(
        "ABCD1234", "WO1", "DEV1", "t1") == (True, "reused")


def test_claim_value_rejects_passed_and_in_use(tmp_path, mocker):
    _setup(tmp_path, mocker)
    idh_service.claim_work_order_sn_value("ABCD1234", "WO1", "DEV1", "t1")
    idh_service.set_work_order_sn_claim("ABCD1234", "DEV1", "t1", "passed")
    assert idh_service.claim_work_order_sn_value(
        "ABCD1234", "WO1", "DEV1", "t2") == (False, "already_passed")
    idh_service.set_work_order_sn_claim("ABCD1234", "DEV1", "t1", "in_progress")
    assert idh_service.claim_work_order_sn_value(
        "ABCD1234", "WO1", "DEV1", "t2") == (False, "in_use")


def test_claim_value_allows_failed_retry(tmp_path, mocker):
    _setup(tmp_path, mocker)
    idh_service.claim_work_order_sn_value("ABCD1234", "WO1", "DEV1", "t1")
    idh_service.set_work_order_sn_claim("ABCD1234", "DEV1", "t1", "failed")
    assert idh_service.claim_work_order_sn_value(
        "ABCD1234", "WO1", "DEV1", "t2") == (True, "retry")
    assert _claim_row(tmp_path) == {"task_id": "t2", "status": "in_progress"}


def test_claim_value_rejects_sn_not_in_work_order(tmp_path, mocker):
    _setup(tmp_path, mocker, items=[{"device_sn": "OTHER"}])
    assert idh_service.claim_work_order_sn_value(
        "ABCD1234", "WO1", "DEV1", "t1") == (False, "not_in_work_order")
