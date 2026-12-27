"""返工单 P1 契约测试：IDH 公有接口响应 fixture + 平台归一化/认领/回填。

依据 docs/rework-order-development-20261227.md 第 5 节（v1.0 + PM 13:5x 裁决）：
- 一码一单，返回体 `order_type` 区分 production / rework；
- SE13 返工为 device-only（items 只有 device_sn，sn_required=false）；
- SM13 返工清单给 SN0（items[].sn），device_sn 从板端读；
- reburn 条目带 `new_device_sn`。

本文件先落 4 组纯数据常量 fixture（不依赖后端实现），后续用例通过
monkeypatch `idh_service._request` 注入这些响应做契约断言。
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# 产测码：生产 8 位；返工码无连字符 `<原码>RW<n>`，9-16 位
# ---------------------------------------------------------------------------
PROD_CODE = "AATEKHP8"
RW_CODE = "AATEKHP8RW1"
RW_CODE_16 = "AATEKHP8RW123456"
TEST_CODE_RE = re.compile(r"^[0-9A-Z]{4,32}$")

# 测试号段
DEV_A = "HQDZTE0BFABBF0181"
DEV_B = "HQDZTE0BFABBF0182"
NEW_DEV_A = "HQDZTE0BFABBF0281"
NEW_DEV_B = "HQDZTE0BFABBF0282"
SN0_A = "HQDZTM0BFABBB0181"
SN0_B = "HQDZTM0BFABBB0182"
NEW_DEV_SM_A = "HQDZTM0BFABBB0281"
NEW_DEV_SM_B = "HQDZTM0BFABBB0282"


# ---------------------------------------------------------------------------
# Fixture 1：production 响应（旧单，无新字段：无 order_type / allow_retest /
# origin_wo_nos / new_device_sn）
# ---------------------------------------------------------------------------
PRODUCTION_RESPONSE = {
    "wo_no": "HQSN20261226001-ZB",
    "wo_id": "wo-prod-1",
    "test_code": PROD_CODE,
    "product_model": "SE13",
    "sn_required": False,
    "mac_required": False,
    "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
    "items": [
        {
            "sn": "",
            "device_sn": DEV_A,
            "mac0": "e0a509031214",
            "mac1": "e0a509031314",
        }
    ],
}

# ---------------------------------------------------------------------------
# Fixture 2：rework / SE13 device-only
#   - 清单只有 DEVICE_SN，sn_required=false；
#   - items[].sn 为空，new_device_sn 为空（keep）。
# ---------------------------------------------------------------------------
REWORK_SE13_DEVICE_ONLY = {
    "order_type": "rework",
    "wo_no": "HQSN20261227001-RW",
    "wo_id": "wo-rw-se13-1",
    "test_code": RW_CODE,
    "rework_of_test_code": PROD_CODE,
    "product_model": "SE13",
    "allow_retest": True,
    "origin_wo_nos": ["HQSN20261226001-ZB", "HQSN20261226002-ZB"],
    "inherited_from_wo_no": "HQSN20261226001-ZB",
    "sn_required": False,
    "mac_required": False,
    "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
    "items": [
        {
            "sn": "",
            "device_sn": DEV_A,
            "mac0": "e0a509031214",
            "mac1": "e0a509031314",
            "source_wo_no": "HQSN20261226001-ZB",
            "source_wo_id": "wo-prod-1",
            "source_status": "passed",
            "new_device_sn": "",
        },
        {
            "sn": "",
            "device_sn": DEV_B,
            "mac0": "e0a509031215",
            "mac1": "e0a509031315",
            "source_wo_no": "HQSN20261226002-ZB",
            "source_wo_id": "wo-prod-2",
            "source_status": "failed",
            "new_device_sn": "",
        },
    ],
}

# ---------------------------------------------------------------------------
# Fixture 3：rework / SM13（items 给 SN0，device_sn 为空，等板端回读）
# ---------------------------------------------------------------------------
REWORK_SM13_SN0 = {
    "order_type": "rework",
    "wo_no": "HQSN20261227002-RW",
    "wo_id": "wo-rw-sm13-1",
    "test_code": RW_CODE,
    "rework_of_test_code": PROD_CODE,
    "product_model": "SM13",
    "allow_retest": True,
    "origin_wo_nos": ["HQSN20261226001-ZB", "HQSN20261226002-ZB"],
    "inherited_from_wo_no": "HQSN20261226001-ZB",
    "sn_required": True,
    "mac_required": False,
    "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
    "items": [
        {
            "sn": SN0_A,
            "device_sn": "",
            "mac0": "",
            "mac1": "",
            "source_wo_no": "HQSN20261226001-ZB",
            "source_wo_id": "wo-prod-1",
            "source_status": "passed",
            "new_device_sn": "",
        },
        {
            "sn": SN0_B,
            "device_sn": "",
            "mac0": "",
            "mac1": "",
            "source_wo_no": "HQSN20261226002-ZB",
            "source_wo_id": "wo-prod-2",
            "source_status": "failed",
            "new_device_sn": "",
        },
    ],
}

# ---------------------------------------------------------------------------
# Fixture 4：rework / reburn（items 带 new_device_sn，每行必有新号）
#   以 SE13 device-only 为基准；SM13 reburn 同理把 new_device_sn 填成
#   NEW_DEV_SM_A/NEW_DEV_SM_B。
# ---------------------------------------------------------------------------
REWORK_REBURN = {
    "order_type": "rework",
    "wo_no": "HQSN20261227003-RW",
    "wo_id": "wo-rw-reburn-1",
    "test_code": RW_CODE,
    "rework_of_test_code": PROD_CODE,
    "product_model": "SE13",
    "allow_retest": True,
    "origin_wo_nos": ["HQSN20261226001-ZB", "HQSN20261226002-ZB"],
    "inherited_from_wo_no": "HQSN20261226001-ZB",
    "sn_required": False,
    "mac_required": False,
    "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
    "items": [
        {
            "sn": "",
            "device_sn": DEV_A,
            "mac0": "e0a509031214",
            "mac1": "e0a509031314",
            "source_wo_no": "HQSN20261226001-ZB",
            "source_wo_id": "wo-prod-1",
            "source_status": "passed",
            "new_device_sn": NEW_DEV_A,
        },
        {
            "sn": "",
            "device_sn": DEV_B,
            "mac0": "e0a509031215",
            "mac1": "e0a509031315",
            "source_wo_no": "HQSN20261226002-ZB",
            "source_wo_id": "wo-prod-2",
            "source_status": "failed",
            "new_device_sn": NEW_DEV_B,
        },
    ],
}

# 4 组 fixture 汇总，便于参数化与矩阵文档引用
ALL_FIXTURES = {
    "production": PRODUCTION_RESPONSE,
    "rework_se13_device_only": REWORK_SE13_DEVICE_ONLY,
    "rework_sm13_sn0": REWORK_SM13_SN0,
    "rework_reburn": REWORK_REBURN,
}


# ---------------------------------------------------------------------------
# 读取/断言用例（纯数据，不依赖后端实现）
# ---------------------------------------------------------------------------
def test_fixture_production_is_legacy_order_without_rework_fields():
    data = PRODUCTION_RESPONSE
    assert data["test_code"] == PROD_CODE
    assert len(data["test_code"]) == 8
    assert TEST_CODE_RE.fullmatch(data["test_code"])
    # 旧单不带返工字段：缺失时平台必须按生产单兼容
    for key in ("order_type", "allow_retest", "origin_wo_nos", "new_device_sn"):
        assert key not in data
    assert all("new_device_sn" not in item for item in data["items"])
    # SE13 生产单同样可以是 device-only
    assert data["sn_required"] is False
    assert all(item["device_sn"] for item in data["items"])


def test_fixture_rework_se13_is_device_only_sn0_absent():
    data = REWORK_SE13_DEVICE_ONLY
    assert data["order_type"] == "rework"
    assert data["allow_retest"] is True
    assert data["sn_required"] is False
    assert data["mac_required"] is False
    assert data["origin_wo_nos"] and len(data["origin_wo_nos"]) == 2
    assert data["inherited_from_wo_no"] in data["origin_wo_nos"]
    # 返工码 9-16 位，无连字符
    assert len(data["test_code"]) == 11
    assert "-" not in data["test_code"]
    assert re.fullmatch(r"[0-9A-Z]{8,16}", data["test_code"])
    # 清单只有 DEVICE_SN：sn 为空、device_sn 必填、keep 时 new_device_sn 为空
    for item in data["items"]:
        assert item["sn"] == ""
        assert item["device_sn"]
        assert item["new_device_sn"] == ""
        assert item["source_wo_no"]
        assert item["source_status"] in ("passed", "failed", "stopped", "unknown")


def test_fixture_rework_sm13_uses_sn0_and_device_sn_empty():
    data = REWORK_SM13_SN0
    assert data["order_type"] == "rework"
    assert data["allow_retest"] is True
    assert data["product_model"] == "SM13"
    assert data["sn_required"] is True
    for item in data["items"]:
        assert item["sn"]  # SM13 清单号是 SN0（模组标签）
        assert item["device_sn"] == ""  # DEVICE_SN 从板端读
        assert item["new_device_sn"] == ""


def test_fixture_rework_reburn_carries_new_device_sn():
    data = REWORK_REBURN
    assert data["order_type"] == "rework"
    assert data["allow_retest"] is True
    assert len(data["items"]) >= 1
    for item in data["items"]:
        assert item["new_device_sn"]
        assert item["new_device_sn"] != item["device_sn"]
        assert item["device_sn"]  # 旧 DEVICE_SN 保留用于追溯
        assert item["source_wo_no"]


def test_test_code_lengths_and_format():
    """产测码 8/11/16 位：生产 8 位、返工 9-16 位均合法，带连字符/小写待归一化。"""
    for code in (PROD_CODE, RW_CODE, RW_CODE_16):
        assert TEST_CODE_RE.fullmatch(code)
    assert len(PROD_CODE) == 8
    assert len(RW_CODE) == 11
    assert len(RW_CODE_16) == 16
    # 下划线/短横线不是合法产测码字符（平台 normalize 会去掉空白/连字符后校验）
    assert not TEST_CODE_RE.fullmatch("AATEKHP8-RW1")


def test_all_fixtures_share_consistent_shapes():
    """4 组 fixture 必备字段齐全，便于后续 monkeypatch 统一注入。"""
    for name, data in ALL_FIXTURES.items():
        assert data["test_code"], name
        assert data["product_model"] in ("SE13", "SM13"), name
        assert isinstance(data["items"], list) and data["items"], name
        assert isinstance(data["test_items"], list), name
        for item in data["items"]:
            for key in ("sn", "device_sn", "mac0", "mac1"):
                assert key in item, f"{name}: item 缺少 {key}"
            assert item["sn"] or item["device_sn"], f"{name}: 行没有身份键"
