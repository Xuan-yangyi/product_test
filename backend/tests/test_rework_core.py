"""返工单 P1 后端核心单测（产测码/归一化/认领/回填/OEM 字段）。

归属：后端开发者（第 1 批）。共享 fixture 使用 backend/tests/rework_fixtures.py。
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from backend.config import Config
from backend.services import idh_service
from backend.services.production.oem_bin import build_oem_bin, parse_oem_bin
from backend.services.production.oem_text import line_fields
from backend.tests import rework_fixtures as fx

WO_SE13 = "HQSN20261227001-RW"
WO_SM13 = "HQSN20261227002-RW"
WO_PROD = "HQSN20261226001-ZB"


def _install(monkeypatch, mocker, tmp_path, payload, *, line="SE13",
             code=fx.RW_CODE, wo=WO_SE13, payloads=None):
    fake = fx.FakeIdh(order_payload=payload, order_payloads=payloads)
    fx.install_fake_idh(monkeypatch, mocker, tmp_path, fake,
                        line=line, code=code, wo_no=wo)
    return fake


# ---------------------------------------------------------------- 产测码
def test_normalize_test_code_boundaries_and_chars():
    # 边界语义：4/7/8/11/16/17/32 位都必须接受（^[0-9A-Z]{4,32}$）
    for n in (4, 7, 8, 11, 16, 17, 32):
        assert idh_service.normalize_test_code("A" * n) == "A" * n
    assert idh_service.normalize_test_code(fx.PROD_CODE) == fx.PROD_CODE
    assert idh_service.normalize_test_code(fx.RW_CODE) == fx.RW_CODE
    assert idh_service.normalize_test_code(fx.RW_CODE_16) == fx.RW_CODE_16
    assert idh_service.normalize_test_code(" aatekhp8rw1 ") == fx.RW_CODE
    assert idh_service.normalize_test_code("AATEKHP8-RW1") == fx.RW_CODE
    for bad in ("A" * 3, "A" * 33, "AATEKHP8_1", "AATEKHP8!"):
        with pytest.raises(ValueError):
            idh_service.normalize_test_code(bad)
    with pytest.raises(ValueError, match="4-32"):
        idh_service.normalize_test_code("A" * 3)


# ---------------------------------------------------------------- 归一化
def test_normalize_legacy_production_defaults(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path,
             fx.production_payload(order_type=None),
             line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    data = idh_service.fetch_work_order("", fx.PROD_CODE)
    assert data["order_type"] == "production"
    assert data["allow_retest"] is False
    assert data["origin_wo_nos"] == []
    assert data["rework_of_test_code"] == ""


def test_normalize_rework_se13_device_only(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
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
    assert it["new_device_sn"] == ""


def test_normalize_rework_sm13_uses_sn0(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
             line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    it = data["items"][0]
    assert it["sn"] == fx.SN0_A
    assert it["sn_from_device"] is False
    assert it["test_key"] == fx.SN0_A


def test_normalize_rework_reburn_keeps_new_device_sn(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["items"][0]["new_device_sn"] == fx.NEW_DEV_A
    assert data["items"][1]["new_device_sn"] == fx.NEW_DEV_B


# ---------------------------------------------------------------- 认领
def test_claim_rework_se13_and_passed_retest(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    ok, _ = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")
    assert ok is True
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.DEV_A, "t1") == "in_progress"
    idh_service.set_work_order_sn_claim(fx.RW_CODE, fx.DEV_A, "t1", "passed")
    ok, _ = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2",
        allow_retest=True)
    assert ok is True
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.DEV_A, "t2") == "in_progress"


def test_claim_rework_rejects_in_use_defective_and_unknown(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2",
        allow_retest=True) == (False, "in_use")
    idh_service.set_work_order_sn_claim(fx.RW_CODE, fx.DEV_A, "t1", "defective")
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2",
        allow_retest=True) == (False, "defective")
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", "HQDZTE0BFABBF9999",
        task_id="t1") == (False, "not_in_work_order")


def test_claim_rework_sm13_sn0_priority_and_device_fallback(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
             line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    ok, _ = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn="", sn0=fx.SN0_A,
        task_id="t1")
    assert ok is True
    # SM13 清单 device_sn 为空：identity_key=sn=SN0 → claim 键=SN0
    assert idh_service.get_work_order_sn_claim_status(
        fx.RW_CODE, fx.SN0_A, "t1") == "in_progress"

    payload = fx.rework_sm13_payload()
    payload["items"][0]["device_sn"] = fx.DEV_A
    # identity_key = device_sn 优先；手工改 device_sn 后同步 claim 字段
    payload["items"][0]["identity_key"] = fx.DEV_A
    payload["items"][0]["claim_identity"] = fx.DEV_A
    _install(monkeypatch, mocker, tmp_path, payload,
             line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    ok, _ = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn=fx.DEV_A,
        sn0="UNKNOWN-SN0", task_id="t2")
    assert ok is True


def test_claim_rework_cross_order_conflict(monkeypatch, mocker, tmp_path):
    code2 = "AATEKHP8RW2"
    p1 = fx.rework_se13_payload(code=fx.RW_CODE)
    p2 = fx.rework_se13_payload(code=code2)
    _install(monkeypatch, mocker, tmp_path, None,
             payloads={fx.RW_CODE: p1, code2: p2}, code=fx.RW_CODE)
    idh_service.fetch_work_order("", fx.RW_CODE)
    idh_service.fetch_work_order("", code2)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    ok, _ = idh_service.claim_rework_item(
        code2, WO_SE13, "SE13", fx.DEV_A, task_id="t2")
    assert ok is False


def test_claim_production_still_rejects_passed_by_default(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.production_payload(),
             line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    idh_service.fetch_work_order("", fx.PROD_CODE)
    assert idh_service.claim_work_order_sn_value(
        fx.PROD_CODE, WO_PROD, fx.DEV_A, "p1")[0] is True
    idh_service.set_work_order_sn_claim(fx.PROD_CODE, fx.DEV_A, "p1", "passed")
    assert idh_service.claim_work_order_sn_value(
        fx.PROD_CODE, WO_PROD, fx.DEV_A, "p2") == (False, "already_passed")


def test_claim_rework_new_device_sn_max_17_bytes(monkeypatch, mocker, tmp_path):
    """reburn 的 new_device_sn 边界：17 字节通过，18 字节拒绝（板端 read_oem.sh 只读 17）。"""
    payload = fx.rework_se13_payload(reburn=True)
    payload["items"][0]["new_device_sn"] = "HQDZTE0BFABBF0281"  # 17 字节
    payload["items"][1]["new_device_sn"] = "HQDZTE0BFABBF0282"  # 17 字节
    _install(monkeypatch, mocker, tmp_path, payload)
    idh_service.fetch_work_order("", fx.RW_CODE)
    assert len("HQDZTE0BFABBF0281") == 17
    ok, _ = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")
    assert ok is True

    payload = fx.rework_se13_payload(reburn=True)
    payload["items"][0]["new_device_sn"] = "HQDZTE0BFABBF0281T"  # 18 字节
    _install(monkeypatch, mocker, tmp_path, payload)
    idh_service.fetch_work_order("", fx.RW_CODE)
    ok, reason = idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t2")
    assert ok is False
    assert reason == "DEVICE_SN 最长 17 字节"


# ---------------------------------------------------------------- 回填 payload
def test_fill_rework_se13_omits_sn_with_device_and_ref_sn(monkeypatch, mocker, tmp_path):
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A,
                               test_id="t-s13-1")],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res["updated"] == 1
    calls = fake.fill_calls()
    assert len(calls) == 1
    item = calls[0]["body"]["results"][0]
    assert "sn" not in item
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.DEV_A
    assert item["passed"] is True


def test_fill_rework_se13_omits_sn_even_if_caller_passes_device_as_sn(
        monkeypatch, mocker, tmp_path):
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn=fx.DEV_A, ref_sn=fx.DEV_A,
                               test_id="t-s13-2")],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    item = fake.fill_calls()[0]["body"]["results"][0]
    assert "sn" not in item
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.DEV_A


def test_fill_rework_sm13_keeps_sn_device_ref(monkeypatch, mocker, tmp_path):
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
                    line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn=fx.SN0_A, ref_sn=fx.SN0_A,
                               test_id="t-sm-1")],
        wo_no=WO_SM13, test_code=fx.RW_CODE, test_type="interface")
    item = fake.fill_calls()[0]["body"]["results"][0]
    assert item["sn"] == fx.SN0_A
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.SN0_A


def test_fill_device_only_not_dropped_when_sn_empty(monkeypatch, mocker, tmp_path):
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    res = idh_service.fill_results(
        [{"device_sn": fx.DEV_B, "ref_sn": fx.DEV_B, "passed": False,
          "result": {"test_id": "t-s13-3"}}],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res["updated"] == 1
    assert fake.fill_calls()[0]["body"]["results"][0]["device_sn"] == fx.DEV_B


def test_fill_409_is_idempotent_success(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())

    def _conflict(cfg, method, path, body=None):
        raise idh_service.IdhHttpError("IDH 返回错误：已存在", status_code=409)

    monkeypatch.setattr(idh_service, "_request", _conflict)
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A)],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res.get("duplicate") is True
    assert res.get("updated") == 0


def test_fill_400_raises(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())

    def _bad(cfg, method, path, body=None):
        raise idh_service.IdhHttpError("IDH 返回错误：SN 不属于工单", status_code=400)

    monkeypatch.setattr(idh_service, "_request", _bad)
    with pytest.raises(idh_service.IdhHttpError):
        idh_service.fill_results(
            [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A)],
            wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")


def test_auto_fill_rework_se13_sends_device_sn_without_sn(monkeypatch, mocker, tmp_path):
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"device_sn": fx.DEV_A, "sn": "SN-BOARD",
                             "mac0": "e0a509031214", "mac1": "e0a509031314"}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t1", "status": "completed",
        "test_type": "se13_interface_test", "product_model": "SE13",
        "serial_number": fx.DEV_A,
        "params": {"wo_no": WO_SE13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_ip": "10.0.0.9"},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    res = idh_service.auto_fill_on_complete(task)
    assert res and res["updated"] == 1
    item = fake.fill_calls()[0]["body"]["results"][0]
    assert "sn" not in item
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.DEV_A


def test_auto_fill_failure_outbox_flush_keeps_device_and_ref_sn(
        monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SE13, "SE13", fx.DEV_A, task_id="t1")[0] is True
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"device_sn": fx.DEV_A}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    monkeypatch.setattr(idh_service, "_request", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("无法连接 IDH 平台：offline")))
    task = {
        "test_id": "t-outbox", "status": "completed",
        "test_type": "se13_interface_test", "product_model": "SE13",
        "serial_number": fx.DEV_A,
        "params": {"wo_no": WO_SE13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_ip": "10.0.0.9"},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    assert idh_service.auto_fill_on_complete(task) is None
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT payload_json FROM idh_outbox WHERE test_id=?",
            ("t-outbox",)).fetchone()
    finally:
        con.close()
    item = json.loads(row[0])
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.DEV_A

    captured = {}

    def fake_fill(results, wo_no="", test_code="", test_type=""):
        captured.update(results[0])
        return {"updated": 1}

    monkeypatch.setattr(idh_service, "fill_results", fake_fill)
    res = idh_service.flush_outbox(force=True)
    assert res["sent"] == 1, res
    assert captured.get("device_sn") == fx.DEV_A
    assert captured.get("ref_sn") == fx.DEV_A


# ---------------------------------------------------------------- OEM 字段
def test_line_fields_preserve_identity_sm13_keep_or_reburn():
    fields = line_fields(
        "SM13", "SN0-SHOULD-STAY-ON-BOARD", fx.NEW_DEV_SM_A,
        "e0a509031214", "e0a509031314", fx.PRODUCT_SM13,
        preserve_identity=True)
    parsed = parse_oem_bin(build_oem_bin(fields))
    assert parsed["SN"] == ""
    assert parsed["MAC0"] == "000000000000"
    assert parsed["MAC1"] == "000000000000"
    assert parsed["DEVICE_SN"] == fx.NEW_DEV_SM_A
    assert parsed["PRODUCT"] == "SM13"


def test_line_fields_default_sm13_unchanged():
    fields = line_fields(
        "SM13", "SN0", "DEV1", "e0a509031214", "e0a509031314",
        fx.PRODUCT_SM13)
    assert fields["SN"] == "SN0"
    assert fields["DEVICE_SN"] == "DEV1"
    assert fields["MAC0"] == "e0a509031214"
    assert fields["MAC1"] == "e0a509031314"


def test_line_fields_se13_preserve_target_device_sn():
    fields = line_fields(
        "SE13", "SN0", fx.NEW_DEV_A, "e0a509031214", "e0a509031314",
        fx.PRODUCT_SE13, preserve_identity=True)
    parsed = parse_oem_bin(build_oem_bin(fields))
    assert parsed["SN"] == ""
    assert parsed["MAC0"] == "000000000000"
    assert parsed["DEVICE_SN"] == fx.NEW_DEV_A
    assert parsed["PRODUCT"] == "SE13"


# ---------------------------------------------------------------- 第 2 批：items 状态透传 / ready / deduped
def test_canonical_items_passes_through_status_reason_replaced_by(monkeypatch, mocker, tmp_path):
    payload = fx.rework_se13_payload(reburn=True)
    _install(monkeypatch, mocker, tmp_path, payload)
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    it = data["items"][0]
    assert it["status"] == "ready"
    assert it["reason"] == ""
    assert it["replaced_by"] == fx.NEW_DEV_A
    assert it["identity_policy"] == "reburn"
    assert it["allow_retest"] is True


def test_normalize_ready_false_passthrough(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_pending_payload())
    data = idh_service.fetch_work_order("", fx.RW_CODE)
    assert data["order_type"] == "rework"
    assert data["ready"] is False
    assert data["reason"] == fx.REWORK_SN_NOT_ASSIGNED
    assert data["sn_total"] == 0
    assert data["items"] == []
    snap = idh_service.get_work_order_snapshot(fx.RW_CODE)
    assert snap.get("ready") is False
    assert snap.get("reason") == fx.REWORK_SN_NOT_ASSIGNED


def test_fill_returns_deduped_count(monkeypatch, mocker, tmp_path):
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    fake.fill_response = {"code": 0, "message": "ok",
                          "data": {"updated": 0, "deduped": 1}}
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A)],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res["deduped"] == 1
    assert res["updated"] == 0


def test_work_order_claim_items_carries_rework_fields(monkeypatch, mocker, tmp_path):
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    items = idh_service._work_order_claim_items(fx.RW_CODE, WO_SE13)
    assert items[0]["new_device_sn"] == fx.NEW_DEV_A
    assert items[0]["status"] == "ready"
    assert items[0]["replaced_by"] == fx.NEW_DEV_A


# ---------------------------------------------------------------- 跨返工单冲突（链式/跨线）与 keep 回填守卫
def test_cross_order_conflict_after_reburn_chain(monkeypatch, mocker, tmp_path):
    """A 单 reburn 新号落库后，B 单把该新号当旧号（keep 或再 reburn）也必须 in_use。"""
    c_a, c_b = "AATEKHP8RW1", "AATEKHP8RW3"
    p_a = fx.rework_se13_payload(code=c_a, reburn=True)
    p_a["sn_list"] = [fx.DEV_A]
    p_b = fx.rework_se13_payload(code=c_b, reburn=False)
    p_b["items"][0]["device_sn"] = fx.NEW_DEV_A
    p_b["items"][0]["identity_key"] = fx.NEW_DEV_A
    p_b["items"][0]["claim_identity"] = fx.NEW_DEV_A
    p_b["sn_list"] = [fx.NEW_DEV_A]
    _install(monkeypatch, mocker, tmp_path, None,
             payloads={c_a: p_a, c_b: p_b}, code=c_a)
    idh_service.fetch_work_order("", c_a)
    idh_service.fetch_work_order("", c_b)
    assert idh_service.claim_rework_item(
        c_a, WO_SE13, "SE13", fx.DEV_A, task_id="ta")[0] is True
    assert idh_service.claim_rework_item(
        c_b, WO_SE13, "SE13", fx.NEW_DEV_A, task_id="tb") == (False, "in_use")


def test_cross_order_conflict_sm13_reburn_then_keep(monkeypatch, mocker, tmp_path):
    """SM13：A 单 reburn 后同 SN0 的 B 单 keep / reburn 都必须 in_use。"""
    c_a, c_b = "AATEKHP8RW1", "AATEKHP8RW2"
    p_a = fx.rework_sm13_payload(code=c_a, reburn=True)
    p_b = fx.rework_sm13_payload(code=c_b, reburn=False)
    _install(monkeypatch, mocker, tmp_path, None,
             payloads={c_a: p_a, c_b: p_b},
             line="SM13", code=c_a, wo=WO_SM13)
    idh_service.fetch_work_order("", c_a)
    idh_service.fetch_work_order("", c_b)
    assert idh_service.claim_rework_item(
        c_a, WO_SM13, "SM13", device_sn=fx.SN0_A, sn0=fx.SN0_A,
        task_id="ta")[0] is True
    assert idh_service.claim_rework_item(
        c_b, WO_SM13, "SM13", device_sn=fx.SN0_A, sn0=fx.SN0_A,
        task_id="tb") == (False, "in_use")


def test_keep_auto_fill_allowed_by_claim_key_when_ref_sn_missing(
        monkeypatch, mocker, tmp_path):
    """keep：板端 DEVICE_SN != SN0 且无 ref_sn 时，params.claim_key 命中本单 claim 即放行。"""
    board_dev = "HQDZTM0BFABBG0038"
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
                    line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    assert idh_service.claim_rework_item(
        fx.RW_CODE, WO_SM13, "SM13", device_sn=board_dev,
        sn0=fx.SN0_A, task_id="t-keep")[0] is True
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"sn": fx.SN0_A, "device_sn": board_dev}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t-keep", "status": "completed",
        "test_type": "sm13_interface_test", "product_model": "SM13",
        "serial_number": board_dev, "device_ip": "10.0.0.10",
        "params": {"wo_no": WO_SM13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_sn": board_dev,
                   "claim_key": fx.SN0_A},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    res = idh_service.auto_fill_on_complete(task)
    assert res and res["updated"] == 1
    item = fake.fill_calls()[0]["body"]["results"][0]
    assert item["sn"] == fx.SN0_A
    assert item["device_sn"] == board_dev
    # 未带 ref_sn 时 fill_results 回退 ref_sn=sn（接口循环实际总会带 ref_sn）
    assert item["ref_sn"] == board_dev


def test_keep_auto_fill_still_skips_foreign_claim_key(monkeypatch, mocker, tmp_path):
    """claim_key 不在本工单 claim/清单中时仍跳过，避免无关 SN 误回填。"""
    board_dev = "HQDZTM0BFABBG0038"
    _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(),
             line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    mocker.patch.object(idh_service, "upload_device_identity", return_value={
        "ok": True, "item": {"sn": fx.SN0_A, "device_sn": board_dev}})
    mocker.patch.object(idh_service, "upload_test_log", return_value="")
    task = {
        "test_id": "t-foreign", "status": "completed",
        "test_type": "sm13_interface_test", "product_model": "SM13",
        "serial_number": board_dev, "device_ip": "10.0.0.10",
        "params": {"wo_no": WO_SM13, "test_code": fx.RW_CODE,
                   "source": "interface_loop", "device_sn": board_dev,
                   "claim_key": "NOT-IN-ORDER-9999"},
        "steps": [{"step_name": "chip_check", "result": "pass"}],
    }
    assert idh_service.auto_fill_on_complete(task) is None


# ---------------------------------------------------------------- B1：工单历史查看 reburn 结果
def _ensure_web_records(tmp_path):
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS web_test_records(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                test_id TEXT, test_type TEXT, serial_number TEXT,
                status TEXT, passed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
                skipped INTEGER DEFAULT 0, duration_seconds REAL DEFAULT 0,
                created_at TEXT, finished_at TEXT, params TEXT DEFAULT '{}',
                test_code TEXT DEFAULT ''
            )
        """)
        con.commit()
    finally:
        con.close()


def _insert_web_record(tmp_path, *, test_id, serial_number, test_code,
                       params="{}", test_type="sm13_interface_test",
                       status="completed"):
    _ensure_web_records(tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        con.execute(
            "INSERT INTO web_test_records(test_id,test_type,serial_number,status,"
            "passed,failed,skipped,duration_seconds,created_at,finished_at,params,test_code) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (test_id, test_type, serial_number, status, 1, 0, 0, 12.5,
             "2026-12-27T12:00:00", "2026-12-27T12:00:12", params, test_code))
        con.commit()
    finally:
        con.close()


def test_detail_rework_se13_reburn_finds_result_by_new_device_sn(
        monkeypatch, mocker, tmp_path):
    """B1：SE13 reburn（旧号 DEV_A → 新号 NEW_DEV_A）历史查看能查到接口结果。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-s13-rb", serial_number=fx.NEW_DEV_A,
                       test_code=fx.RW_CODE,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": fx.DEV_A,
                                          "device_sn": fx.NEW_DEV_A}))
    detail = idh_service.get_work_order_detail(fx.RW_CODE)
    item = detail["items"][0]
    assert item["test_key"] == fx.DEV_A
    assert item["new_device_sn"] == fx.NEW_DEV_A
    assert item["claim_identity"] == fx.NEW_DEV_A
    assert item["interface"] and item["interface"]["test_id"] == "t-s13-rb"
    assert item["interface"]["state"] == "PASS"
    # 既有字段语义不变
    assert item["key"] == fx.DEV_A
    assert item["device_sn"] == fx.DEV_A


def test_detail_rework_se13_legacy_fill_history_empty_sn_still_found(
        monkeypatch, mocker, tmp_path):
    """旧 fill_history 记录 sn 为空：按 result_json 的 device_sn/ref_sn 兜底。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    con = idh_service._results_db()
    try:
        idh_service._ensure_fill_history(con)
        con.execute(
            "INSERT INTO idh_fill_history(test_code,wo_no,sn,passed,fail_items,"
            "test_type,result_json,filled_at) VALUES(?,?,?,?,?,?,?,?)",
            (fx.RW_CODE, WO_SE13, "", 1, "[]", "interface",
             json.dumps({"device_sn": fx.NEW_DEV_A, "ref_sn": fx.DEV_A}),
             "2026-12-27T12:01:00"))
        con.commit()
    finally:
        con.close()
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["interface"] and item["interface"]["source"] == "idh_fill"
    assert item["interface"]["state"] == "PASS"


def test_detail_rework_sm13_reburn_finds_result_by_new_device_sn(
        monkeypatch, mocker, tmp_path):
    """B1：SM13 reburn（SN0/旧号 → 新号）历史查看能查到接口结果。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(reburn=True),
             line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-sm13-rb",
                       serial_number=fx.NEW_DEV_SM_A, test_code=fx.RW_CODE,
                       params=json.dumps({"ref_sn": fx.SN0_A,
                                          "device_sn": fx.NEW_DEV_SM_A}))
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["test_key"] == fx.SN0_A
    assert item["new_device_sn"] == fx.NEW_DEV_SM_A
    assert item["interface"] and item["interface"]["test_id"] == "t-sm13-rb"


def test_detail_keep_does_not_see_other_order_reburn_result(
        monkeypatch, mocker, tmp_path):
    """keep 单不能串到另一张返工单的 reburn 记录（即使旧号/ref_sn 相同）。"""
    keep_code = "AATEKHP8RW3"
    p_keep = fx.rework_se13_payload(code=keep_code, reburn=False)
    p_rb = fx.rework_se13_payload(code=fx.RW_CODE, reburn=True)
    _install(monkeypatch, mocker, tmp_path, None,
             payloads={keep_code: p_keep, fx.RW_CODE: p_rb}, code=keep_code)
    idh_service.fetch_work_order("", keep_code)
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-rb", serial_number=fx.NEW_DEV_A,
                       test_code=fx.RW_CODE,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": fx.DEV_A}))
    item = idh_service.get_work_order_detail(keep_code)["items"][0]
    assert item["test_key"] == fx.DEV_A
    assert item["interface"] is None


def test_detail_unknown_sn_still_not_found(monkeypatch, mocker, tmp_path):
    """未知号/无测试记录仍返回空接口结果（不改既有语义）。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-other", serial_number="UNKNOWN-SN-999",
                       test_code=fx.RW_CODE,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": "UNKNOWN-OLD-999"}))
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["interface"] is None


def test_detail_production_no_rework_fallback(monkeypatch, mocker, tmp_path):
    """生产单不启用 reburn 候选键/ref_sn 回退，行为保持原样。"""
    _install(monkeypatch, mocker, tmp_path, fx.production_payload(),
             line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    idh_service.fetch_work_order("", fx.PROD_CODE)
    _insert_web_record(tmp_path, test_id="t-prod", serial_number=fx.DEV_A,
                       test_code=fx.PROD_CODE,
                       test_type="se13_interface_test")
    _insert_web_record(tmp_path, test_id="t-prod-ref", serial_number="OTHER-DEV",
                       test_code=fx.PROD_CODE,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": fx.DEV_A}))
    item = idh_service.get_work_order_detail(fx.PROD_CODE)["items"][0]
    assert item["interface"] and item["interface"]["test_id"] == "t-prod"
    assert item["new_device_sn"] == ""
    assert item["claim_identity"] == ""


def test_save_fill_history_falls_back_to_ref_sn_when_sn_omitted(
        monkeypatch, mocker, tmp_path):
    """_save_fill_history：SE13 返工省略 sn 时用 ref_sn/device_sn 落库（新记录）。"""
    fake = _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload())
    idh_service.fetch_work_order("", fx.RW_CODE)
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A,
                               test_id="t-fh-1")],
        wo_no=WO_SE13, test_code=fx.RW_CODE, test_type="interface")
    assert res["updated"] == 1
    # 回填 payload 不变：SE13 仍不带 sn 键
    item = fake.fill_calls()[0]["body"]["results"][0]
    assert "sn" not in item
    assert item["device_sn"] == fx.DEV_A
    assert item["ref_sn"] == fx.DEV_A
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT sn FROM idh_fill_history WHERE test_code=? ORDER BY id DESC LIMIT 1",
            (fx.RW_CODE,)).fetchone()
    finally:
        con.close()
    assert row and row[0] == fx.DEV_A


# ---------------------------------------------------------------- B1 复核回归（旧号遮蔽 / 跨单 / aging）
def test_reburn_detail_prefers_reburn_record_when_old_device_has_history(
        monkeypatch, mocker, tmp_path):
    """旧号有历史记录时，reburn 单应显示本次 reburn 新号结果而非旧号记录。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-old-prod", serial_number=fx.DEV_A,
                       test_code=fx.PROD_CODE, test_type="se13_interface_test")
    _insert_web_record(tmp_path, test_id="t-new-reburn",
                       serial_number=fx.NEW_DEV_A, test_code=fx.RW_CODE,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": fx.DEV_A,
                                          "device_sn": fx.NEW_DEV_A}))
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["interface"] and item["interface"]["test_id"] == "t-new-reburn"


def test_rw2_reburn_detail_does_not_show_rw1_keep_record(
        monkeypatch, mocker, tmp_path):
    """RW1 keep 与 RW2 reburn 同旧号：RW2 不串到 RW1 的记录。"""
    c1, c2 = "AATEKHP8RW1", "AATEKHP8RW2"
    p1 = fx.rework_se13_payload(code=c1, reburn=False)
    p2 = fx.rework_se13_payload(code=c2, reburn=True)
    _install(monkeypatch, mocker, tmp_path, None,
             payloads={c1: p1, c2: p2}, code=c2)
    idh_service.fetch_work_order("", c1)
    idh_service.fetch_work_order("", c2)
    _insert_web_record(tmp_path, test_id="t-rw1-keep", serial_number=fx.DEV_A,
                       test_code=c1, test_type="se13_interface_test")
    _insert_web_record(tmp_path, test_id="t-rw2-reburn",
                       serial_number=fx.NEW_DEV_A, test_code=c2,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": fx.DEV_A,
                                          "device_sn": fx.NEW_DEV_A}))
    item2 = idh_service.get_work_order_detail(c2)["items"][0]
    assert item2["interface"] and item2["interface"]["test_id"] == "t-rw2-reburn"


def test_reburn_aging_detail_prefers_new_device_record(
        monkeypatch, mocker, tmp_path):
    """aging 同样：旧号有历史老化记录时，reburn 单显示新号老化结果。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-old-aging", serial_number=fx.DEV_A,
                       test_code=fx.PROD_CODE, test_type="se13_aging_test")
    _insert_web_record(tmp_path, test_id="t-new-aging",
                       serial_number=fx.NEW_DEV_A, test_code=fx.RW_CODE,
                       test_type="se13_aging_test",
                       params=json.dumps({"ref_sn": fx.DEV_A,
                                          "device_sn": fx.NEW_DEV_A}))
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["aging"] and item["aging"]["test_id"] == "t-new-aging"


def test_reburn_detail_sm13_old_device_has_history(monkeypatch, mocker, tmp_path):
    """SM13 reburn：旧号(SN0)已有生产记录时，显示本次 reburn 新号结果。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_sm13_payload(reburn=True),
             line="SM13", code=fx.RW_CODE, wo=WO_SM13)
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-old-sm13", serial_number=fx.SN0_A,
                       test_code=fx.PROD_CODE, test_type="sm13_interface_test")
    _insert_web_record(tmp_path, test_id="t-new-sm13",
                       serial_number=fx.NEW_DEV_SM_A, test_code=fx.RW_CODE,
                       test_type="sm13_interface_test",
                       params=json.dumps({"ref_sn": fx.SN0_A,
                                          "device_sn": fx.NEW_DEV_SM_A}))
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["interface"] and item["interface"]["test_id"] == "t-new-sm13"


def test_reburn_old_test_key_fallback_is_scoped_to_order(monkeypatch, mocker, tmp_path):
    """返工单无新号记录时，旧号回退只认 test_code=本单，不串到生产/其它返工单。"""
    _install(monkeypatch, mocker, tmp_path, fx.rework_se13_payload(reburn=True))
    idh_service.fetch_work_order("", fx.RW_CODE)
    _insert_web_record(tmp_path, test_id="t-prod", serial_number=fx.DEV_A,
                       test_code=fx.PROD_CODE, test_type="se13_interface_test")
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["interface"] is None
    # 本单旧号记录（keep/同单重测）仍可回退查到
    _insert_web_record(tmp_path, test_id="t-same-order", serial_number=fx.DEV_A,
                       test_code=fx.RW_CODE, test_type="se13_interface_test")
    item = idh_service.get_work_order_detail(fx.RW_CODE)["items"][0]
    assert item["interface"] and item["interface"]["test_id"] == "t-same-order"


def test_production_identity_key_does_not_enable_rework_fallback(
        monkeypatch, mocker, tmp_path):
    """生产单即使带 identity_key 字段也不启用返工回退（仅 order_type=rework）。"""
    payload = fx.production_payload()
    payload["items"][0]["identity_key"] = fx.DEV_A
    _install(monkeypatch, mocker, tmp_path, payload,
             line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    idh_service.fetch_work_order("", fx.PROD_CODE)
    _insert_web_record(tmp_path, test_id="t-prod-ref", serial_number="OTHER-DEV",
                       test_code=fx.PROD_CODE,
                       test_type="se13_interface_test",
                       params=json.dumps({"ref_sn": fx.DEV_A}))
    item = idh_service.get_work_order_detail(fx.PROD_CODE)["items"][0]
    assert item["interface"] is None


def test_save_fill_history_production_keeps_original_sn(monkeypatch, mocker, tmp_path):
    """_save_fill_history：生产单 sn 缺失时保持原口径（不兜底 ref_sn/device_sn）。"""
    fake = _install(monkeypatch, mocker, tmp_path, fx.production_payload(),
                    line="SE13", code=fx.PROD_CODE, wo=WO_PROD)
    idh_service.fetch_work_order("", fx.PROD_CODE)
    res = idh_service.fill_results(
        [fx.fill_result_sample(fx.DEV_A, sn="", ref_sn=fx.DEV_A,
                               test_id="t-fh-prod")],
        wo_no=WO_PROD, test_code=fx.PROD_CODE, test_type="interface")
    assert res["updated"] == 1
    con = sqlite3.connect(str(tmp_path / "results.db"))
    try:
        row = con.execute(
            "SELECT sn FROM idh_fill_history WHERE test_code=? ORDER BY id DESC LIMIT 1",
            (fx.PROD_CODE,)).fetchone()
    finally:
        con.close()
    assert row and row[0] == ""
