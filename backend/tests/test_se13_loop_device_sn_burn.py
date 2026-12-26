"""SE13 接口循环必须先把领到的 Device SN 写进板端 OEM 区，再校验/测试。

现场问题：任务领到 HQDZTE0BFABBE0002，但板上还是人工烧的 0001 →
`oem_failed: DEVICE_SN 不一致`。另外身份回传带 sn 会被 IDH 判「SN 已存在」。
"""
import threading

import pytest

from backend.services.interface_loop import InterfaceLoopTask


# ---------------------------------------------------------------- oem_service
def _svc(monkeypatch, existing, burn_ok=True, after=None):
    from backend.services import oem_service

    svc = object.__new__(oem_service.OemService)
    monkeypatch.setattr(svc, "_ensure_burn_script", lambda ssh, line: "/tmp/burn_oem.sh")
    reads = {"n": 0}

    def _read(_ssh):
        reads["n"] += 1
        if reads["n"] == 1:
            return dict(existing), True
        return dict(after if after is not None else {"DEVICE_SN": "NEW1"}), True

    monkeypatch.setattr(svc, "_read_oem_fields_ex", _read)
    monkeypatch.setattr(
        svc, "_burn_field",
        lambda ssh, script, name, value: {"ok": burn_ok, "field": name})
    monkeypatch.setattr(svc, "rules", lambda: {
        "product_types": [{"code": "0x01", "line": "SE13",
                           "product": "SE13", "chip": "CV84X6",
                           "hw_version": "V1.0", "module_type": "S64-A0-A3-10"}],
        "default_dts": "cv84x6_se13v1_32G",
        "fixed": {"vender": "SOPHGO"},
    })
    import backend.services.oem_service as m
    monkeypatch.setattr(m, "SSHClient", lambda: type(
        "S", (), {"connect": lambda self, *a, **k: True, "close": lambda self: None})())
    return svc


def test_burn_device_sn_burns_when_board_has_other_sn(monkeypatch):
    svc = _svc(monkeypatch, {"DEVICE_SN": "OLD0"}, after={"DEVICE_SN": "NEW1"})
    r = svc.burn_device_sn("192.168.1.9", "NEW1", line="SE13",
                           product_type="0x01")
    assert r["ok"] is True and r["skipped"] is False
    assert r["previous_device_sn"] == "OLD0"
    assert "NEW1" in r["message"]


def test_burn_device_sn_skips_when_same(monkeypatch):
    svc = _svc(monkeypatch, {"DEVICE_SN": "NEW1"}, after={"DEVICE_SN": "NEW1"})
    r = svc.burn_device_sn("192.168.1.9", "NEW1", line="SE13",
                           product_type="0x01")
    assert r["ok"] is True and r["skipped"] is True


def test_burn_device_sn_fails_when_verify_mismatch(monkeypatch):
    svc = _svc(monkeypatch, {"DEVICE_SN": "OLD0"}, after={"DEVICE_SN": "OTHER"})
    r = svc.burn_device_sn("192.168.1.9", "NEW1", line="SE13",
                           product_type="0x01")
    assert r["ok"] is False and r["code"] == "verify_failed"


def test_burn_device_sn_rejects_non_se13(monkeypatch):
    from backend.services.oem_service import OemService
    svc = object.__new__(OemService)
    with pytest.raises(ValueError, match="仅支持 SE13"):
        svc.burn_device_sn("192.168.1.10", "SN1", line="SM13")


# -------------------------------------------------------------- interface_loop
def _task(line="SE13"):
    t = object.__new__(InterfaceLoopTask)
    t.task_id = "t1"
    t.cfg = {"station_ip": "192.168.1.9", "test_type": "se13_interface_test",
             "product_model": "SE13", "test_code": "AX4C35AZ"}
    t._stop = threading.Event()
    t._stop_requested = False
    t._log_msgs = []
    t._log = lambda msg: t._log_msgs.append(msg)
    t._line = lambda: line
    return t


def test_loop_burn_helper_passes_lead_device_sn(mocker):
    from backend.services import oem_service
    task = _task()
    task._product_fields = lambda: {"product_type": "0x01",
                                    "module_type": "S64-A0-A3-10",
                                    "dts_type": "cv84x6_se13v1_32G",
                                    "product": "SE13", "chip": "CV84X6",
                                    "hw_version": "V1.0"}
    captured = {}

    class _Svc:
        def burn_device_sn(self, ip, ds, **kw):
            captured.update(ip=ip, ds=ds, kw=kw)
            return {"ok": True, "skipped": False, "message": "burned"}

    mocker.patch.object(oem_service, "get_oem_service", lambda: _Svc())
    r = task._burn_device_sn_on_board({"device_sn": "HQDZTE0BFABBE0002"})
    assert r["ok"] is True
    assert captured["ds"] == "HQDZTE0BFABBE0002"
    assert captured["kw"]["force"] is True
    assert captured["kw"]["module_type"] == "S64-A0-A3-10"


def test_loop_burn_helper_returns_error_on_exception(mocker):
    from backend.services import oem_service
    task = _task()
    task._product_fields = lambda: {}

    class _Svc:
        def burn_device_sn(self, *a, **kw):
            raise RuntimeError("SSH 不通")

    mocker.patch.object(oem_service, "get_oem_service", lambda: _Svc())
    r = task._burn_device_sn_on_board({"device_sn": "D1"})
    assert r["ok"] is False and "SSH" in r["message"]


# ---------------------------------------------------------------- idh identity
def test_device_sn_only_order_for_se13_product(monkeypatch):
    from backend.services import idh_service
    monkeypatch.setattr(idh_service, "_results_db", lambda: _FakeCon(
        rows={("AX4C35AZ",): {"payload_json": "{}", "product_model": "SE13"}}))
    assert idh_service._device_sn_only_order("", "AX4C35AZ") is True


def test_device_sn_only_order_false_for_sn_order(monkeypatch):
    from backend.services import idh_service
    monkeypatch.setattr(idh_service, "_results_db", lambda: _FakeCon(
        rows={("SM13X123",): {
            "payload_json": '{"sn_required": true, "items":[{"sn":"SN1","device_sn":"DEV1","mac0":"aa"}]}',
            "product_model": "SM13"}}))
    assert idh_service._device_sn_only_order("", "SM13X123") is False


def test_upload_identity_strips_sn_for_device_sn_only(monkeypatch):
    from backend.services import idh_service
    monkeypatch.setattr(idh_service, "_results_db", lambda: _FakeCon(
        rows={("AX4C35AZ",): {"payload_json": "{}", "product_model": "SE13"}}))
    monkeypatch.setattr(idh_service, "_load", lambda: {"enabled": True,
                                                       "base_url": "http://x"})
    sent = {}

    def _req(cfg, method, path, payload):
        sent.update(payload)
        return {"code": 0, "message": "ok", "data": {"updated": 1}}

    monkeypatch.setattr(idh_service, "_request", _req)
    monkeypatch.setattr(idh_service, "record_device_identity",
                        lambda *a, **k: None)
    res = idh_service.upload_identity(
        [{"device_sn": "HQDZTE0BFABBE0002", "sn": "BG0018",
          "mac0": "e0a50903100c"}], "", "AX4C35AZ")
    item = sent["items"][0]
    # SE13 device-SN-only：sn/mac0/mac1 都不发给 IDH（MAC 是 SM13 继承的，
    # 全局唯一约束必然冲突），但本地 record_device_identity 仍留档。
    assert item == {"device_sn": "HQDZTE0BFABBE0002"}
    assert res["updated"] == 1


def test_upload_identity_keeps_mac_for_sm13_order(monkeypatch):
    from backend.services import idh_service
    monkeypatch.setattr(idh_service, "_results_db", lambda: _FakeCon(
        rows={("SM13X123",): {
            "payload_json": '{"sn_required": true, "items":[{"sn":"SN1","device_sn":"DEV1","mac0":"aa"}]}',
            "product_model": "SM13"}}))
    monkeypatch.setattr(idh_service, "_load", lambda: {"enabled": True,
                                                       "base_url": "http://x"})
    sent = {}

    def _req(cfg, method, path, payload):
        sent.update(payload)
        return {"code": 0, "message": "ok", "data": {"updated": 1}}

    monkeypatch.setattr(idh_service, "_request", _req)
    recorded = []
    monkeypatch.setattr(idh_service, "record_device_identity",
                        lambda *a, **k: recorded.append(a))
    idh_service.upload_identity(
        [{"device_sn": "DEV1", "sn": "SN1", "mac0": "e0a50903100c"}],
        "", "SM13X123")
    item = sent["items"][0]
    assert item["sn"] == "SN1"
    assert item["mac0"] == "e0a50903100c"
    # 本地留档仍写入 sn/mac
    assert recorded and recorded[0][2] == "e0a50903100c"


def test_local_identity_record_keeps_mac_for_se13(monkeypatch):
    from backend.services import idh_service
    monkeypatch.setattr(idh_service, "_results_db", lambda: _FakeCon(
        rows={("AX4C35AZ",): {"payload_json": "{}", "product_model": "SE13"}}))
    monkeypatch.setattr(idh_service, "_load", lambda: {"enabled": True,
                                                       "base_url": "http://x"})
    monkeypatch.setattr(idh_service, "_request",
                        lambda *a, **k: {"code": 0, "message": "ok",
                                         "data": {"updated": 1}})
    recorded = []
    monkeypatch.setattr(idh_service, "record_device_identity",
                        lambda ds, sn, mac0, mac1, **k: recorded.append(
                            (ds, sn, mac0, mac1)))
    idh_service.upload_identity(
        [{"device_sn": "HQDZTE0BFABBE0002", "sn": "BG0018",
          "mac0": "e0a50903100c"}], "", "AX4C35AZ")
    assert recorded == [("HQDZTE0BFABBE0002", "BG0018", "e0a50903100c", "")]


class _FakeCon:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, sql, args=()):
        self._args = tuple(args)
        return self

    def fetchone(self):
        return self._rows.get(self._args)

    def close(self):
        pass
