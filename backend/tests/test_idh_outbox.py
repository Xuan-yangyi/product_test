"""IDH retries with an actual temporary SQLite database and no remote service."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import Mock

import pytest

from backend.services import idh_service as idh, oem_service


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(idh.Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(idh, "_load", lambda: {
        "enabled": True, "base_url": "offline", "auto_fill": True,
        "test_code": "ABCD1234", "wo_no": "A", "partition": {}})
    monkeypatch.setattr(idh, "_request", Mock(return_value={"code": 0}))
    monkeypatch.setattr(idh, "_sn_in_work_order", lambda *args: True)
    device = Mock()
    monkeypatch.setattr(oem_service, "get_oem_service", lambda: device)
    return device


def enqueue(tid="T1", wo="A", code="ABCD1234", kind="interface"):
    return idh._enqueue(tid, "D1", True, {"test_id": tid}, wo, code, test_type=kind)


def rows():
    with closing(sqlite3.connect(idh._outbox_db())) as con:
        con.row_factory = sqlite3.Row
        return con.execute("SELECT * FROM idh_outbox ORDER BY id").fetchall()


def update_all(query):
    with closing(sqlite3.connect(idh._outbox_db())) as con, con:
        con.execute("UPDATE idh_outbox SET " + query)


def test_retry_preserves_first_identity_even_after_board_change(offline, monkeypatch):
    offline.read_device_oem.side_effect = [{"sn1": "D1", "sn0": "S1"}, {"sn1": "D2"}]
    monkeypatch.setattr(idh, "upload_identity", Mock(side_effect=TimeoutError()))
    assert idh.sync_device_identity("board", line="SE13") is None
    offline.read_device_oem.assert_called_once_with("board")
    assert json.loads(rows()[0]["payload_json"])["items"] == [{"device_sn": "D1", "sn": "S1"}]


def test_result_does_not_cancel_identity_or_unrelated_retries(offline, monkeypatch):
    enqueue("old", code="abcd-1234")
    enqueue("aging", kind="aging")
    enqueue("other-wo", wo="B")
    enqueue("other-code", code="ABCD1235")
    offline.read_device_oem.return_value = {"sn1": "D1"}
    monkeypatch.setattr(idh, "upload_identity", Mock(side_effect=TimeoutError()))
    assert idh.auto_fill_on_complete({"test_id": "new", "status": "completed",
                                      "product_model": "SE13", "device_ip": "board",
                                      "serial_number": "D1"})
    assert [r["status"] for r in rows()] == ["superseded"] + ["pending"] * 4


def test_recovery_does_not_require_opening_outbox_page():
    enqueue()
    update_all("status='sending', updated_at='2000-01-01 00:00:00'")
    assert idh.flush_outbox()["sent"] == 1
    assert rows()[0]["status"] == "sent"
    assert idh.flush_outbox(force=True)["sent"] == 0


def test_recent_claim_is_not_stolen():
    enqueue()
    update_all("status='sending'")
    assert idh.flush_outbox(force=True)["sent"] == 0
    assert rows()[0]["status"] == "sending"


def test_code_only_retry_does_not_borrow_current_work_order():
    enqueue(wo="")
    idh._enqueue_identity([{"device_sn": "D1"}], "", "ABCD1234")
    assert idh.flush_outbox()["sent"] == 2
    assert [call.args[2] for call in idh._request.call_args_list] == [
        "/public/test/ABCD1234/sn", "/public/test/ABCD1234/identity"]


def test_same_identity_from_two_orders_is_not_overwritten(offline):
    for wo in ("A", "B"):
        idh._enqueue_identity([{"device_sn": "D1"}], wo, "ABCD1234")
    offline.read_device_oem.return_value = {"sn1": "D1"}
    assert idh.sync_device_identity("board", line="SE13")
    assert [row["status"] for row in rows()] == ["superseded", "pending"]


@pytest.mark.parametrize("payload", ["null", "[]", "{}", "not-json"])
def test_invalid_payload_never_marked_sent(payload):
    enqueue()
    update_all(f"payload_json='{payload}'")
    assert idh.flush_outbox()["failed"] == 1
    assert rows()[0]["status"] == "pending"
    idh._request.assert_not_called()


def test_timeout_with_empty_message_is_a_failure():
    enqueue()
    idh._request.side_effect = TimeoutError()
    assert idh.flush_outbox()["failed"] == 1
    assert "TimeoutError" in rows()[0]["last_error"]
    idh._request.side_effect = None
    assert idh.flush_outbox(force=True)["sent"] == 1
    assert rows()[0]["attempts"] == 2


def test_failed_old_retry_cannot_overwrite_later_success():
    enqueue("old")
    enqueue("new")
    idh._request.side_effect = [RuntimeError("busy"), {"code": 0}]
    assert idh.flush_outbox()["sent"] == 1
    assert [r["status"] for r in rows()] == ["superseded", "sent"]


def test_parallel_enqueue_deduplicates():
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(enqueue, ["T1"] * 12))
    assert len(set(ids)) == len(rows()) == 1


def test_payload_updated_while_waiting_is_not_lost():
    enqueue("first")
    enqueue("second")

    def request(cfg, method, path, body):
        if idh._request.call_count == 1:
            idh._enqueue("second", "D1", False, {}, "A", "ABCD1234", test_type="interface")
        return {"code": 0}

    idh._request.side_effect = request
    assert idh.flush_outbox()["sent"] == 2
    assert idh._request.call_args.args[3]["results"][0]["passed"] is False
