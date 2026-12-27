"""返工单 P1 测试共用 mock fixture（依据 docs/rework-order-development-20261227.md 第 5 节）。

不依赖真实 IDH / 真板：所有响应均为本地构造 JSON。测试通过 monkeypatch
`idh_service._request` 注入，记录平台发出的请求（method/path/body）供契约断言。
"""
from __future__ import annotations

from typing import Any, Optional

from backend.config import Config
from backend.services import idh_service

# 产测码：生产 8 位 / 返工 11 位 / 返工 16 位
PROD_CODE = "AATEKHP8"
RW_CODE = "AATEKHP8RW1"
RW_CODE_16 = "AATEKHP8RW123456"
REWORK_SN_NOT_ASSIGNED = "rework_sn_not_assigned"

# 测试号段（与文档示例一致）
DEV_A = "HQDZTE0BFABBF0181"
DEV_B = "HQDZTE0BFABBF0182"
NEW_DEV_A = "HQDZTE0BFABBF0281"
NEW_DEV_B = "HQDZTE0BFABBF0282"
SN0_A = "HQDZTM0BFABBB0181"
SN0_B = "HQDZTM0BFABBB0182"
NEW_DEV_SM_A = "HQDZTM0BFABBB0281"
NEW_DEV_SM_B = "HQDZTM0BFABBB0282"

PRODUCT_SE13 = {
    "product_type": "0x01", "module_type": "S64-A0-A3-10",
    "dts_type": "cv84x6_se13v1_32G", "product": "SE13",
    "chip": "CV84X6", "hw_version": "V1.0", "vender": "SOPHGO",
}
PRODUCT_SM13 = {
    "product_type": "0x16", "module_type": "S64-N3-83-10",
    "dts_type": "cv84x6_sm13v1_32G", "product": "SM13",
    "chip": "CV84X6", "hw_version": "V1.0", "vender": "SOPHGO",
}


def production_payload(order_type: Optional[str] = "production",
                       se13: bool = True) -> dict:
    """生产单 GET /public/test/{code} 响应（旧单可省略 order_type）。"""
    data = {
        "wo_no": "HQSN20261226001-ZB",
        "wo_id": "wo-prod-1",
        "test_code": PROD_CODE,
        "product_model": "SE13" if se13 else "SM13",
        "sn_required": False if se13 else True,
        "mac_required": False if se13 else True,
        "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
        "items": (
            [{"sn": "", "device_sn": DEV_A, "mac0": "e0a509031214",
              "mac1": "e0a509031314"}]
            if se13 else
            [{"sn": SN0_A, "device_sn": DEV_A, "mac0": "e0a509031214",
              "mac1": "e0a509031314"}]
        ),
    }
    if order_type is not None:
        data["order_type"] = order_type
    return data


def rework_se13_payload(code: str = RW_CODE, *,
                        reburn: bool = False) -> dict:
    """SE13 返工单：device-only（sn_required=false），清单只有 DEVICE_SN。

    字段按 IDH 官方最小示例（2026-12-27 15:03）+ 最终示例（17:00，IDH 855bd03/
    857bd03）对齐：items[].sn=""（不是 null）、device_sn 必有、
    items[].identity_key = device_sn 优先否则 sn（本组恒为 device_sn）、
    items[].claim_identity = reburn 时 new_device_sn 否则 identity_key、
    new_device_sn 仅 reburn 非空、origin_wo_no=null、顶层
    rework_of_test_code_source="explicit"、product_model="SE13(S64-A0-A3-10)"、
    order-level ready/blocked_count、item-level status/reason/replaced_by/
    allow_retest。
    """
    def _item(dev, mac0, mac1, src, src_id, src_status, new_dev):
        identity_key = dev  # device-only：sn=""，identity_key 取 device_sn
        return {
            "sn": "",
            "device_sn": dev,
            "identity_key": identity_key,
            "claim_identity": (new_dev if reburn else identity_key),
            "mac0": mac0,
            "mac1": mac1,
            "status": "ready",
            "reason": None,
            "source_wo_no": src,
            "source_wo_id": src_id,
            "source_status": src_status,
            "identity_policy": "reburn" if reburn else "keep",
            "action": "reburn" if reburn else "retest",
            "new_device_sn": new_dev if reburn else "",
            "replaced_by": new_dev if reburn else None,
            "allow_retest": True,
        }

    items = [
        _item(DEV_A, "E0:A5:09:03:12:14", "E0:A5:09:03:13:14", "HQSN20261226001-ZB",
              "wo-prod-1", "passed", NEW_DEV_A),
        _item(DEV_B, "E0:A5:09:03:12:15", "E0:A5:09:03:13:15", "HQSN20261226002-ZB",
              "wo-prod-2", "failed", NEW_DEV_B),
    ]
    return {
        "order_type": "rework",
        "wo_no": "HQSN20261227001-RW",
        "wo_id": "wo-rw-se13-1",
        "test_code": code,
        "rework_of_test_code": PROD_CODE,
        "rework_of_test_code_source": "explicit",
        "product_model": "SE13(S64-A0-A3-10)",
        "product_line": "SE13",
        "allow_retest": True,
        "origin_wo_nos": ["HQSN20261226001-ZB", "HQSN20261226002-ZB"],
        "origin_wo_no": None,
        "inherited_from_wo_no": "HQSN20261226001-ZB",
        "sn_required": False,
        "mac_required": False,
        "sn_total": 2,
        "sn_count": 2,
        "sn_list": [DEV_A, DEV_B],
        "ready": True,
        "reason": None,
        "blocked_count": 0,
        "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
        "items": items,
    }


def rework_sm13_payload(code: str = RW_CODE, *, reburn: bool = False) -> dict:
    """SM13 返工单：清单给 SN0（模组标签），DEVICE_SN 从板端读。

    按 IDH 最终示例（17:00）：items[].identity_key = device_sn 优先否则 sn
    （SM13 清单 device_sn="" → identity_key=sn=SN0）；
    items[].claim_identity = reburn 时 new_device_sn 否则 identity_key。
    """
    def _item(sn0, src, src_status, new_dev):
        identity_key = sn0  # device_sn=""，identity_key 取 sn（SN0）
        return {
            "sn": sn0,
            "device_sn": "",
            "identity_key": identity_key,
            "claim_identity": (new_dev if reburn else identity_key),
            "mac0": "",
            "mac1": "",
            "status": "ready",
            "reason": None,
            "source_wo_no": src,
            "source_status": src_status,
            "identity_policy": "reburn" if reburn else "keep",
            "action": "reburn" if reburn else "retest",
            "new_device_sn": new_dev if reburn else "",
            "replaced_by": new_dev if reburn else None,
            "allow_retest": True,
        }

    items = [
        _item(SN0_A, "HQSN20261226001-ZB", "passed", NEW_DEV_SM_A),
        _item(SN0_B, "HQSN20261226002-ZB", "failed", NEW_DEV_SM_B),
    ]
    return {
        "order_type": "rework",
        "wo_no": "HQSN20261227002-RW",
        "wo_id": "wo-rw-sm13-1",
        "test_code": code,
        "rework_of_test_code": PROD_CODE,
        "rework_of_test_code_source": "explicit",
        "product_model": "SM13",
        "allow_retest": True,
        "origin_wo_nos": ["HQSN20261226001-ZB", "HQSN20261226002-ZB"],
        "origin_wo_no": None,
        "inherited_from_wo_no": "HQSN20261226001-ZB",
        "sn_required": True,
        "mac_required": False,
        "sn_total": 2,
        "sn_count": 2,
        "sn_list": [SN0_A, SN0_B],
        "ready": True,
        "reason": None,
        "blocked_count": 0,
        "test_items": [{"name": "chip_check"}, {"name": "eth_check"}],
        "items": items,
    }


def rework_pending_payload(code: str = RW_CODE) -> dict:
    """返工单未下发 SN：HTTP 200 + ready=false + reason=rework_sn_not_assigned。"""
    data = rework_se13_payload(code)
    data.update({
        "sn_total": 0,
        "sn_count": 0,
        "sn_list": [],
        "items": [],
        "ready": False,
        "reason": REWORK_SN_NOT_ASSIGNED,
        "blocked_count": 0,
    })
    return data


def fill_result_sample(device_sn: str = DEV_A, *, sn: str = "",
                      ref_sn: str = "", passed: bool = True,
                      test_id: str = "t-rework-1") -> dict:
    """接口循环/测试完成后交给 fill_results 的一条结果。"""
    return {
        "sn": sn,
        "device_sn": device_sn,
        "ref_sn": ref_sn or device_sn,
        "passed": passed,
        "result": {"test_id": test_id, "steps": []},
        "test_type": "interface",
    }


class FakeIdh:
    """可编程 mock IDH：按 (method, path 前缀) 返回响应并记录请求。"""

    def __init__(self, order_payload: Optional[dict] = None,
                 order_payloads: Optional[dict] = None):
        self.order_payload = order_payload
        self.order_payloads = dict(order_payloads or {})
        self.calls: list[dict] = []
        self.fill_response: dict = {
            "code": 0, "message": "ok",
            "data": {"updated": 1, "wo_id": "wo-rw-1",
                     "wo_no": "HQSN20261227001-RW"},
        }
        self.fill_error: Optional[Exception] = None

    def _order_for(self, path: str) -> dict:
        for key, payload in self.order_payloads.items():
            if key in path:
                return payload
        if self.order_payload is not None:
            return self.order_payload
        raise AssertionError(f"未配置 mock 工单响应: {path}")

    def request(self, cfg: dict, method: str, path: str,
                body: Optional[dict] = None) -> dict:
        self.calls.append({"method": method, "path": path,
                           "body": body, "cfg": cfg})
        if method == "GET" and "/public/test/" in path:
            return {"code": 0, "message": "success",
                    "data": self._order_for(path)}
        if method == "POST" and path.endswith(("/sn", "/aging")):
            if self.fill_error is not None:
                raise self.fill_error
            return self.fill_response
        raise AssertionError(f"未预期的 IDH 请求: {method} {path}")

    def fill_calls(self) -> list[dict]:
        return [c for c in self.calls
                if c["method"] == "POST" and c["path"].endswith(("/sn", "/aging"))]


def cfg_for(line: str = "SE13", code: str = RW_CODE,
            wo_no: str = "HQSN20261227001-RW") -> dict:
    return {
        "enabled": True, "base_url": "http://idh.mock", "wo_no": wo_no,
        "test_code": code, "auto_fill": True, "line": line,
        "timeout": 5, "idh_file_max_mb": 500,
        "rate_limit": {"max_requests": 1000, "window_seconds": 60,
                       "max_wait_seconds": 0},
    }


def install_fake_idh(monkeypatch, mocker, tmp_path, fake: FakeIdh,
                     line: str = "SE13", code: str = RW_CODE,
                     wo_no: str = "HQSN20261227001-RW") -> FakeIdh:
    """把 idh_service 隔离到 tmp 数据目录并注入 mock IDH。"""
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    try:
        mocker.patch.object(Config, "LOG_DIR", tmp_path)
    except Exception:
        pass
    monkeypatch.setattr(idh_service, "_load",
                        lambda: cfg_for(line, code, wo_no))
    monkeypatch.setattr(idh_service, "_request", fake.request)
    try:
        idh_service._reset_rate_limit()
    except Exception:
        pass
    return fake
