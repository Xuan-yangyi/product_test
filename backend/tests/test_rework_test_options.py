"""返工单测试项口径：`test_items` 是可用目录，不是“全选”。

I-09 keep 首轮 stopped 根因：
- IDH 返工单只下发 `test_items`（完整目录，条目没有 enabled）；
- `_normalize_order_data` 优先用 `test_items` 调 `_canonical_test_options`，
  目录条目被默认成 True，等于全选；
- `create_batch` 又用平台选项覆盖工人勾选，任务于是跑全部 12 项。

修复口径：
- 显式 `test_options` > `test_items` 的 enabled/value > 生产单目录全量；
- 返工单目录没有 enabled 时视为“未选择”，不能默认全量；
- 返工单最终 test_options 为空时拒绝建任务，不静默跑全量。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.api import interface_loop_api as api
from backend.services import idh_service


@pytest.fixture()
def data_dir(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    yield tmp_path


def _catalog():
    return [
        {"id": "interface_test.chip_type_check", "code": "chip_type_check",
         "name": "芯片型号检查", "group": "interface_test"},
        {"id": "interface_test.ddr_size_check", "code": "ddr_size_check",
         "name": "DDR容量检查", "group": "interface_test"},
        {"id": "interface_test.audio_check", "code": "audio_check",
         "name": "音频检查", "group": "interface_test"},
    ]


def _rework_payload(**over):
    data = {
        "wo_no": "WO-RW", "test_code": "RW1", "order_type": "rework",
        "items": [{"device_sn": "DEV-1", "sn": "SN-1"}],
        "test_items": _catalog(),
    }
    data.update(over)
    return data


# ---------------------------------------------------------------- 归一化口径
def test_rework_catalog_is_not_all_selected(data_dir):
    out = idh_service._normalize_order_data(_rework_payload(), "RW1")
    assert out["test_options"] == {}


def test_rework_explicit_test_options_win_over_catalog(data_dir):
    out = idh_service._normalize_order_data(
        _rework_payload(test_options={"chip_type_check": True}), "RW1")
    assert out["test_options"] == {"chip_type_check": True}


def test_rework_items_with_enabled_are_selection(data_dir):
    items = [dict(_catalog()[0], enabled=True),
             dict(_catalog()[1], enabled=False)]
    out = idh_service._normalize_order_data(
        _rework_payload(test_items=items), "RW1")
    assert out["test_options"] == {"chip_type_check": True, "ddr_size_check": False}


def test_production_catalog_keeps_all_default(data_dir):
    out = idh_service._normalize_order_data(
        _rework_payload(order_type="production"), "P1")
    assert out["test_options"]["chip_type_check"] is True
    assert out["test_options"]["audio_check"] is True


# ---------------------------------------------------------------- 建任务口径
@pytest.fixture(autouse=True)
def _rework_on(monkeypatch):
    monkeypatch.setattr(api, "rework_enabled", lambda: True)


def _patch(monkeypatch, order):
    monkeypatch.setattr(api.station_config, "load", lambda: {"stations": [
        {"no": 1, "name": "工位1", "ip": "10.0.0.11", "enabled": True},
    ]})
    monkeypatch.setattr(api, "_forbidden_test_codes", lambda: set())
    monkeypatch.setattr(idh_service, "fetch_work_order", lambda wo, code: order)
    monkeypatch.setattr(idh_service, "get_batch_test_options", lambda wo: {})


def _order():
    return {
        "order_type": "rework", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "SN-1"}],
        "test_items": _catalog(), "test_options": {}, "oem_config": {},
    }


def test_create_batch_uses_operator_selection_when_platform_has_only_catalog(
        monkeypatch):
    _patch(monkeypatch, _order())
    res = api.create_batch(api.InterfaceLoopBatchReq(
        station_nos=[1], test_code="RW1", test_type="se13_interface_test",
        product_model="SE13", identity_policy="keep", flash_policy="no_flash",
        test_options={"chip_type_check": True}, dry_run=True))
    plan = res["data"]["items"][0]
    assert plan["test_options"] == {"chip_type_check": True}


def test_create_batch_rework_empty_options_rejected(monkeypatch):
    _patch(monkeypatch, _order())
    with pytest.raises(HTTPException) as exc:
        api.create_batch(api.InterfaceLoopBatchReq(
            station_nos=[1], test_code="RW1", test_type="se13_interface_test",
            product_model="SE13", identity_policy="keep",
            flash_policy="no_flash", dry_run=True))
    assert exc.value.status_code == 400
    assert "测试项" in str(exc.value.detail)
