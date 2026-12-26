"""outbox 卡在 sending / dead 必须能由后台 flush 自动恢复。"""
import sqlite3
from datetime import datetime, timedelta

from backend.config import Config
from backend.services import idh_service


def _cfg():
    return {"enabled": True, "base_url": "http://idh.test",
            "timeout": 5, "wo_no": "WO1", "test_code": "AX4C35AZ"}


def _insert(tmp_path, mocker, *, test_id="t1", sn="SN1",
            status="pending", updated_at="", attempts=0):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    oid = idh_service._enqueue(
        test_id=test_id, sn=sn, passed=True,
        detail={"test_id": test_id}, wo_no="WO1", test_code="AX4C35AZ",
        test_type="interface")
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        con.execute(
            "UPDATE idh_outbox SET status=?, attempts=?, updated_at=? WHERE id=?",
            (status, attempts,
             updated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             oid))
        con.commit()
    finally:
        con.close()
    return oid


def _row(tmp_path, oid):
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        return con.execute(
            "SELECT status, attempts FROM idh_outbox WHERE id=?", (oid,)).fetchone()
    finally:
        con.close()


def test_stale_sending_recovered_by_background_flush(tmp_path, mocker):
    mocker.patch.object(idh_service, "_load", _cfg)
    mocker.patch.object(idh_service, "_flush_lock", idh_service.threading.Lock())
    mocker.patch.object(idh_service, "fill_results", return_value={"updated": 1})
    old = (datetime.now() - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
    oid = _insert(tmp_path, mocker, status="sending", updated_at=old)

    res = idh_service.flush_outbox(force=False)

    assert res["sent"] == 1
    assert _row(tmp_path, oid)[0] == "sent"


def test_fresh_sending_not_stolen(tmp_path, mocker):
    mocker.patch.object(idh_service, "_load", _cfg)
    mocker.patch.object(idh_service, "_flush_lock", idh_service.threading.Lock())
    fill = mocker.patch.object(idh_service, "fill_results")
    oid = _insert(tmp_path, mocker, status="sending")

    res = idh_service.flush_outbox(force=False)

    assert res["sent"] == 0
    assert _row(tmp_path, oid)[0] == "sending"
    fill.assert_not_called()


def test_dead_row_recovered_after_cooldown(tmp_path, mocker):
    mocker.patch.object(idh_service, "_load", _cfg)
    mocker.patch.object(idh_service, "_flush_lock", idh_service.threading.Lock())
    mocker.patch.object(idh_service, "fill_results", return_value={"updated": 1})
    old = (datetime.now() - timedelta(minutes=40)).strftime("%Y-%m-%d %H:%M:%S")
    oid = _insert(tmp_path, mocker, status="dead", attempts=10, updated_at=old)

    res = idh_service.flush_outbox(force=False)

    assert res["sent"] == 1
    status, attempts = _row(tmp_path, oid)
    assert status == "sent"
    assert attempts == 1


def test_dead_row_waiting_cooldown_not_retried(tmp_path, mocker):
    mocker.patch.object(idh_service, "_load", _cfg)
    mocker.patch.object(idh_service, "_flush_lock", idh_service.threading.Lock())
    fill = mocker.patch.object(idh_service, "fill_results")
    oid = _insert(tmp_path, mocker, status="dead", attempts=10)

    res = idh_service.flush_outbox(force=False)

    assert res["sent"] == 0
    assert _row(tmp_path, oid) == ("dead", 10)
    fill.assert_not_called()


def test_force_retry_replays_dead_immediately(tmp_path, mocker):
    mocker.patch.object(idh_service, "_load", _cfg)
    mocker.patch.object(idh_service, "_flush_lock", idh_service.threading.Lock())
    mocker.patch.object(idh_service, "fill_results", return_value={"updated": 1})
    oid = _insert(tmp_path, mocker, status="dead", attempts=10)

    res = idh_service.flush_outbox(force=True)

    assert res["sent"] == 1
    assert _row(tmp_path, oid)[0] == "sent"


def test_list_outbox_still_recovers_stale_sending(tmp_path, mocker):
    old = (datetime.now() - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
    oid = _insert(tmp_path, mocker, status="sending", updated_at=old)

    idh_service.list_outbox()

    assert _row(tmp_path, oid)[0] == "pending"
