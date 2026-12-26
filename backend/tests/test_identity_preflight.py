"""集群/手动接口测试启动前的 OEM 身份校验。"""
import pytest

from backend.services.test_manager import TestManager


def _task(**params):
    return {
        "test_id": "t1",
        "test_type": "se13_interface_test",
        "device_ip": "10.80.40.55",
        "params": params,
    }


def _oem(monkeypatch, sn1="DEV1"):
    svc = type("Svc", (), {})()
    svc.read_device_oem = lambda *a, **kw: {
        "read_ok": True, "sn0": "", "sn1": sn1,
    }
    monkeypatch.setattr(
        "backend.services.oem_service.get_oem_service", lambda: svc)
    return svc


def test_identity_check_skips_interface_loop(monkeypatch):
    called = []
    svc = type("Svc", (), {})()
    svc.read_device_oem = lambda *a, **kw: called.append(1) or {"sn1": "X"}
    monkeypatch.setattr(
        "backend.services.oem_service.get_oem_service", lambda: svc)

    t = _task(source="interface_loop")
    TestManager._validate_device_identity(None, t, {})
    assert called == []
    assert "device_sn" not in t


def test_identity_check_records_device_sn(monkeypatch):
    _oem(monkeypatch, "DEV1")
    t = _task()
    TestManager._validate_device_identity(None, t, {})
    assert t["device_sn"] == "DEV1"
    assert t["extra_info"]["device_sn"] == "DEV1"


def test_identity_check_rejects_expected_mismatch(monkeypatch):
    _oem(monkeypatch, "DEV1")
    t = _task(device_sn="DEV2")
    with pytest.raises(ValueError, match="不一致"):
        TestManager._validate_device_identity(None, t, {})


def test_identity_check_rejects_sn_not_in_work_order(monkeypatch):
    _oem(monkeypatch, "DEV1")
    monkeypatch.setattr(
        "backend.services.idh_service.device_sn_in_work_order",
        lambda code, wo, ds: False)
    t = _task(test_code="ABCD1234", wo_no="WO1")
    with pytest.raises(ValueError, match="不属于工单"):
        TestManager._validate_device_identity(None, t, {})


def test_identity_check_allows_unknown_work_order_snapshot(monkeypatch):
    _oem(monkeypatch, "DEV1")
    monkeypatch.setattr(
        "backend.services.idh_service.device_sn_in_work_order",
        lambda code, wo, ds: None)
    t = _task(test_code="ABCD1234", wo_no="WO1")
    TestManager._validate_device_identity(None, t, {})
    assert t["device_sn"] == "DEV1"


def test_identity_check_rejects_unreadable_oem(monkeypatch):
    svc = type("Svc", (), {})()
    svc.read_device_oem = lambda *a, **kw: (_ for _ in ()).throw(
        RuntimeError("SSH 连接失败"))
    monkeypatch.setattr(
        "backend.services.oem_service.get_oem_service", lambda: svc)
    t = _task()
    with pytest.raises(ValueError, match="无法读取设备"):
        TestManager._validate_device_identity(None, t, {})


def test_identity_claims_work_order_sn(monkeypatch, mocker):
    _oem(monkeypatch, "DEV1")
    monkeypatch.setattr(
        "backend.services.idh_service.device_sn_in_work_order",
        lambda code, wo, ds: True)
    claim = mocker.patch(
        "backend.services.idh_service.claim_work_order_sn_value",
        return_value=(True, "claimed"))
    t = _task(test_code="ABCD1234", wo_no="WO1")
    TestManager._validate_device_identity(None, t, {})
    claim.assert_called_once_with("ABCD1234", "WO1", "DEV1", "t1")
    assert t["_identity_claimed"] is True
    assert t["claimed_sn"] == "DEV1"


def test_identity_rejects_already_passed_claim(monkeypatch, mocker):
    _oem(monkeypatch, "DEV1")
    monkeypatch.setattr(
        "backend.services.idh_service.device_sn_in_work_order",
        lambda code, wo, ds: True)
    mocker.patch(
        "backend.services.idh_service.claim_work_order_sn_value",
        return_value=(False, "already_passed"))
    t = _task(test_code="ABCD1234", wo_no="WO1")
    with pytest.raises(ValueError, match="已有通过记录"):
        TestManager._validate_device_identity(None, t, {})


def test_stop_cleanup_only_removes_test_dir(mocker):
    tm = object.__new__(TestManager)
    ssh = mocker.Mock()
    ssh.exec_cmd.return_value = ("", "", 0)
    tm._cleanup_stopped_interface_files(
        {"test_type": "se13_interface_test"}, "t1", ssh)
    cmd = ssh.exec_cmd.call_args[0][0]
    assert "rm -rf /data/SE13_test_files" in cmd
    assert "/data/product_test" not in cmd


def test_clear_interface_flag_writes_zero(mocker):
    ssh = mocker.Mock()
    ssh.exec_cmd.return_value = ("INTERFACE_FLAG = 0x00\n", "", 0)
    t = _task()
    TestManager._clear_interface_flag(None, t, {"ssh_client": ssh})
    cmd = ssh.exec_cmd.call_args[0][0]
    assert "seek=128" in cmd
    assert "/sys/block/mmcblk0boot1/force_ro" in cmd
    assert t["_interface_flag_cleared"] is True


def test_clear_interface_flag_retries_transient_failure(mocker):
    """首次 sudo/输出采集瞬态失败，第二次成功时不应拒绝启动。"""
    ssh = mocker.Mock()
    ssh.exec_cmd.side_effect = [
        ("", "[sudo] password for linaro: 1+0 records in", 1),
        ("INTERFACE_FLAG = 0x00\n", "", 0),
    ]
    sleep = mocker.patch("backend.services.test_manager.time.sleep")
    t = _task()
    TestManager._clear_interface_flag(None, t, {"ssh_client": ssh})
    assert t["_interface_flag_cleared"] is True
    assert ssh.exec_cmd.call_count == 2
    assert sleep.call_count == 1


def test_clear_interface_flag_refuses_after_all_retries(mocker):
    ssh = mocker.Mock()
    ssh.exec_cmd.return_value = ("INTERFACE_FLAG = 0x01\n", "", 0)
    sleep = mocker.patch("backend.services.test_manager.time.sleep")
    t = _task()
    with pytest.raises(ValueError, match="无法清除 INTERFACE_FLAG"):
        TestManager._clear_interface_flag(None, t, {"ssh_client": ssh})
    assert ssh.exec_cmd.call_count == 3
    assert sleep.call_count == 2


def test_clear_interface_flag_refuses_when_readback_is_one(mocker):
    ssh = mocker.Mock()
    ssh.exec_cmd.return_value = ("INTERFACE_FLAG = 0x01\n", "", 0)
    mocker.patch("backend.services.test_manager.time.sleep")
    t = _task()
    with pytest.raises(ValueError, match="无法清除 INTERFACE_FLAG"):
        TestManager._clear_interface_flag(None, t, {"ssh_client": ssh})
