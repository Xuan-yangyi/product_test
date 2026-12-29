"""接口循环烧录后回写 OEM 号池/绑定（资源模块显示 used / 使用时间 / 归属型号）。"""
from __future__ import annotations

import pytest


@pytest.fixture()
def oem(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    from backend.services.oem_service import get_oem_service
    svc = get_oem_service()
    svc.ensure_tables()
    return svc


def test_loop_marks_pool_used_and_binds_product(oem):
    oem.mark_used_from_loop(
        line="SE13", sn0="SN-1", sn1="DEV-1", mac0="", mac1="",
        product_fields={"product": "SE13", "product_type": "0x01"},
        device_ip="192.168.66.12", test_id="test-abc", batch="WO1")
    data = oem.list_pool("sn", line="SE13")
    item = next(i for i in data["items"] if i["sn1"] == "DEV-1")
    assert item["status"] == "used"
    assert item["used_at"]
    assert item["used_product"] == "SE13"


def test_binding_result_updated_by_test_id(oem):
    oem.mark_used_from_loop(
        line="SE13", sn0="SN-2", sn1="DEV-2",
        product_fields={"product": "SE13"}, test_id="test-xyz")
    assert oem.update_binding_result(test_id="test-xyz", result="pass") >= 1
    row = oem.list_bindings(q="DEV-2", line="SE13")["items"][0]
    assert row["result"] == "pass"


def test_sm13_marks_mac_pool_too(oem):
    oem.mark_used_from_loop(
        line="SM13", sn0="SN0", sn1="DEV3", mac0="E0A509030001",
        mac1="E0A509030002", product_fields={"product": "SM13"},
        test_id="t3")
    macs = oem.list_pool("mac", line="SM13")
    assert any(i["mac0"] == "E0A509030001" and i["status"] == "used"
               for i in macs["items"])


def test_repeat_mark_is_idempotent(oem):
    for _ in range(2):
        oem.mark_used_from_loop(line="SE13", sn0="SN-4", sn1="DEV-4",
                                product_fields={"product": "SE13"},
                                test_id="t4")
    data = oem.list_pool("sn", line="SE13")
    rows = [i for i in data["items"] if i["sn1"] == "DEV-4"]
    assert len(rows) == 1
    assert rows[0]["status"] == "used"
