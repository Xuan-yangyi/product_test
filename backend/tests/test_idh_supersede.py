"""supersede_pending 必须按 kind/test_type/工单精准作废，不能按 SN 无差别清空。"""
import json
import sqlite3

from backend.config import Config
from backend.services import idh_service


def _enqueue(tmp_path, mocker, *, test_id, sn, test_type="interface",
             wo_no="WO1", test_code="AX4C35AZ", kind=None, status="pending"):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    detail = {"test_id": test_id}
    if kind:
        detail = {}
    oid = idh_service._enqueue(
        test_id=test_id, sn=sn, passed=False, detail=detail,
        wo_no=wo_no, test_code=test_code,
        test_type="" if kind else test_type,
        identity_items=([{"device_sn": sn}] if kind == "identity" else None),
    )
    if status != "pending":
        con = sqlite3.connect(str(tmp_path / "results.db"))
        try:
            con.execute("UPDATE idh_outbox SET status=? WHERE id=?", (status, oid))
            con.commit()
        finally:
            con.close()
    return oid


def _status(tmp_path, oid):
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        return con.execute(
            "SELECT status FROM idh_outbox WHERE id=?", (oid,)).fetchone()[0]
    finally:
        con.close()


def test_supersede_same_test_id(tmp_path, mocker):
    a = _enqueue(tmp_path, mocker, test_id="t1", sn="SN1")
    b = _enqueue(tmp_path, mocker, test_id="t2", sn="SN1",
                 wo_no="WO2", test_code="ZZZZ9999")

    n = idh_service.supersede_pending("SN1", test_id="t1",
                                      test_type="interface",
                                      wo_no="WO1", test_code="AX4C35AZ")

    assert n == 1
    assert _status(tmp_path, a) == "superseded"
    assert _status(tmp_path, b) == "pending"


def test_supersede_retest_same_work_order_supersedes_old_test_id(tmp_path, mocker):
    """同一工单同一 SN 复测：旧 test_id 待回传也必须作废，避免旧结果覆盖新结果。"""
    old = _enqueue(tmp_path, mocker, test_id="t-old", sn="SN1")
    new = _enqueue(tmp_path, mocker, test_id="t-new", sn="SN1")

    n = idh_service.supersede_pending("SN1", test_id="t-new",
                                      test_type="interface",
                                      wo_no="WO1", test_code="AX4C35AZ")

    assert n == 2
    assert _status(tmp_path, old) == "superseded"
    assert _status(tmp_path, new) == "superseded"


def test_supersede_unknown_work_order_only_same_test_id(tmp_path, mocker):
    mine = _enqueue(tmp_path, mocker, test_id="t1", sn="SN1",
                    wo_no="", test_code="")
    other = _enqueue(tmp_path, mocker, test_id="t2", sn="SN1",
                     wo_no="", test_code="")

    n = idh_service.supersede_pending("SN1", test_id="t1",
                                      test_type="interface",
                                      wo_no="", test_code="")

    assert n == 1
    assert _status(tmp_path, mine) == "superseded"
    assert _status(tmp_path, other) == "pending"


def test_supersede_does_not_kill_other_test_type(tmp_path, mocker):
    iface = _enqueue(tmp_path, mocker, test_id="t1", sn="SN1",
                     test_type="interface")
    aging = _enqueue(tmp_path, mocker, test_id="t2", sn="SN1",
                     test_type="aging")

    n = idh_service.supersede_pending("SN1", test_id="t1",
                                      test_type="interface",
                                      wo_no="WO1", test_code="AX4C35AZ")

    assert n == 1
    assert _status(tmp_path, iface) == "superseded"
    assert _status(tmp_path, aging) == "pending"


def test_supersede_skips_identity_and_non_pending(tmp_path, mocker):
    ident = _enqueue(tmp_path, mocker, test_id="identity:AX4C35AZ:SN1",
                     sn="SN1", kind="identity")
    sent = _enqueue(tmp_path, mocker, test_id="t-old", sn="SN1",
                    status="sent")
    mine = _enqueue(tmp_path, mocker, test_id="t1", sn="SN1")

    n = idh_service.supersede_pending("SN1", test_id="t1",
                                      test_type="interface",
                                      wo_no="WO1", test_code="AX4C35AZ")

    assert n == 1
    assert _status(tmp_path, mine) == "superseded"
    assert _status(tmp_path, ident) == "pending"
    assert _status(tmp_path, sent) == "sent"


def test_supersede_does_not_kill_other_work_order(tmp_path, mocker):
    mine = _enqueue(tmp_path, mocker, test_id="t1", sn="SN1",
                    test_type="interface", wo_no="WO1",
                    test_code="AX4C35AZ")
    other_wo = _enqueue(tmp_path, mocker, test_id="t2", sn="SN1",
                        test_type="interface", wo_no="WO2",
                        test_code="ZZZZ9999")

    n = idh_service.supersede_pending("SN1", test_id="t1",
                                      test_type="interface",
                                      wo_no="WO1", test_code="AX4C35AZ")

    assert n == 1
    assert _status(tmp_path, mine) == "superseded"
    assert _status(tmp_path, other_wo) == "pending"


def test_supersede_keeps_payload_intact(tmp_path, mocker):
    oid = _enqueue(tmp_path, mocker, test_id="t1", sn="SN1")
    idh_service.supersede_pending("SN1", test_id="t1",
                                  test_type="interface",
                                  wo_no="WO1", test_code="AX4C35AZ")
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        payload = con.execute(
            "SELECT payload_json FROM idh_outbox WHERE id=?", (oid,)).fetchone()[0]
    finally:
        con.close()
    assert json.loads(payload)["sn"] == "SN1"
