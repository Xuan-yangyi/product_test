"""平台侧 SN 池接线：领号走 IDH reserve、耗尽即停、token 续租与释放。"""
from __future__ import annotations

import pytest

from backend.services import idh_service
from backend.services.interface_loop import InterfaceLoopTask


def _task(**over):
    cfg = {"id": "t-sn", "test_code": "VTEST", "wo_no": "WO1", "line": "SE13",
           "station_no": "2", "station_ip": "192.168.66.12",
           "status": "running", "current_device_sn": "DEV-A"}
    cfg.update(over)
    task = InterfaceLoopTask(None, cfg)
    task._update = lambda **kw: task.cfg.update(kw)
    task._log = lambda msg: None
    task._start_sn_heartbeat = lambda: None
    return task


def test_claim_uses_idh_reserve(mocker):
    mocker.patch.object(idh_service, "sn_pool_claim",
                        return_value={"device_sn": "DEV-A", "sn": "SN-A",
                                      "reserve_token": "tok-1", "attempt_count": 1})
    task = _task()
    item = task._claim_item()
    assert item["device_sn"] == "DEV-A"
    assert item["reserve_token"] == "tok-1"
    assert task._reserve_token == "tok-1"
    assert task.cfg["reserve_token"] == "tok-1"


def test_claim_exhausted_raises(mocker):
    mocker.patch.object(
        idh_service, "sn_pool_claim",
        side_effect=idh_service.SnPoolExhausted({"total": 100, "used": 100}))
    task = _task()
    with pytest.raises(idh_service.SnPoolExhausted):
        task._claim_item()


def test_release_calls_idh_and_clears_token(mocker):
    release = mocker.patch.object(idh_service, "sn_pool_release", return_value={})
    task = _task(reserve_token="tok-1")
    task._reserve_token = "tok-1"
    task._release_sn_token("cancel")
    release.assert_called_once()
    assert task._reserve_token == ""
    assert task.cfg["reserve_token"] == ""


def test_sn_pool_claim_maps_exhausted(mocker):
    mocker.patch.object(idh_service, "_request", return_value={
        "code": 0, "data": {"status": "exhausted",
                            "pool": {"total": 3, "used": 3, "pending": 0}}})
    with pytest.raises(idh_service.SnPoolExhausted) as exc:
        idh_service.sn_pool_claim("VTEST", "2", "t1")
    assert exc.value.pool["total"] == 3
