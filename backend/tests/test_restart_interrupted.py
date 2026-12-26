"""P1-10：运行中测试落库 + 服务重启标 interrupted。"""
from unittest.mock import MagicMock

import pytest

from backend.config import Config
from backend.models.db_models import TestRecord, create_session_factory
from backend.services.result_service import ResultService
from backend.services.test_manager import TestManager


def _rs(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    rs = ResultService.__new__(ResultService)
    rs._session_factory = create_session_factory()
    return rs


def _insert(rs, test_id, status):
    s = rs._session_factory()
    try:
        s.add(TestRecord(test_id=test_id, test_type="se13_interface_test",
                         product_model="SE13", status=status))
        s.commit()
    finally:
        s.close()


def _status(rs, test_id):
    s = rs._session_factory()
    try:
        return s.query(TestRecord).filter_by(test_id=test_id).first().status
    finally:
        s.close()


def test_restart_marks_active_statuses_interrupted(tmp_path, mocker):
    rs = _rs(tmp_path, mocker)
    for tid, st in (("r1", "running"), ("p1", "pending"),
                    ("p2", "paused"), ("c1", "completed")):
        _insert(rs, tid, st)

    n = rs.clean_stale_running_records(set())

    assert n == 3
    assert _status(rs, "r1") == "interrupted"
    assert _status(rs, "p1") == "interrupted"
    assert _status(rs, "p2") == "interrupted"
    assert _status(rs, "c1") == "completed"


def test_restart_keeps_active_ids(tmp_path, mocker):
    rs = _rs(tmp_path, mocker)
    _insert(rs, "live", "running")
    assert rs.clean_stale_running_records({"live"}) == 0
    assert _status(rs, "live") == "running"


def test_manager_init_cleans_stale(tmp_path, mocker):
    rs = _rs(tmp_path, mocker)
    _insert(rs, "old", "running")
    TestManager(MagicMock(), MagicMock(), rs)
    assert _status(rs, "old") == "interrupted"


@pytest.mark.asyncio
async def test_create_persists_pending(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    rs = MagicMock()
    tm = TestManager(MagicMock(), MagicMock(), rs)
    task = await tm.create_test("se13_interface_test", "SE13",
                                device_ip="192.168.1.9", params={})
    rs.save_test_result.assert_any_call(task)
    assert task["status"] == "pending"
