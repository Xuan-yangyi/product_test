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
@pytest.fixture(autouse=True)
def _rework_switch_enabled(monkeypatch):
    """返工开关发布默认关闭；本模块建任务用例显式开启，关闭用例自行覆盖。"""
    monkeypatch.setattr(api, "rework_enabled", lambda: True)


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
        identity_policy="keep", flash_policy="no_flash",
        test_options={"chip_type_check": True}, dry_run=True))
    plan = res["data"]["items"][0]
    assert plan["order_type"] == "rework"
    assert plan["identity_policy"] == "keep"
    assert plan["flash_policy"] == "no_flash"


def test_create_batch_rework_rejected_when_switch_off(monkeypatch):
    """rework.enabled=false（默认）时返工单建任务 400，生产单不受影响。"""
    _patch_api(monkeypatch, {
        "order_type": "rework", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "SN0-1",
                   "new_device_sn": "NEW-1"}],
        "test_options": {}, "oem_config": {},
    })
    monkeypatch.setattr(api, "rework_enabled", lambda: False)
    with pytest.raises(HTTPException) as exc:
        api.create_batch(api.InterfaceLoopBatchReq(
            station_nos=[1], test_code="AATEKHP8RW1",
            test_type="se13_interface_test", product_model="SE13",
            identity_policy="keep", flash_policy="no_flash", dry_run=True))
    assert exc.value.status_code == 400
    assert "rework.enabled" in str(exc.value.detail)

    # 生产单不查返工开关
    _patch_api(monkeypatch, {
        "order_type": "production", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "SN0-1"}],
        "test_options": {}, "oem_config": {},
    })
    res = api.create_batch(api.InterfaceLoopBatchReq(
        station_nos=[1], test_code="AATEKHP8", test_type="se13_interface_test",
        product_model="SE13", dry_run=True))
    assert res["data"]["items"][0]["order_type"] == "production"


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


def test_create_batch_reburn_new_device_sn_17_ok_18_rejected(monkeypatch):
    """new_device_sn 边界：17 字节通过，18 字节 400（板端 read_oem.sh 只读 17）。"""
    _patch_api(monkeypatch, {
        "order_type": "rework", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "",
                   "new_device_sn": "HQDZTE0BFABBF0281"}],
        "test_options": {}, "oem_config": {},
    })
    res = api.create_batch(api.InterfaceLoopBatchReq(
        station_nos=[1], test_code="AATEKHP8RW1",
        test_type="se13_interface_test", product_model="SE13",
        identity_policy="reburn", flash_policy="no_flash",
        test_options={"chip_type_check": True}, dry_run=True))
    assert res["data"]["items"][0]["identity_policy"] == "reburn"

    _patch_api(monkeypatch, {
        "order_type": "rework", "ready": True,
        "items": [{"device_sn": "DEV-1", "sn": "",
                   "new_device_sn": "HQDZTE0BFABBF0281T"}],
        "test_options": {}, "oem_config": {},
    })
    with pytest.raises(HTTPException) as exc:
        api.create_batch(api.InterfaceLoopBatchReq(
            station_nos=[1], test_code="AATEKHP8RW1",
            test_type="se13_interface_test", product_model="SE13",
            identity_policy="reburn", flash_policy="no_flash", dry_run=True))
    assert exc.value.status_code == 400
    assert "17" in str(exc.value.detail)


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


# ---------------------------------------------------------------- 第 3 批：reburn / relabel / 版本预检
def _run_task(**cfg):
    """构造可直接跑 _run 的最小 InterfaceLoopTask（全部 IO 走 mock）。"""
    import threading
    t = InterfaceLoopTask.__new__(InterfaceLoopTask)
    t.task_id = "t-rework-run"
    t.cfg = {
        "station_ip": "10.0.0.9", "test_type": "sm13_interface_test",
        "product_model": "SM13", "test_code": "AATEKHP8RW1",
        "wo_no": "WO-RW", "max_cycles": 0, "current_cycle": 0,
        "status": "running", "current_step": "starting",
        "order_type": "rework", "identity_policy": "keep",
        "flash_policy": "no_flash", "allow_retest": True,
        "test_options": {}, "profile": "",
    }
    t.cfg.update(cfg)
    t._stop = threading.Event()
    t._pause = threading.Event()
    t._resume = threading.Event()
    t._resume.set()
    t._stop_requested = False
    t._thread = None
    t._burned_sn = ""
    t._oem_transfer_seen = False
    t._oem_transfer_active = False
    t._current_test_id = ""
    t._tftp_op_lock = threading.RLock()
    t._tftp_allow_ident = None
    t.logs = []
    t.updates = []
    t._log = lambda msg: t.logs.append(msg)
    t._update = lambda **kw: (t.cfg.update(kw), t.updates.append(kw))
    t._wait_if_paused = lambda: True
    t.refresh_station_config = lambda: False
    t._lease_heartbeat_round = lambda: True
    t._release_tftp = lambda: None
    t._play_prompt = lambda ok, fails: None
    t._upload_identity_async = lambda: None
    t._wait_for_ssh_down = lambda: False
    t._wait_for_ssh_up = lambda: False
    t._check_device = lambda ds, item=None: {"sn0": "SN0", "sn1": ds}
    t._version_precheck_warning = lambda: ""
    t._wait_test = lambda tid: (True, [], "")
    return t


def test_create_batch_sm13_reburn_no_flash_allowed(monkeypatch):
    _patch_api(monkeypatch, {
        "order_type": "rework", "ready": True,
        "items": [{"sn": "SN0-1", "device_sn": "", "new_device_sn": "NEW-1"}],
        "test_options": {}, "oem_config": {},
    })
    res = api.create_batch(api.InterfaceLoopBatchReq(
        station_nos=[1], test_code="AATEKHP8RW1",
        test_type="sm13_interface_test", product_model="SM13",
        identity_policy="reburn", flash_policy="no_flash",
        test_options={"chip_type_check": True}, dry_run=True))
    plan = res["data"]["items"][0]
    assert plan["identity_policy"] == "reburn"
    assert plan["flash_policy"] == "no_flash"


def test_sm13_reburn_no_flash_boot1_patch_instead_of_flash(monkeypatch):
    t = _run_task(identity_policy="reburn")
    t._claim_item = lambda: {
        "device_sn": "NEW-DEV-1", "sn": "SN0-1", "mac0": "", "mac1": "",
        "claim_key": "SN0-1", "ref_device_sn": "SN0-1",
        "new_device_sn": "NEW-DEV-1",
    }
    t._write_oem_item = lambda item: None
    t._burn_device_sn_on_board = lambda item: (_ for _ in ()).throw(
        AssertionError("SM13 不应走 SE13 burn"))
    patched = []

    def _patch(item):
        patched.append(item["device_sn"])
        return {"ok": True, "message": "boot1 ok"}

    t._boot1_patch_device_sn = _patch
    t._version_precheck_warning = lambda: ""
    t._start_test = lambda ds: "T1"
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)
    monkeypatch.setattr("backend.services.interface_loop._db",
                        lambda: _FakeDb())

    t._run()

    assert patched == ["NEW-DEV-1"]
    assert t.cfg["last_result"] == "pass"
    # SM13 标签是 SN0，换 DEVICE_SN 不需要重贴
    assert t.cfg.get("relabel_required", 0) == 0
    assert "请重贴标签" not in str(t.cfg.get("message"))
    assert not any("请重贴标签" in x for x in t.logs)


def test_sm13_keep_no_flash_skips_oem_and_burn(monkeypatch):
    t = _run_task(identity_policy="keep")
    t._claim_item = lambda: {
        "device_sn": "DEV-1", "sn": "SN0-1", "mac0": "", "mac1": "",
        "claim_key": "SN0-1", "ref_device_sn": "SN0-1",
    }
    t._write_oem_item = lambda item: (_ for _ in ()).throw(
        AssertionError("no_flash 不应生成 OEM"))
    t._boot1_patch_device_sn = lambda item: (_ for _ in ()).throw(
        AssertionError("keep 不应写 boot1"))
    t._burn_device_sn_on_board = lambda item: (_ for _ in ()).throw(
        AssertionError("keep 不应烧 DEVICE_SN"))
    t._start_test = lambda ds: "T1"
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)
    monkeypatch.setattr("backend.services.interface_loop._db",
                        lambda: _FakeDb())

    t._run()

    assert t.cfg["last_result"] == "pass"
    assert not t.cfg.get("relabel_required")
    assert "请重贴标签" not in str(t.cfg.get("message"))


def test_se13_reburn_flash_burn_failure_marks_claim_and_stops(monkeypatch):
    t = _run_task(test_type="se13_interface_test", product_model="SE13",
                  flash_policy="flash", identity_policy="reburn")
    t._claim_item = lambda: {
        "device_sn": "NEW-DEV-SE13", "sn": "", "mac0": "", "mac1": "",
        "claim_key": "OLD-DEV-SE13", "ref_device_sn": "OLD-DEV-SE13",
    }
    t._write_oem_item = lambda item: None
    t._burn_device_sn_on_board = lambda item: {"ok": False, "code": "burn_failed",
                                                "message": "SSH 失败"}
    claims = []
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda code, ds, tid, status: claims.append((code, ds, tid, status)))

    t._run()

    assert t.cfg["status"] == "stopped"
    assert t.cfg["current_step"] == "oem_failed"
    assert t.cfg["last_result"] == "fail"
    assert claims and claims[0][1] == "OLD-DEV-SE13"
    assert claims[0][3] == "failed"


def test_boot1_patch_failure_stops_task(monkeypatch):
    t = _run_task(identity_policy="reburn")
    t._claim_item = lambda: {
        "device_sn": "NEW-DEV-1", "sn": "SN0-1", "mac0": "", "mac1": "",
        "claim_key": "SN0-1", "ref_device_sn": "SN0-1",
    }
    t._write_oem_item = lambda item: None
    t._boot1_patch_device_sn = lambda item: {"ok": False, "code": "boot1_patch_failed",
                                             "message": "回读不一致"}
    t._start_test = lambda ds: (_ for _ in ()).throw(
        AssertionError("boot1 失败不应进入测试"))
    claims = []
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda code, ds, tid, status: claims.append((ds, status)))

    t._run()

    assert t.cfg["status"] == "stopped"
    assert t.cfg["last_result"] == "fail"
    assert "boot1 写入 DEVICE_SN 失败" in str(t.cfg.get("message"))
    assert claims and claims[0] == ("SN0-1", "failed")


def test_version_precheck_warning_sets_message_without_blocking(monkeypatch):
    t = _run_task(identity_policy="keep")
    t._claim_item = lambda: {
        "device_sn": "DEV-1", "sn": "SN0-1", "mac0": "", "mac1": "",
        "claim_key": "SN0-1", "ref_device_sn": "SN0-1",
    }
    t._write_oem_item = lambda item: None
    t._version_precheck_warning = lambda: "固件版本告警: uboot 期望 A，实际 B"
    started = []
    t._start_test = lambda ds: started.append(ds) or "T1"
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)
    monkeypatch.setattr("backend.services.interface_loop._db",
                        lambda: _FakeDb())

    t._run()

    assert started == ["DEV-1"]
    assert "固件版本告警" in str(t.cfg.get("version_warning"))
    assert t.cfg["last_result"] == "pass"


def test_version_precheck_compares_bm_version(monkeypatch, tmp_path):
    from backend.services import firmware_version as fwv
    t = _run_task(identity_policy="keep")
    manifest = tmp_path / "fw_version.json"
    manifest.write_text('{"uboot":"2021.10-00202-gfdef2aaa21",'
                        '"kernel":"5.10.4-f731ca791-sophon-custom-00646-gf731ca791732"}',
                        encoding="utf-8")
    text = ("U-Boot 2021.10-00202-gdeadbeef (Dec 24 2026) cvitek_sophgo\n"
            "KernelVersion : Linux sophon 5.10.4-f731ca791-sophon-custom-00646-gf731ca791732 #1 SMP\n")
    class _Flow:
        def _ssh_cmd(self, ip, cmd):
            return text
    monkeypatch.setattr("backend.services.production.flow_manager.get_flow_manager",
                        lambda: _Flow())
    monkeypatch.setattr(fwv, "find_manifest", lambda line, params=None: manifest)

    warn = InterfaceLoopTask._version_precheck_warning(t)

    assert "固件版本告警" in warn
    assert "uboot" in warn


def test_claim_item_rework_sm13_uses_claim_identity(monkeypatch):
    class FakeOem:
        def read_device_oem(self, ip, timeout=5, require_fields=False):
            return {"sn0": "SN0-1", "sn1": "DEV-1"}

    monkeypatch.setattr("backend.services.oem_service.get_oem_service",
                        lambda: FakeOem())
    calls = {}

    def fake_claim(code, wo, line, ds, sn0="", task_id="", allow_retest=True):
        calls.update(ds=ds, sn0=sn0, line=line)
        return True, "claimed"

    monkeypatch.setattr(idh_service, "claim_rework_item", fake_claim)
    monkeypatch.setattr(idh_service, "_work_order_claim_items", lambda code, wo: [{
        "device_sn": "", "sn": "SN0-1", "mac0": "", "mac1": "",
        "new_device_sn": "NEW-DEV-1",
    }])
    t = _task(order_type="rework", identity_policy="reburn",
              flash_policy="no_flash", test_code="AATEKHP8RW1",
              wo_no="WO-RW", station_ip="10.0.0.9",
              test_type="sm13_interface_test", product_model="SM13",
              allow_retest=True)

    item = t._claim_item()

    assert calls["line"] == "SM13"
    assert calls["sn0"] == "SN0-1"
    assert item["claim_key"] == "NEW-DEV-1"
    assert item["ref_device_sn"] == "SN0-1"
    assert item["device_sn"] == "NEW-DEV-1"


class _FakeDb:
    """_run 写 interface_loop_runs 的最小连接替身。"""

    def execute(self, *a, **k):
        return self

    def commit(self):
        pass

    def close(self):
        pass


# ---------------------------------------------------------------- relabel 置位时机
def test_reburn_boot1_patch_success_then_test_fail_keeps_relabel(monkeypatch):
    """SE13 reburn：烧号成功即置 relabel_required=1，测试失败也不清零。"""
    t = _run_task(identity_policy="reburn",
                  test_type="se13_interface_test", product_model="SE13")
    t._claim_item = lambda: {
        "device_sn": "NEW-DEV-1", "sn": "SN0-1", "mac0": "", "mac1": "",
        "claim_key": "SN0-1", "ref_device_sn": "SN0-1",
    }
    t._write_oem_item = lambda item: None
    t._burn_device_sn_on_board = lambda item: {
        "ok": True, "skipped": False, "message": "burned"}
    t._start_test = lambda ds: "T1"
    t._wait_test = lambda tid: (False, ["USB检查: fail"], "err")
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)
    monkeypatch.setattr("backend.services.interface_loop._db",
                        lambda: _FakeDb())

    t._run()

    assert t.cfg["last_result"] == "fail"
    assert t.cfg["status"] == "paused"
    assert t.cfg["current_step"] == "waiting_retry"
    assert t.cfg["relabel_required"] == 1
    # 写号成功那一刻就已置位，早于测试结果
    first_relabel = next(i for i, u in enumerate(t.updates)
                         if u.get("relabel_required") == 1)
    fail_idx = next(i for i, u in enumerate(t.updates)
                    if u.get("last_result") == "fail")
    assert first_relabel < fail_idx
    assert "请重贴标签" in str(t.cfg.get("message"))


def test_reburn_se13_burn_success_then_stop_keeps_relabel(monkeypatch):
    """SE13 reburn：SSH 烧写成功后立即置 relabel_required=1，任务停止仍保留。"""
    t = _run_task(test_type="se13_interface_test", product_model="SE13",
                  flash_policy="flash", identity_policy="reburn")
    t._claim_item = lambda: {
        "device_sn": "NEW-DEV-SE13", "sn": "", "mac0": "", "mac1": "",
        "claim_key": "OLD-DEV-SE13", "ref_device_sn": "OLD-DEV-SE13",
    }
    t._write_oem_item = lambda item: None
    t._burn_device_sn_on_board = lambda item: {
        "ok": True, "skipped": False, "message": "已写入 DEVICE_SN=NEW-DEV-SE13"}
    t._check_device = lambda ds, item=None: (_ for _ in ()).throw(
        RuntimeError("设备不可用"))
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)

    t._run()

    assert t.cfg["status"] == "paused"
    assert t.cfg["relabel_required"] == 1
    assert "NEW-DEV-SE13" in str(t.cfg.get("message"))
    assert "请重贴标签" in str(t.cfg.get("message"))


def test_reburn_se13_burn_skipped_does_not_set_relabel(monkeypatch):
    """SE13 reburn 但板端已是新号（skipped）：不置 relabel_required。"""
    t = _run_task(test_type="se13_interface_test", product_model="SE13",
                  flash_policy="flash", identity_policy="reburn")
    t._claim_item = lambda: {
        "device_sn": "NEW-DEV-SE13", "sn": "", "mac0": "", "mac1": "",
        "claim_key": "OLD-DEV-SE13", "ref_device_sn": "OLD-DEV-SE13",
    }
    t._write_oem_item = lambda item: None
    t._burn_device_sn_on_board = lambda item: {
        "ok": True, "skipped": True, "message": "已是新号"}
    t._start_test = lambda ds: "T1"
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)
    monkeypatch.setattr("backend.services.interface_loop._db",
                        lambda: _FakeDb())

    t._run()

    assert t.cfg["last_result"] == "pass"
    assert not t.cfg.get("relabel_required")


def test_reburn_se13_keep_does_not_set_relabel(monkeypatch):
    """SE13 keep：不烧板、不置 relabel_required。"""
    t = _run_task(test_type="se13_interface_test", product_model="SE13",
                  flash_policy="no_flash", identity_policy="keep")
    t._claim_item = lambda: {
        "device_sn": "DEV-SE13", "sn": "", "mac0": "", "mac1": "",
        "claim_key": "DEV-SE13", "ref_device_sn": "DEV-SE13",
    }
    t._write_oem_item = lambda item: None
    t._burn_device_sn_on_board = lambda item: (_ for _ in ()).throw(
        AssertionError("keep 不应烧板"))
    t._start_test = lambda ds: "T1"
    monkeypatch.setattr("backend.services.idh_service.set_work_order_sn_claim",
                        lambda *a, **k: None)
    monkeypatch.setattr("backend.services.interface_loop._db",
                        lambda: _FakeDb())

    t._run()

    assert t.cfg["last_result"] == "pass"
    assert not t.cfg.get("relabel_required")


def test_start_test_params_carries_claim_key_for_rework(monkeypatch):
    """接口循环 reburn：_start_test params 带 claim_key（新号），供 auto_fill 归属校验。"""
    posted = {}

    class _Resp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"test_id": "T-CLAIM"}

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

    monkeypatch.setattr("backend.services.interface_loop.httpx.Client", _Client)
    t = _task(order_type="rework", identity_policy="reburn",
              flash_policy="no_flash", test_code="AATEKHP8RW1",
              wo_no="WO-RW", station_ip="10.0.0.10",
              test_type="sm13_interface_test", product_model="SM13",
              current_ref_sn="SN0-OLD", claim_key="NEW-DEV-1",
              test_options={}, profile="")
    t._update = lambda **kw: t.cfg.update(kw)
    t._ensure_tftp = lambda: None
    t._current_test_id = ""
    from backend.services import interface_loop as il
    assert t._start_test("NEW-DEV-1") == "T-CLAIM"
    params = posted[il.API_BASE + "/tests"]["params"]
    assert params["claim_key"] == "NEW-DEV-1"
    assert params["ref_sn"] == "SN0-OLD"
    assert params["device_sn"] == "NEW-DEV-1"


def test_start_test_params_no_claim_key_for_production(monkeypatch):
    """生产单不携带返工 claim_key/ref_sn，保持原 payload 结构。"""
    posted = {}

    class _Resp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"test_id": "T-PROD"}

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

    monkeypatch.setattr("backend.services.interface_loop.httpx.Client", _Client)
    t = _task(order_type="production", test_code="AATEKHP8",
              wo_no="WO-P", station_ip="10.0.0.10",
              test_type="sm13_interface_test", product_model="SM13",
              test_options={}, profile="")
    t._update = lambda **kw: t.cfg.update(kw)
    t._ensure_tftp = lambda: None
    t._current_test_id = ""
    from backend.services import interface_loop as il
    assert t._start_test("DEV-1") == "T-PROD"
    params = posted[il.API_BASE + "/tests"]["params"]
    assert "claim_key" not in params
    assert "ref_sn" not in params
