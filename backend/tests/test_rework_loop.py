"""返工单 P1 第 2 批：接口循环返工分支单测。

覆盖：
- flash_policy=no_flash 时 _auto_flash 为 False（SM13 也不刷）；
- 返工认领走 claim_rework_item（SE13 传 DEVICE_SN + SN0）；
- 任务创建 dry_run 透传 order_type/identity_policy/flash_policy；
- reburn 缺 new_device_sn 拒绝建任务。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.api import interface_loop_api as api
from backend.services import idh_service
from backend.services.interface_loop import InterfaceLoopTask


def _task(**cfg) -> InterfaceLoopTask:
    t = InterfaceLoopTask.__new__(InterfaceLoopTask)
    t.cfg = dict(cfg)
    t.task_id = "t-rework"
    t._log = lambda *a, **k: None
    return t


# ---------------------------------------------------------------- 固件策略
def test_auto_flash_false_when_no_flash():
    t = _task(flash_policy="no_flash",
              test_type="sm13_interface_test", product_model="SM13")
    assert t._auto_flash() is False


def test_auto_flash_true_for_sm13_flash(monkeypatch):
    from backend.services.production import flow_manager
    monkeypatch.setattr(flow_manager, "load_config",
                        lambda: {"uboot": {"sm13_auto_flash": True}})
    t = _task(flash_policy="flash",
              test_type="sm13_interface_test", product_model="SM13")
    assert t._auto_flash() is True


# ---------------------------------------------------------------- 认领
def test_claim_item_rework_claims_by_board_device_sn(monkeypatch):
    calls = {}

    class FakeOem:
        def read_device_oem(self, ip, timeout=5, require_fields=False):
            return {"sn0": "SN0-X", "sn1": "DEV-X"}

    monkeypatch.setattr("backend.services.oem_service.get_oem_service",
                        lambda: FakeOem())

    def fake_claim(code, wo, line, ds, sn0="", task_id="", allow_retest=True):
        calls.update(code=code, wo=wo, line=line, ds=ds, sn0=sn0,
                     task_id=task_id, allow_retest=allow_retest)
        return True, "claimed"

    monkeypatch.setattr(idh_service, "claim_rework_item", fake_claim)
    monkeypatch.setattr(idh_service, "_work_order_claim_items",
                        lambda code, wo: [{"device_sn": "DEV-X", "sn": "SN0-X"}])

    t = _task(order_type="rework", test_code="AATEKHP8RW1", wo_no="WO-RW",
              station_ip="10.0.0.9", test_type="se13_interface_test",
              product_model="SE13", allow_retest=True)
    item = t._claim_item()

    assert item["device_sn"] == "DEV-X"
    assert calls["ds"] == "DEV-X"
    assert calls["sn0"] == "SN0-X"
    assert calls["line"] == "SE13"
    assert calls["task_id"] == "t-rework"
    assert calls["allow_retest"] is True


# ---------------------------------------------------------------- 创建任务
def _patch_api(monkeypatch, order):
    monkeypatch.setattr(api.station_config, "load", lambda: {"stations": [
        {"no": 1, "name": "工位1", "ip": "10.0.0.11", "enabled": True},
    ]})
    monkeypatch.setattr(api, "_forbidden_test_codes", lambda: set())
    monkeypatch.setattr(idh_service, "fetch_work_order",
                        lambda wo, code: order)


def test_create_batch_dry_run_carries_rework_policies(monkeypatch):
    _patch_api(monkeypatch, {
        "order_type": "rework", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "SN0-1",
                   "new_device_sn": "NEW-1"}],
        "test_options": {}, "oem_config": {},
    })
    res = api.create_batch(api.InterfaceLoopBatchReq(
        station_nos=[1], test_code="AATEKHP8RW1",
        test_type="se13_interface_test", product_model="SE13",
        identity_policy="keep", flash_policy="no_flash", dry_run=True))
    plan = res["data"]["items"][0]
    assert plan["order_type"] == "rework"
    assert plan["identity_policy"] == "keep"
    assert plan["flash_policy"] == "no_flash"


def test_create_batch_reburn_missing_new_device_sn_rejected(monkeypatch):
    _patch_api(monkeypatch, {
        "order_type": "rework", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "SN0-1"}],
        "test_options": {}, "oem_config": {},
    })
    with pytest.raises(HTTPException) as exc:
        api.create_batch(api.InterfaceLoopBatchReq(
            station_nos=[1], test_code="AATEKHP8RW1",
            test_type="se13_interface_test", product_model="SE13",
            identity_policy="reburn", flash_policy="no_flash", dry_run=True))
    assert exc.value.status_code == 400
    assert "new_device_sn" in str(exc.value.detail)


# ---------------------------------------------------------------- 生产循环 guard
def test_production_batch_rejects_rework_order(monkeypatch):
    from backend.api import production_api
    # 返工单走生产循环：开头就 400，不落任务、不查工位
    called = {"stations": 0}
    monkeypatch.setattr(
        production_api.station_config, "get_station",
        lambda no: called.__setitem__("stations", called["stations"] + 1) or None)
    with pytest.raises(HTTPException) as exc:
        production_api.create_loop_tasks_batch(
            production_api.BatchTasksRequest(
                station_nos=[1], order_type="rework",
                identity_policy="keep", flash_policy="no_flash",
                test_code="AATEKHP8RW1"))
    assert exc.value.status_code == 400
    assert "返工单请使用接口循环" in str(exc.value.detail)
    assert called["stations"] == 0


def test_production_batch_request_keeps_policy_fields():
    from backend.api import production_api
    req = production_api.BatchTasksRequest(
        station_nos=[1], order_type="rework",
        identity_policy="reburn", flash_policy="no_flash")
    # Pydantic 不能静默丢弃：字段必须接住，guard 才能生效
    assert req.order_type == "rework"
    assert req.identity_policy == "reburn"
    assert req.flash_policy == "no_flash"
    plain = production_api.BatchTasksRequest(station_nos=[1])
    assert plain.order_type == "" and plain.identity_policy == ""
    assert plain.flash_policy == ""
