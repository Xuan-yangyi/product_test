"""返工单 P1 契约测试：IDH 公有接口响应 fixture + 平台归一化/认领/回填。

依据 docs/rework-order-development-20261227.md 第 5 节（v1.0 + PM 13:55 四项裁决
+ PM 14:16 产测码口径 `^[0-9A-Z]{4,32}$`）：
- 一码一单，返回体 `order_type` 区分 production / rework；
- SE13 返工为 device-only（items 只有 device_sn，sn_required=false）；
- SM13 返工清单给 SN0（items[].sn），device_sn 从板端读；
- reburn 条目带 `new_device_sn`；
- fill_results：SE13 省略 sn 键，只带 device_sn/ref_sn；HTTP 409 视为幂等成功。

共享 fixture 统一在 backend/tests/rework_fixtures.py（常量 + FakeIdh），
本文件只做 4 组 fixture 视图与契约断言，不重复定义常量。
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.config import Config
from backend.services import idh_service
from backend.tests import rework_fixtures as fx

# 文档 5.1 的订单号（与 rework_fixtures 默认值一致，供模拟请求对齐）
WO_PROD = fx.production_payload()["wo_no"]
WO_SE13 = fx.rework_se13_payload()["wo_no"]
WO_SM13 = fx.rework_sm13_payload()["wo_no"]

TEST_CODE_RE = re.compile(r"^[0-9A-Z]{4,32}$")

# ---------------------------------------------------------------------------
# 4 组 fixture 视图（纯数据，由共享 fixture 模块构造）
# ---------------------------------------------------------------------------
PRODUCTION_RESPONSE = fx.production_payload(order_type=None)
REWORK_SE13_DEVICE_ONLY = fx.rework_se13_payload()
REWORK_SM13_SN0 = fx.rework_sm13_payload()
REWORK_REBURN = fx.rework_se13_payload(reburn=True)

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
    assert data["test_code"] == fx.PROD_CODE
    assert len(data["test_code"]) == 8
    assert TEST_CODE_RE.fullmatch(data["test_code"])
    # 旧单不带返工字段：缺失时平台必须按生产单兼容
    for key in ("order_type", "allow_retest", "origin_wo_nos"):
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
    # 返工码无连字符；11 位在 4–32 位合法范围内
    assert len(data["test_code"]) == 11
    assert "-" not in data["test_code"]
    assert TEST_CODE_RE.fullmatch(data["test_code"])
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
    """产测码 `^[0-9A-Z]{4,32}$`：4/8/11/16/32 位合法，3/33 位与非法字符拒绝。"""
    assert TEST_CODE_RE.fullmatch(fx.PROD_CODE) and len(fx.PROD_CODE) == 8
    assert TEST_CODE_RE.fullmatch(fx.RW_CODE) and len(fx.RW_CODE) == 11
    assert TEST_CODE_RE.fullmatch(fx.RW_CODE_16) and len(fx.RW_CODE_16) == 16
    for code in ("A" * 4, "A" * 32):
        assert TEST_CODE_RE.fullmatch(code)
    for bad in ("A" * 3, "A" * 33, "AATEKHP8_1", "AATEKHP8-RW1"):
        assert not TEST_CODE_RE.fullmatch(bad)


def test_all_fixtures_share_consistent_shapes():
    """4 组 fixture 必备字段齐全，便于后续 monkeypatch 统一注入。"""
    for name, data in ALL_FIXTURES.items():
        assert data["test_code"], name
        # IDH 官方示例 product_model 可带括号后缀（如 "SE13(S64-A0-A3-10)"）
        assert ("SE13" in data["product_model"] or "SM13" in data["product_model"]), name
        assert isinstance(data["items"], list) and data["items"], name
        assert isinstance(data["test_items"], list), name
        for item in data["items"]:
            for key in ("sn", "device_sn", "mac0", "mac1"):
                assert key in item, f"{name}: item 缺少 {key}"
            assert item["sn"] or item["device_sn"], f"{name}: 行没有身份键"


def test_fixture_rework_se13_matches_official_idh_example():
    """按 IDH 官方最小示例（15:03）校准：order/item 层级新增字段。"""
    data = REWORK_SE13_DEVICE_ONLY
    assert data["product_model"] == "SE13(S64-A0-A3-10)"
    assert data["product_line"] == "SE13"
    assert data["origin_wo_no"] is None
    assert data["ready"] is True
    assert data["blocked_count"] == 0
    assert data["sn_total"] == 2 and data["sn_count"] == 2
    assert data["sn_list"] == [fx.DEV_A, fx.DEV_B]
    for item in data["items"]:
        assert item["sn"] == ""  # 不是 null
        assert item["device_sn"]
        assert item["status"] == "ready"
        assert item["reason"] is None
        assert item["replaced_by"] is None  # keep：不替换
        assert item["allow_retest"] is True
        assert item["identity_policy"] in ("keep", "reburn")
        assert item["action"] in ("retest", "reburn")


def test_fixture_rework_reburn_sets_identity_policy_and_replaced_by():
    data = REWORK_REBURN
    for item in data["items"]:
        assert item["identity_policy"] == "reburn"
        assert item["action"] == "reburn"
        assert item["new_device_sn"]
        assert item["replaced_by"] == item["new_device_sn"]


def test_fixture_rework_pending_sn_not_assigned():
    """未下发 SN：HTTP 200 + ready=false + reason=rework_sn_not_assigned，sn_total=0。"""
    data = fx.rework_pending_payload()
    assert data["ready"] is False
    assert data["reason"] == "rework_sn_not_assigned"
    assert data["sn_total"] == 0
    assert data["sn_count"] == 0
    assert data["items"] == []
    assert data["sn_list"] == []


# ---------------------------------------------------------------------------
# 契约断言：归一化 / 认领 / 回填 payload（依赖后端第 1 批实现；未落盘前预期 red）
# 只使用 rework_fixtures 冻结符号：FakeIdh / install_fake_idh / *_payload / fill_result_sample
# ---------------------------------------------------------------------------
def _install(monkeypatch, mocker, tmp_path, fake, *, line="SE13",
             code=fx.RW_CODE, wo=WO_SE13):
    fx.install_fake_idh(monkeypatch, mocker, tmp_path, fake,
                        line=line, code=code, wo_no=wo)
    return fake


def _mock_order(monkeypatch, mocker, tmp_path, payload, *, line="SE13",
                code=fx.RW_CODE, wo=WO_SE13):
    fake = fx.FakeIdh(order_payload=payload)
    return _install(monkeypatch, mocker, tmp_path, fake,
                    line=line, code=code, wo=wo)


def _seed(monkeypatch, mocker, tmp_path, payload, *, line="SE13",
          code=fx.RW_CODE, wo=WO_SE13):
    _mock_order(monkeypatch, mocker, tmp_path, payload,
                line=line, code=code, wo=wo)
    return idh_service.fetch_work_order("", code)


# ---- C-01 / C-02 产测码 ----

def test_normalize_test_code_boundaries_4_8_11_16_32():
    assert idh_service.normalize_test_code("A" * 4) == "A" * 4
    assert idh_service.normalize_test_code(fx.PROD_CODE) == fx.PROD_CODE
    assert idh_service.normalize_test_code(fx.RW_CODE) == fx.RW_CODE
    assert idh_service.normalize_test_code(fx.RW_CODE_16) == fx.RW_CODE_16
    assert idh_service.normalize_test_code("A" * 32) == "A" * 32
    assert idh_service.normalize_test_code(" aatekhp8rw1 ") == fx.RW_CODE
    assert idh_service.normalize_test_code("AATEKHP8-RW1") == fx.RW_CODE


def test_normalize_test_code_rejects_out_of_range_and_bad_chars():
    for bad in ("A" * 3, "A" * 33, "AATEKHP8_1", "AATEKHP8!"):
        with pytest.raises(ValueError):
            idh_service.normalize_test_code(bad)


# ---- C-03..C-06b 归一化：production / rework SE13 / SM13 / reburn ----

def test_normalize_legacy_production_defaults_order_type(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path,
          fx.production_payload(order_type=None),
          line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    data = idh_service.fetch_work_order("", fx.PROD_CODE)
    assert data["order_type"] == "production"
    assert data["allow_retest"] is False
    assert data["origin_wo_nos"] == []


def test_normalize_rework_se13_device_only(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(),
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["order_type"] == "rework"
    assert data["allow_retest"] is True
    assert data["origin_wo_nos"] == ["HQSN20261226001-ZB", "HQSN20261226002-ZB"]
    assert data["inherited_from_wo_no"] == "HQSN20261226001-ZB"
    assert data["sn_required"] is False
    assert data["rework_of_test_code"] == fx.PROD_CODE
    it = data["items"][0]
    assert it["sn"] == ""
    assert it["device_sn"] == fx.DEV_A
    assert it["sn_from_device"] is True
    assert it["test_key"] == fx.DEV_A
    assert it["source_wo_no"] == "HQSN20261226001-ZB"
    assert it["source_status"] == "passed"
    assert it.get("new_device_sn", "") == ""


def test_normalize_rework_sm13_uses_sn0(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
          line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["order_type"] == "rework"
    it = data["items"][0]
    assert it["sn"] == fx.SN0_A
    assert it["sn_from_device"] is False
    assert it["test_key"] == fx.SN0_A


def test_normalize_rework_reburn_keeps_new_device_sn(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True),
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["items"][0]["new_device_sn"] == fx.NEW_DEV_A
    assert data["items"][1]["new_device_sn"] == fx.NEW_DEV_B


def test_normalize_rework_of_test_code_present_passthrough(monkeypatch, mocker, tmp_path):
    payload = fx.rework_se13_payload()
    payload["rework_of_test_code"] = fx.PROD_CODE
    _seed(monkeypatch, mocker, tmp_path, payload,
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["rework_of_test_code"] == fx.PROD_CODE


def test_normalize_rework_of_test_code_absent_ignored(monkeypatch, mocker, tmp_path):
    payload = fx.rework_se13_payload()
    payload.pop("rework_of_test_code", None)
    _seed(monkeypatch, mocker, tmp_path, payload,
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["order_type"] == "rework"
    assert not data.get("rework_of_test_code")


def test_rework_of_test_code_not_used_in_claim(monkeypatch, mocker, tmp_path):
    """rework_of_test_code 只作展示/追溯，不参与返工认领键。"""
    payload = fx.rework_se13_payload()
    payload["rework_of_test_code"] = "WRONGCODE"
    _seed(monkeypatch, mocker, tmp_path, payload,
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    ok, _reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")
    assert ok is True


# ---- C-07..C-14 认领 wrapper：claim_rework_item ----

def test_claim_rework_se13_by_device_sn(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(),
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    ok, _reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")
    assert ok is True
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.DEV_A, "t1") == "in_progress"


def test_claim_rework_se13_passed_allows_retest(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(),
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    idh_service.set_work_order_sn_claim(fx.RW_CODE, fx.DEV_A, "t1", "passed")
    ok, _reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2",
        allow_retest=True)
    assert ok is True
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.DEV_A, "t2") == "in_progress"


def test_claim_rework_rejects_in_use_and_defective(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(),
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    ok, reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2",
        allow_retest=True)
    assert (ok, reason) == (False, "in_use")
    idh_service.set_work_order_sn_claim(fx.RW_CODE, fx.DEV_A, "t1", "defective")
    ok, reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2",
        allow_retest=True)
    assert (ok, reason) == (False, "defective")


def test_claim_rework_rejects_sn_not_in_list(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(),
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    ok, reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", "HQDZTE0BFABBF9999", task_id="t1")
    assert (ok, reason) == (False, "not_in_work_order")


def test_claim_rework_sm13_by_sn0(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
          line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    ok, _reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn="", sn0=fx.SN0_A, task_id="t1")
    assert ok is True
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.SN0_A, "t1") == "in_progress"


def test_claim_rework_sm13_falls_back_to_device_sn(monkeypatch, mocker, tmp_path):
    payload = fx.rework_sm13_payload()
    payload["items"][0]["device_sn"] = fx.DEV_A
    _seed(monkeypatch, mocker, tmp_path, payload,
          line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    ok, _reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn=fx.DEV_A,
        sn0="UNKNOWN-SN0", task_id="t1")
    assert ok is True


def test_claim_rework_cross_order_conflict_rejected(monkeypatch, mocker, tmp_path):
    """同名 SN 已在另一张返工单 claim → 拒绝。"""
    code2 = "AATEKHP8RW2"
    p1 = fx.rework_se13_payload(code=fx.RW_CODE)
    p2 = fx.rework_se13_payload(code=code2)
    fake = fx.FakeIdh(order_payloads={fx.RW_CODE: p1, code2: p2})
    _install(monkeypatch, mocker, tmp_path, fake,
             line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    idh_service.fetch_work_order("", code2)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    ok, _reason = idh_service.claim_rework_item(
        code2, WO_SE13, "SE13", fx.DEV_A, task_id="t2")
    assert ok is False


def test_claim_production_still_rejects_passed_by_default(monkeypatch, mocker, tmp_path):
    _seed(monkeypatch, mocker, tmp_path, fx.production_payload(),
          line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    ok, _reason = idh_service.claim_work_order_sn_value(
        fx.PROD_CODE, WO_PROD, fx.DEV_A, "p1")
    assert ok is True
    idh_service.set_work_order_sn_claim(fx.PROD_CODE, fx.DEV_A, "p1", "passed")
    assert idh_service.claim_work_order_sn_value(
        fx.PROD_CODE, WO_PROD, fx.DEV_A, "p2") == (False, "already_passed")


# ---- C-15..C-19 回填 payload：SE13 省略 sn / SM13 带 sn / 409 幂等 / 400 报错 ----

def test_fill_rework_se13_omits_sn_keeps_device_and_ref_sn(monkeypatch, mocker, tmp_path):
    fake = _mock_order(monkeypatch, mocker, tmp_path,
                       fx.rework_se13_payload(),
                       line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    idh_service.fetch_work_order("", fx.RW_CODE)  # 写入返工工单快照
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A,
                               test_id="t-s13-1")],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res["updated"] == 1
    calls = fake.fill_calls()
    assert len(calls) == 1
    body = calls[0]["body"]
    item = body["results"][0]
    assert "sn" not in item
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.DEV_A
    assert item["passed"] is True
    assert body["test_type"] == "interface"


def test_fill_rework_sm13_carries_sn_device_sn_ref_sn(monkeypatch, mocker, tmp_path):
    fake = _mock_order(monkeypatch, mocker, tmp_path,
                       fx.rework_sm13_payload(),
                       line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn=fx.SN0_A, ref_sn=fx.SN0_A,
                               test_id="t-sm-1")],
        wo_no=WO_SM13, test_code=fx.RW_CODE, test_type="interface")
    assert res["updated"] == 1
    item = fake.fill_calls()[0]["body"]["results"][0]
    assert item["sn"] == fx.SN0_A
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.SN0_A


def test_fill_device_only_not_dropped_when_sn_empty(monkeypatch, mocker, tmp_path):
    fake = _mock_order(monkeypatch, mocker, tmp_path,
                       fx.rework_se13_payload(),
                       line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    res = idh_service.fill_results(
        [{"device_sn": fx.DEV_B, "ref_sn": fx.DEV_B, "passed": False,
          "result": {"test_id": "t-s13-2"}}],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res["updated"] == 1
    assert len(fake.fill_calls()) == 1
    assert fake.fill_calls()[0]["body"]["results"][0]["device_sn"] == fx.DEV_B


class _HttpIdhStub:
    """真实 HTTP 层 stub：验证 409 幂等 / 400 非重试的 HTTP 状态语义。"""

    def __init__(self, order_payload=None, post_status=200, post_body=None):
        self.order_payload = order_payload or {}
        self.post_status = post_status
        self.post_body = post_body or {
            "code": 0, "message": "ok",
            "data": {"updated": 1, "wo_id": "wo-rw-1",
                     "wo_no": WO_SE13}}
        self.requests = []
        outer = self

        class _H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, obj):
                raw = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except BrokenPipeError:
                    pass

            def do_GET(self):
                outer.requests.append(("GET", self.path))
                self._send(200, {"code": 0, "message": "success",
                                 "data": outer.order_payload})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                try:
                    body = json.loads(raw or b"{}")
                except Exception:
                    body = {}
                outer.requests.append(("POST", self.path, body))
                self._send(outer.post_status, outer.post_body)

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.port = self._srv.server_address[1]
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


def _use_real_http(monkeypatch, mocker, tmp_path, stub):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(Config, "LOG_DIR", tmp_path)
    cfg = {**fx.cfg_for("SE13", fx.RW_CODE, WO_SE13), "base_url": stub.url}
    monkeypatch.setattr(idh_service, "_load", lambda: cfg)
    idh_service._reset_rate_limit()


def test_fill_409_is_idempotent_success(monkeypatch, mocker, tmp_path):
    """真实 HTTP 409：视为幂等成功，不抛异常，返回 duplicate=true。"""
    stub = _HttpIdhStub(order_payload=fx.rework_se13_payload(),
                        post_status=409,
                        post_body={"code": 409, "message": "已存在"})
    try:
        _use_real_http(monkeypatch, mocker, tmp_path, stub)
        idh_service.fetch_work_order("", fx.RW_CODE)
        res = idh_service.fill_results(
            [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A)],
            wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
        assert res.get("duplicate") is True
        assert res.get("updated") == 0
    finally:
        stub.stop()


def test_fill_400_raises_non_retryable_error(monkeypatch, mocker, tmp_path):
    stub = _HttpIdhStub(order_payload=fx.rework_se13_payload(),
                        post_status=400,
                        post_body={"code": 400,
                                   "message": "SN 不属于工单"})
    try:
        _use_real_http(monkeypatch, mocker, tmp_path, stub)
        idh_service.fetch_work_order("", fx.RW_CODE)
        with pytest.raises(Exception):
            idh_service.fill_results(
                [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A)],
                wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
        assert len([r for r in stub.requests if r[0] == "POST"]) == 1
    finally:
        stub.stop()


# ---- PM 14:32 复核退回点：allow_retest 缺省值 / order_type fallback ----

def test_normalize_rework_allow_retest_defaults_true_when_missing(
        monkeypatch, mocker, tmp_path):
    """rework 单缺 allow_retest 时应默认 True（允许 passed 重测），显式 false 才 False。"""
    payload = fx.rework_se13_payload()
    payload.pop("allow_retest", None)
    _seed(monkeypatch, mocker, tmp_path, payload,
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["order_type"] == "rework"
    assert data["allow_retest"] is True

    payload_false = fx.rework_se13_payload()
    payload_false["allow_retest"] = False
    _seed(monkeypatch, mocker, tmp_path, payload_false,
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data2 = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data2["allow_retest"] is False


def test_normalize_rework_order_type_fallback_without_explicit_field(
        monkeypatch, mocker, tmp_path):
    """order_type 缺失时按返工特征（rework_of_test_code/origin_wo_nos/new_device_sn）兜底。"""
    payload = fx.rework_se13_payload()
    payload.pop("order_type", None)
    _seed(monkeypatch, mocker, tmp_path, payload,
          line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["order_type"] == "rework"

    # 旧生产单仍按 production 兼容
    _seed(monkeypatch, mocker, tmp_path, fx.production_payload(order_type=None),
          line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    prod = idh_service.fetch_work_order("", fx.PROD_CODE)
    assert prod["order_type"] == "production"


# ---------------------------------------------------------------- C-23
def test_c23_product_model_with_parentheses_still_se13(monkeypatch, mocker, tmp_path):
    """product_model 带括号后缀（SE13(S64-A0-A3-10)）仍识别为 SE13，按 device-only 归一化。"""
    data0 = fx.rework_se13_payload()
    assert data0["product_model"] == "SE13(S64-A0-A3-10)"
    _seed(monkeypatch, mocker, tmp_path, data0, line="SE13",
          code=fx.RW_CODE, wo=WO_SE13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert idh_service._order_is_se13({"product_model": "SE13(S64-A0-A3-10)"}) is True
    it = data["items"][0]
    assert it["sn"] == ""
    assert it["device_sn"] == fx.DEV_A
    assert it["sn_from_device"] is True
    assert it["test_key"] == fx.DEV_A


# ---------------------------------------------------------------- C-21 / C-22
# ready=false 拒绝建任务 / deduped=1 视为成功（后端已实现，取消 xfail）。
def test_c21_ready_false_rejects_task_creation_with_reason(
        monkeypatch, mocker, tmp_path):
    from fastapi import HTTPException
    from backend.api import interface_loop_api as api

    pending = fx.rework_pending_payload()
    fake = fx.FakeIdh(order_payload=pending)
    fx.install_fake_idh(monkeypatch, mocker, tmp_path, fake,
                        line="SE13", code=fx.RW_CODE, wo_no=WO_SE13)
    mocker.patch.object(api.station_config, "load", return_value={"stations": [
        {"no": 1, "name": "工位1", "ip": "10.0.0.11", "enabled": True},
    ]})
    mocker.patch.object(api, "_forbidden_test_codes", return_value=set())
    with pytest.raises(HTTPException) as exc:
        api.create_batch(api.InterfaceLoopBatchReq(
            station_nos=[1], test_code=fx.RW_CODE,
            test_type="se13_interface_test", product_model="SE13"))
    assert exc.value.status_code in (400, 409)
    assert "rework_sn_not_assigned" in str(exc.value.detail)
    # 不应落任务行
    con = __import__("sqlite3").connect(str(tmp_path / "results.db"))
    try:
        n = con.execute(
            "SELECT COUNT(*) FROM interface_loop_tasks").fetchone()[0]
    except Exception:
        n = 0
    finally:
        con.close()
    assert n == 0


def test_c22_fill_200_deduped_is_success(monkeypatch, mocker, tmp_path):
    stub = _HttpIdhStub(
        order_payload=fx.rework_se13_payload(),
        post_status=200,
        post_body={"code": 0, "message": "已回填",
                   "data": {"updated": 0, "deduped": 1,
                            "wo_id": "wo-rw-1", "wo_no": WO_SE13,
                            "test_code": fx.RW_CODE, "order_type": "rework"}})
    try:
        _use_real_http(monkeypatch, mocker, tmp_path, stub)
        idh_service.fetch_work_order("", fx.RW_CODE)
        res = idh_service.fill_results(
            [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A)],
            wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
        assert res.get("deduped") == 1
        assert res.get("updated") == 0
    finally:
        stub.stop()


# ---------------------------------------------------------------- C-24 / C-25
# 按 IDH 最终示例（17:00，855bd03/857bd03）：items[].identity_key /
# items[].claim_identity / 顶层 rework_of_test_code_source。
def test_c24_identity_key_prefers_device_sn():
    """C-24：identity_key = device_sn 优先，否则 sn；SE13 sn="" 时取 device_sn。"""
    # 规则本身：所有返工 fixture 条目均满足「device_sn 优先，否则 sn」
    for data in (REWORK_SE13_DEVICE_ONLY, REWORK_REBURN,
                 REWORK_SM13_SN0, fx.rework_sm13_payload(reburn=True)):
        assert data["rework_of_test_code_source"] == "explicit"
        for item in data["items"]:
            expected = item["device_sn"] or item["sn"]
            assert item["identity_key"] == expected
    # SE13 device-only：sn=""，identity_key 必须等于 device_sn（旧号）
    for data in (REWORK_SE13_DEVICE_ONLY, REWORK_REBURN):
        for item in data["items"]:
            assert item["sn"] == ""
            assert item["identity_key"] == item["device_sn"]
            assert item["identity_key"] != item["claim_identity"] or (
                item["identity_policy"] == "keep")
    # SM13：清单 device_sn=""，identity_key 回退到 sn（SN0）
    for data in (REWORK_SM13_SN0, fx.rework_sm13_payload(reburn=True)):
        for item in data["items"]:
            assert item["device_sn"] == ""
            assert item["identity_key"] == item["sn"]


def test_c25_claim_identity_reburn_new_sn_keep_identity_key():
    """C-25：reburn 条目 claim_identity=new_device_sn；keep 时=identity_key。"""
    for data in (REWORK_SE13_DEVICE_ONLY, REWORK_SM13_SN0):
        for item in data["items"]:
            assert item["identity_policy"] == "keep"
            assert item["claim_identity"] == item["identity_key"]
    for data in (REWORK_REBURN, fx.rework_sm13_payload(reburn=True)):
        for item in data["items"]:
            assert item["identity_policy"] == "reburn"
            assert item["new_device_sn"]
            assert item["claim_identity"] == item["new_device_sn"]
            assert item["claim_identity"] != item["identity_key"]
            assert item["claim_identity"] == item["replaced_by"]


def _claim_task(code, wo_no, *, line, identity_policy):
    from backend.services.interface_loop import InterfaceLoopTask
    t = InterfaceLoopTask.__new__(InterfaceLoopTask)
    t.task_id = f"t-c26-{line.lower()}-{identity_policy}"
    t.cfg = {
        "order_type": "rework", "identity_policy": identity_policy,
        "flash_policy": "no_flash", "test_code": code, "wo_no": wo_no,
        "station_ip": "10.0.0.9",
        "test_type": f"{line.lower()}_interface_test",
        "product_model": line, "allow_retest": True,
    }
    t._log = lambda *a, **k: None
    return t


def test_c26_claim_key_uses_claim_identity(monkeypatch, mocker, tmp_path):
    """C-26：平台 claim_key 用 claim_identity（reburn=新号，keep=identity_key），
    板子匹配仍用 identity_key（旧号），ref_device_sn 记录旧号。"""
    # --- SM13 reburn：板端 SN0=SN0_A 命中 identity_key=SN0_A；
    #     claim_identity=NEW_DEV_SM_A（新号）→ claim_key=新号，ref=SN0_A
    _seed(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(reburn=True),
          line="SM13", code=fx.RW_CODE, wo=WO_SM13)

    class _FakeOem:
        def read_device_oem(self, ip, timeout=5, require_fields=False):
            return {"sn0": fx.SN0_A, "sn1": "HQDZTM0BFABBG0038"}

    monkeypatch.setattr("backend.services.oem_service.get_oem_service",
                        lambda: _FakeOem())
    t = _claim_task(fx.RW_CODE, WO_SM13, line="SM13", identity_policy="reburn")
    item = t._claim_item()
    assert item is not None
    assert item["claim_key"] == fx.NEW_DEV_SM_A
    assert item["ref_device_sn"] == fx.SN0_A
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.NEW_DEV_SM_A, t.task_id) == "in_progress"

    # --- SE13 reburn：板端 DEVICE_SN=DEV_A 命中 identity_key=DEV_A；
    #     claim_identity=NEW_DEV_A → claim_key=新号，ref=DEV_A
    #     每个子用例用独立产测码，避免同一 results.db 里 SM13 快照按
    #     test_code 合并后按 sn0 误命中 SM13 条目（真实环境一码一单）。
    code_se13 = "AATEKHP8RW2"
    _seed(monkeypatch, mocker, tmp_path,
          fx.rework_se13_payload(code=code_se13, reburn=True),
          line="SE13", code=code_se13, wo=WO_SE13)

    class _FakeOemSe13:
        def read_device_oem(self, ip, timeout=5, require_fields=False):
            return {"sn0": "HQDZTM0BFABBB0181", "sn1": fx.DEV_A}

    monkeypatch.setattr("backend.services.oem_service.get_oem_service",
                        lambda: _FakeOemSe13())
    t2 = _claim_task(code_se13, WO_SE13, line="SE13",
                     identity_policy="reburn")
    item2 = t2._claim_item()
    assert item2 is not None
    assert item2["claim_key"] == fx.NEW_DEV_A
    assert item2["ref_device_sn"] == fx.DEV_A

    # --- keep：claim_identity=identity_key → claim_key 与旧号一致
    code_keep = "AATEKHP8RW3"
    _seed(monkeypatch, mocker, tmp_path,
          fx.rework_sm13_payload(code=code_keep),
          line="SM13", code=code_keep, wo=WO_SM13)
    t3 = _claim_task(code_keep, WO_SM13, line="SM13",
                     identity_policy="keep")
    item3 = t3._claim_item()
    assert item3 is not None
    assert item3["claim_key"] == fx.SN0_A
    assert item3["ref_device_sn"] == fx.SN0_A


# ---------------------------------------------------------------- C-27 (Q-01)
def _relabel_task(payload, *, line):
    from backend.services.interface_loop import InterfaceLoopTask
    t = InterfaceLoopTask.__new__(InterfaceLoopTask)
    t.task_id = f"t-q01-{line.lower()}"
    t.cfg = {
        "order_type": payload.get("order_type", "rework"),
        "identity_policy": payload["items"][0]["identity_policy"],
        "flash_policy": "no_flash",
        "test_code": payload["test_code"],
        "wo_no": payload["wo_no"],
        "station_ip": "10.0.0.9",
        "test_type": f"{line.lower()}_interface_test",
        "product_model": line,
        "allow_retest": True,
    }
    t._log = lambda *a, **k: None
    t._update = lambda **kw: t.cfg.update(kw)
    return t


def test_c27_relabel_required_only_se13_reburn():
    """Q-01（9f5c86b）：“标签印什么就重贴什么”——仅 SE13 reburn 置 relabel=1；
    SM13 reburn（标签=SN0）与 keep 均不置位。"""
    se13 = _relabel_task(fx.rework_se13_payload(reburn=True), line="SE13")
    se13._mark_relabel_required(fx.NEW_DEV_A)
    assert int(se13.cfg.get("relabel_required") or 0) == 1
    assert "请重贴标签" in str(se13.cfg.get("message"))
    assert fx.NEW_DEV_A in str(se13.cfg.get("message"))

    sm13 = _relabel_task(fx.rework_sm13_payload(reburn=True), line="SM13")
    sm13._mark_relabel_required(fx.NEW_DEV_SM_A)
    assert not sm13.cfg.get("relabel_required")
    assert "请重贴标签" not in str(sm13.cfg.get("message"))

    for payload, line in ((fx.rework_se13_payload(), "SE13"),
                          (fx.rework_sm13_payload(), "SM13")):
        t = _relabel_task(payload, line=line)
        t._mark_relabel_required(fx.DEV_A)
        assert not t.cfg.get("relabel_required")


# ---------------------------------------------------------------- C-28 / C-29
def _loop_start_task(payload, *, line="SM13"):
    from backend.services.interface_loop import InterfaceLoopTask
    t = InterfaceLoopTask.__new__(InterfaceLoopTask)
    t.task_id = f"t-c28-{line.lower()}"
    t.cfg = {
        "order_type": payload.get("order_type", "rework"),
        "identity_policy": payload["items"][0]["identity_policy"],
        "flash_policy": "no_flash",
        "test_code": payload["test_code"],
        "wo_no": payload["wo_no"],
        "station_ip": "10.0.0.10" if line == "SM13" else "10.0.0.9",
        "test_type": f"{line.lower()}_interface_test",
        "product_model": line,
        "allow_retest": True,
        # fetch_work_order 会就地归一化 payload（items 被替换、不再带 identity_key），
        # 故按归一化后的 sn/device_sn 回退取旧号。
        "current_ref_sn": (payload["items"][0].get("identity_key")
                           or payload["items"][0].get("sn")
                           or payload["items"][0].get("device_sn") or ""),
        "test_options": {},
        "profile": "",
    }
    t._log = lambda *a, **k: None
    t._update = lambda **kw: t.cfg.update(kw)
    t._current_test_id = ""
    return t


@pytest.mark.asyncio
async def test_c28_interface_loop_reburn_completion_schedules_auto_fill(
        monkeypatch, mocker, tmp_path):
    """接口循环 reburn 完成后自动调度回填（PM 17:07 调查）：
    `_start_test` 参数带 source=interface_loop / device_sn=新号 / ref_sn=旧号；
    TestManager 终态 completed 时交给 auto_fill_on_complete 的 task 必须
    status=completed、params.source=interface_loop，并对 mock IDH 回填新号。"""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from backend.services import interface_loop as il
    from backend.services import result_export
    from backend.services import test_manager as tm_mod

    payload = fx.rework_sm13_payload(reburn=True)
    fake = _mock_order(monkeypatch, mocker, tmp_path, payload,
                       line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)

    # 1) 接口循环 _start_test：捕获下发给本机 /tests 的 payload
    posted = {}

    class _Resp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"test_id": "t-sub-c28"}

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, **k):
            posted[url] = json
            return _Resp()

    monkeypatch.setattr(il.httpx, "Client", _Client)
    loop_task = _loop_start_task(payload, line="SM13")
    assert loop_task._start_test(fx.NEW_DEV_SM_A) == "t-sub-c28"
    params = posted[il.API_BASE + "/tests"]["params"]
    assert params["source"] == "interface_loop"
    assert params["serial_number"] == fx.NEW_DEV_SM_A
    assert params["device_sn"] == fx.NEW_DEV_SM_A
    assert params["ref_sn"] == fx.SN0_A
    assert params["wo_no"] == WO_SM13
    assert params["test_code"] == fx.RW_CODE

    # 2) TestManager 创建子测试（serial_number 取自 params.serial_number），
    #    完成时自动调度 auto_fill_on_complete
    mocker.patch.object(result_export, "save_test_result", return_value="")
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"device_sn": fx.NEW_DEV_SM_A, "sn": fx.SN0_A}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    tm = tm_mod.TestManager(MagicMock(), MagicMock(), MagicMock())
    tm.executor = MagicMock()
    tm.executor.get_status.return_value = {
        "status": "completed",
        "results": [{"step_name": "chip_check", "result": "pass"}],
    }
    tm._restore_netplan_backup = AsyncMock()

    seen = {}
    real_af = idh_service.auto_fill_on_complete

    def _spy(task):
        seen["status"] = task.get("status")
        seen["source"] = (task.get("params") or {}).get("source")
        seen["ref_sn"] = (task.get("params") or {}).get("ref_sn")
        seen["serial_number"] = task.get("serial_number")
        return real_af(task)

    monkeypatch.setattr(idh_service, "auto_fill_on_complete", _spy)
    task = await tm.create_test("sm13_interface_test", "SM13",
                                device_ip="10.0.0.10", params=params)
    assert task["serial_number"] == fx.NEW_DEV_SM_A
    await tm._on_status_change(task["test_id"], "running", "completed")
    for _ in range(200):
        if fake.fill_calls():
            break
        await asyncio.sleep(0.02)
    assert seen == {"status": "completed", "source": "interface_loop",
                    "ref_sn": fx.SN0_A, "serial_number": fx.NEW_DEV_SM_A}
    calls = fake.fill_calls()
    assert len(calls) == 1
    item = calls[0]["body"]["results"][0]
    assert item["passed"] is True
    # SM13 的 sn 必须是设备回读的 SN0，device_sn 才是 reburn 新号
    assert item["sn"] == fx.SN0_A
    assert item["device_sn"] == fx.NEW_DEV_SM_A
    assert item["ref_sn"] == fx.SN0_A


def test_c29_interface_loop_api_base_honors_pt_api_base_env():
    """隔离实例（如 :8098）的接口循环子测试必须打本实例：flow_manager.py:64 与
    ptm_client.py:194 都读取 PT_API_BASE，interface_loop 也应一致；否则子测试落到
    8099 生产实例，隔离实例 TestManager 收不到完成回调 → auto_fill 不触发。"""
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PT_API_BASE": "http://127.0.0.1:8098/api/v1"}
    out = subprocess.run(
        [sys.executable, "-c",
         "from backend.services import interface_loop as m; print(m.API_BASE)"],
        cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip().splitlines()[-1] == "http://127.0.0.1:8098/api/v1"


def test_c30_sm13_reburn_fill_sn_falls_back_to_snapshot_sn0(
        monkeypatch, mocker, tmp_path):
    """C-30（D-REWORK-04 / 8b9a322）：身份回传缺失（identity_item 为空）时，
    SM13 reburn 自动回填的 sn 从工单快照按 new_device_sn/ref_sn 取 SN0，
    device_sn 仍为新号、ref_sn 为旧号。"""
    payload = fx.rework_sm13_payload(reburn=True)
    fake = _mock_order(monkeypatch, mocker, tmp_path, payload,
                       line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    mocker.patch.object(idh_service, "upload_device_identity",
                        return_value={"ok": False, "item": None})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t-c30", "status": "completed",
        "test_type": "sm13_interface_test", "product_model": "SM13",
        "serial_number": fx.NEW_DEV_SM_A,
        "params": {"wo_no": WO_SM13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_ip": "10.0.0.10",
                   "device_sn": fx.NEW_DEV_SM_A, "ref_sn": fx.SN0_A},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    res = idh_service.auto_fill_on_complete(task)
    assert res and res["updated"] == 1
    calls = fake.fill_calls()
    assert len(calls) == 1
    item = calls[0]["body"]["results"][0]
    assert item["sn"] == fx.SN0_A
    assert item["device_sn"] == fx.NEW_DEV_SM_A
    assert item["ref_sn"] == fx.SN0_A
    assert item["passed"] is True


def test_c31_se13_reburn_fill_omits_sn_even_when_identity_missing(
        monkeypatch, mocker, tmp_path):
    """C-31（D-REWORK-04 / 8b9a322 回归）：SE13 device-only reburn 在身份回传
    缺失（identity_item 为空）时，快照兜底取到的 sn 仍为 ""，fill_results 必须
    省略 sn 键，只带 device_sn=新号、ref_sn=旧号。"""
    payload = fx.rework_se13_payload(reburn=True)
    fake = _mock_order(monkeypatch, mocker, tmp_path, payload,
                       line="SE13", code=fx.RW_CODE, wo=WO_SE13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    mocker.patch.object(idh_service, "upload_device_identity",
                        return_value={"ok": False, "item": None})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t-c31", "status": "completed",
        "test_type": "se13_interface_test", "product_model": "SE13",
        "serial_number": fx.NEW_DEV_A,
        "params": {"wo_no": WO_SE13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_ip": "10.0.0.9",
                   "device_sn": fx.NEW_DEV_A, "ref_sn": fx.DEV_A},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    res = idh_service.auto_fill_on_complete(task)
    assert res and res["updated"] == 1
    calls = fake.fill_calls()
    assert len(calls) == 1
    item = calls[0]["body"]["results"][0]
    assert "sn" not in item
    assert item["device_sn"] == fx.NEW_DEV_A
    assert item["ref_sn"] == fx.DEV_A
    assert item["passed"] is True


# ---------------------------------------------------------------- C-32 / C-33 / C-34
# 后端 code review（PM 18:52 批准修复）三缺陷：D-REWORK-05/06/07。
@pytest.mark.xfail(
    strict=True,
    reason="D-REWORK-05 待后端：跨返工单冲突只探本单 identity_key/claim_identity，reburn 新号落库后漏检",
)
def test_c32_cross_rework_order_conflict_detected_after_reburn_claim(
        monkeypatch, mocker, tmp_path):
    """D-REWORK-05：A 单 reburn 按新号落 claim 后，B 单同旧号 keep 或换新号 reburn
    都必须被跨单冲突拒绝（in_use）。"""
    p_rw1 = fx.rework_se13_payload(code="AATEKHP8RW1", reburn=True)
    p_keep = fx.rework_se13_payload(code="AATEKHP8RW3")
    p_rw2 = fx.rework_se13_payload(code="AATEKHP8RW2", reburn=True)
    p_rw2["items"][0]["new_device_sn"] = "HQDZTE0BFABBF0289"
    p_rw2["items"][0]["claim_identity"] = "HQDZTE0BFABBF0289"
    p_rw2["items"][0]["replaced_by"] = "HQDZTE0BFABBF0289"
    fake = fx.FakeIdh(order_payloads={
        "AATEKHP8RW1": p_rw1, "AATEKHP8RW3": p_keep, "AATEKHP8RW2": p_rw2})
    _install(monkeypatch, mocker, tmp_path, fake,
             line="SE13", code="AATEKHP8RW1", wo=WO_SE13)
    for code in ("AATEKHP8RW1", "AATEKHP8RW3", "AATEKHP8RW2"):
        idh_service.fetch_work_order("", code)
    assert idh_service.claim_rework_item(
        "AATEKHP8RW1", WO_SE13, "SE13", fx.DEV_A, task_id="t-rw1")[0] is True
    ok_keep, reason_keep = idh_service.claim_rework_item(
        "AATEKHP8RW3", WO_SE13, "SE13", fx.DEV_A, task_id="t-keep")
    assert (ok_keep, reason_keep) == (False, "in_use")
    ok_rw2, reason_rw2 = idh_service.claim_rework_item(
        "AATEKHP8RW2", WO_SE13, "SE13", fx.DEV_A, task_id="t-rw2")
    assert (ok_rw2, reason_rw2) == (False, "in_use")


@pytest.mark.xfail(
    strict=True,
    reason="D-REWORK-06 待后端：keep 时板端 DEVICE_SN != SN0，auto_fill 归属 guard 三路都不命中被跳过",
)
def test_c33_keep_auto_fill_not_skipped_when_sn0_differs_from_device_sn(
        monkeypatch, mocker, tmp_path):
    """D-REWORK-06：SM13 keep 清单 sn=SN0_A、板端 DEVICE_SN=...0038（!= SN0）时，
    auto_fill_on_complete 不得因“SN 不属于工单”跳过；回填 sn=SN0_A、
    device_sn=板端 DEVICE_SN、ref_sn=SN0_A。"""
    fake = _mock_order(monkeypatch, mocker, tmp_path,
                       fx.rework_sm13_payload(),
                       line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    board_dev = "HQDZTM0BFABBG0038"
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn=board_dev, sn0=fx.SN0_A,
        task_id="t-keep")[0] is True
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"sn": fx.SN0_A, "device_sn": board_dev}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t-keep", "status": "completed",
        "test_type": "sm13_interface_test", "product_model": "SM13",
        "serial_number": board_dev,
        "params": {"wo_no": WO_SM13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_ip": "10.0.0.10",
                   "device_sn": board_dev, "ref_sn": fx.SN0_A},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    res = idh_service.auto_fill_on_complete(task)
    assert res and res["updated"] == 1
    calls = fake.fill_calls()
    assert len(calls) == 1
    item = calls[0]["body"]["results"][0]
    assert item["sn"] == fx.SN0_A
    assert item["device_sn"] == board_dev
    assert item["ref_sn"] == fx.SN0_A


@pytest.mark.xfail(
    strict=True,
    reason="D-REWORK-07 待后端：offline 入队用 SN0、直连成功 supersede_pending 用新号，pending 不作废",
)
def test_c34_direct_fill_supersedes_pending_outbox_with_same_sn_key(
        monkeypatch, mocker, tmp_path):
    """D-REWORK-07：SM13 reburn 断网失败入 outbox（sn=SN0_A）后恢复直连成功，
    同一次结果对应的 pending 行必须被作废（superseded），避免后续 flush 重复回填。"""
    import sqlite3
    fake = _mock_order(monkeypatch, mocker, tmp_path,
                       fx.rework_sm13_payload(reburn=True),
                       line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn="HQDZTM0BFABBG0038",
        sn0=fx.SN0_A, task_id="t-07")
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"sn": fx.SN0_A, "device_sn": fx.NEW_DEV_SM_A}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t-07", "status": "completed",
        "test_type": "sm13_interface_test", "product_model": "SM13",
        "serial_number": fx.NEW_DEV_SM_A,
        "params": {"wo_no": WO_SM13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_ip": "10.0.0.10",
                   "device_sn": fx.NEW_DEV_SM_A, "ref_sn": fx.SN0_A},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }

    def _offline(*a, **k):
        raise RuntimeError("无法连接 IDH 平台：offline")

    monkeypatch.setattr(idh_service, "_request", _offline)
    assert idh_service.auto_fill_on_complete(task) is None
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        rows = con.execute(
            "SELECT sn, status FROM idh_outbox WHERE test_id=?",
            ("t-07",)).fetchall()
    finally:
        con.close()
    assert rows == [(fx.SN0_A, "pending")]

    monkeypatch.setattr(idh_service, "_request", fake.request)
    res = idh_service.auto_fill_on_complete(task)
    assert res and res["updated"] == 1
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        rows2 = con.execute(
            "SELECT sn, status FROM idh_outbox WHERE test_id=?",
            ("t-07",)).fetchall()
    finally:
        con.close()
    assert rows2 == [(fx.SN0_A, "superseded")]
