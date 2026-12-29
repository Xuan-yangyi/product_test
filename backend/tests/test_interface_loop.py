"""接口测试按工位循环：纯决策函数 + worker/API 冒烟测试。"""
import time

from backend.services.interface_loop import (
    InterfaceLoopManager, InterfaceLoopTask, OemCheckError, decide_device_sn,
    expand_test_options,
)


def test_decide_pause_when_three_reads_unchanged():
    assert decide_device_sn("SN001", ["SN001", "SN001", "SN001"]) == (
        "pause", "SN001")


def test_decide_continue_when_second_read_changes():
    assert decide_device_sn("SN001", ["SN001", "SN002"]) == ("continue", "SN002")


def test_decide_continue_without_previous_pass():
    assert decide_device_sn("", ["SN001"]) == ("continue", "SN001")
    assert decide_device_sn("SN001", []) == ("pause", "")


def test_worker_pauses_when_station_unreachable(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(InterfaceLoopTask, "pregenerate_oem", lambda self: None)
    mocker.patch.object(
        InterfaceLoopTask, "_claim_item",
        return_value={"device_sn": "DEV1", "sn": "SN1",
                      "mac0": "", "mac1": ""})
    # SE13 会在 check_device 前先把 Device SN 写进板端；本用例只测“设备不可达
    # 时任务暂停”，烧写走 mock（真实路径由 test_se13_loop_device_sn_burn 覆盖）。
    mocker.patch.object(InterfaceLoopTask, "_burn_device_sn_on_board",
                        return_value={"ok": True, "skipped": True})
    mocker.patch.object(
        InterfaceLoopTask, "_check_device",
        side_effect=RuntimeError("SSH 连接 10.255.255.1 失败"))

    mgr = InterfaceLoopManager()
    task = mgr.create({
        "station_no": 1, "station_ip": "10.255.255.1",
        "test_type": "se13_interface_test", "product_model": "SE13",
        "test_code": "ABCD1234",
    })
    tid = task["id"]
    deadline = time.time() + 5
    row = {}
    while time.time() < deadline:
        row = mgr.get(tid) or {}
        if row.get("status") == "paused":
            break
        time.sleep(0.05)
    assert row["status"] == "paused"
    assert row["current_step"] == "paused"
    assert row["current_device_sn"] == "DEV1"
    assert "10.255.255.1" in (row.get("message") or "")


def test_batch_api_dry_run_uses_station_config(mocker):
    from backend.api import interface_loop_api as api
    mocker.patch.object(api.station_config, "load", return_value={"stations": [
        {"no": 1, "name": "工位1", "ip": "10.0.0.11", "enabled": True},
        {"no": 2, "name": "工位2", "ip": "10.0.0.12", "enabled": False},
    ]})
    r = api.create_batch(api.InterfaceLoopBatchReq(
        station_nos=[1, 2, 99], test_code="ABCD1234",
        test_type="se13_interface_test", product_model="SE13", dry_run=True))
    assert [x["station_no"] for x in r["data"]["items"]] == [1]
    assert r["data"]["items"][0]["station_ip"] == "10.0.0.11"
    assert {e["station_no"] for e in r["data"]["errors"]} == {2}


def test_pick_serial_number_uses_device_sn_for_se13_batch():
    from backend.services.test_manager import pick_serial_number
    # 普通 SE13 工单：号池 sn0 是 SN
    assert pick_serial_number("SN001", "DEV001", "SN001", True) == "SN001"
    # Device-SN-only 工单：号池 sn0 就是 DEVICE_SN
    assert pick_serial_number("SN001", "DEV001", "DEV001", True) == "DEV001"
    # 没有批次信息时 SE13 兜底 DEVICE_SN，其它线兜底 SN
    assert pick_serial_number("SN001", "DEV001", "", True) == "DEV001"
    assert pick_serial_number("SN001", "DEV001", "", False) == "SN001"


def test_create_test_keeps_preset_device_sn(mocker):
    import asyncio
    from backend.services.test_manager import TestManager
    tm = object.__new__(TestManager)
    tm._tests = {}
    fake_oem = mocker.Mock()
    mocker.patch("backend.services.oem_service.get_oem_service", return_value=fake_oem)
    task = asyncio.run(tm.create_test(
        "se13_interface_test", "SE13", device_ip="10.0.0.10",
        params={"serial_number": "DEV0001", "wo_no": "WO-1"}))
    assert task["serial_number"] == "DEV0001"
    assert task["params"]["serial_number"] == "DEV0001"


def _fake_ssh(device_sn: str):
    class FakeSSH:
        def exec_cmd(self, cmd, **kwargs):
            if cmd.startswith("show_ddr"):
                return "", "", 0
            if "OEMconfig.ini" in cmd:
                return f"SN=SN0001\nDEVICE_SN={device_sn}\n", "", 0
            if "board_sn" in cmd:
                return "board_sn=BS0001\n", "", 0
            if "serial_number" in cmd:
                return "serial_number=SN0001\n", "", 0
            return "", "", 0
    return FakeSSH()


def _seed_pool(tmp_path, batch_sn0: str):
    import sqlite3
    db = tmp_path / "results.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE oem_sn_pool (sn0 TEXT, sn1 TEXT, batch TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(?,?,?)",
                (batch_sn0, "DEV0001", "IDH-WO-1"))
    con.commit()
    con.close()


def test_collect_device_info_prefers_work_order_sn0_for_device_only(tmp_path, mocker):
    from backend.config import Config
    from backend.services.test_manager import TestManager
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    _seed_pool(tmp_path, "DEV0001")
    tm = object.__new__(TestManager)
    tm._tests = {"t1": {
        "test_type": "se13_interface_test", "product_model": "SE13",
        "params": {"wo_no": "WO-1"},
    }}
    tm._collect_device_info("t1", {"ssh_client": _fake_ssh("DEV0001"),
                                   "params": tm._tests["t1"]["params"]})
    assert tm._tests["t1"]["serial_number"] == "DEV0001"


def test_collect_device_info_uses_sn_when_batch_has_both(tmp_path, mocker):
    from backend.config import Config
    from backend.services.test_manager import TestManager
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    _seed_pool(tmp_path, "SN0001")
    tm = object.__new__(TestManager)
    tm._tests = {"t1": {
        "test_type": "se13_interface_test", "product_model": "SE13",
        "params": {"wo_no": "WO-1"},
    }}
    tm._collect_device_info("t1", {"ssh_client": _fake_ssh("DEV0001"),
                                   "params": tm._tests["t1"]["params"]})
    assert tm._tests["t1"]["serial_number"] == "SN0001"


def test_expand_test_options_turns_unselected_cases_off(mocker):
    cases = [{"name": n} for n in
             ("4g_check", "wifi_check", "audio_check", "phoenix_check")]
    mocker.patch(
        "backend.services.config_service.ConfigService.get_test_cases",
        return_value=cases)

    out = expand_test_options("se13_interface_test",
                              {"audio_check": True, "phoenix_check": True})

    assert out["4g_check"] is False
    assert out["wifi_check"] is False
    assert out["audio_check"] is True
    assert out["phoenix_check"] is True


def test_filter_manual_options_for_unattended_loop():
    from backend.services.interface_loop import MANUAL_CASES, filter_manual_options
    opts = {"eth_check": True, "led_check": True, "hdmi_check": True,
            "power_key_check": True, "reset_key_check": True,
            "rtc_cell_check": True, "usb_check": False}
    out = filter_manual_options(opts)
    assert out["eth_check"] is True
    assert out["usb_check"] is False
    # 必须显式写 False，才能覆盖 profile 里的默认启用
    assert all(out[name] is False for name in MANUAL_CASES)
    assert all(filter_manual_options("not-a-dict")[n] is False
               for n in MANUAL_CASES)


def _bare_task():
    import threading
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"station_ip": "10.0.0.5", "line": "SE13", "max_cycles": 0}
    task._stop = threading.Event()
    task._pause = threading.Event()
    task._resume = threading.Event()
    task._resume.set()
    task._current_test_id = ""
    task._log = lambda msg: None
    task._wait_if_paused = lambda: True
    task._claim_item = lambda: {"device_sn": "DEV1", "sn": "SN1",
                                "mac0": "", "mac1": ""}
    task._check_device = lambda ds, item=None: {}
    task._write_oem_item = lambda item: None
    task._upload_identity_async = lambda: None
    task._release_tftp = lambda: None
    return task


def test_loop_stops_after_failed_round(mocker):
    task = _bare_task()
    updates = {}
    task._update = lambda **kw: updates.update(kw)
    task._start_test = lambda ds: "T1"
    task._wait_test = lambda tid: (False, ["USB检查: fail"], "err")
    con = mocker.MagicMock()
    mocker.patch("backend.services.interface_loop._db", return_value=con)
    mocker.patch("backend.services.idh_service.set_work_order_sn_claim")

    task._run()

    assert updates["status"] == "stopped"
    assert updates["last_result"] == "fail"
    assert updates["current_test_id"] == "T1"   # 详情中间栏保留失败结果
    assert updates["current_step"] == "failed"


def test_resume_after_failure_resets_records(mocker):
    task = _bare_task()
    task.cfg.update(status="stopped", last_result="fail",
                    current_step="failed", current_cycle=2)
    updates = {}
    task._update = lambda **kw: updates.update(kw)
    con = mocker.MagicMock()
    mocker.patch("backend.services.interface_loop._db", return_value=con)

    task._reset_failed_run()

    sql = con.execute.call_args[0][0]
    assert "DELETE FROM interface_loop_runs" in sql
    assert updates["last_result"] == ""
    assert updates["current_test_id"] == ""
    assert updates["current_cycle"] == 0
    assert updates["total_pass"] == 0
    assert updates["total_fail"] == 0
    assert updates["current_step"] == "starting"
    assert task._current_test_id == ""


def test_resume_failed_task_clears_then_starts(mocker):
    task = _bare_task()
    task.cfg.update(last_result="fail", current_step="failed")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._ensure_tftp = lambda: None
    reset = mocker.patch.object(task, "_reset_failed_run")
    started = []
    task.start = lambda **kw: started.append(kw)

    task.resume()

    reset.assert_called_once_with()
    assert started and started[0].get("message") == "已恢复，重新开始"


def test_resume_paused_task_keeps_records(mocker):
    task = _bare_task()
    task.cfg.update(last_result="pass", current_step="paused")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._ensure_tftp = lambda: None
    reset = mocker.patch.object(task, "_reset_failed_run")
    task.start = lambda **kw: None

    task.resume()

    reset.assert_not_called()


def test_loop_waits_for_ssh_down_after_pass(mocker):
    task = _bare_task()
    updates = {}
    task._update = lambda **kw: updates.update(kw)
    started = []
    task._start_test = lambda ds: started.append(ds) or "T1"
    task._wait_test = lambda tid: (True, [], "")
    task._wait_for_ssh_down = lambda: False      # SSH 一直连着
    con = mocker.MagicMock()
    mocker.patch("backend.services.interface_loop._db", return_value=con)
    mocker.patch("backend.services.idh_service.set_work_order_sn_claim")

    task._run()

    assert started == ["DEV1"]                   # 只跑一轮
    assert updates["current_test_id"] == "T1"    # 结果留在详情
    assert updates["last_result"] == "pass"
    assert "status" not in updates or updates["status"] != "stopped"


def test_interface_loop_writes_oem_with_actual_identity(tmp_path, mocker):
    from backend.services.production import oem_file
    from backend.services.production.oem_bin import parse_oem_bin

    mocker.patch.object(oem_file, "OEM_TFTP_DIR", tmp_path / "tftp")
    mocker.patch.object(oem_file, "product_tftp_dir",
                        lambda line: (tmp_path / "Firmware" / line))
    mocker.patch.object(oem_file, "load_config", return_value={})
    mocker.patch.object(oem_file.firmware_service, "package_dir", return_value=None)

    written, errors = oem_file.write_station_oem(
        "SM13", "192.168.66.82", "SN9", "DEV9",
        "E0A509030E6A", "E0A509030E6B",
        {"product_type": "0x16", "module_type": "S64-N3-83-10",
         "dts_type": "cv84x6_sm13v1_32G", "product": "SM13",
         "chip": "CV84X6", "hw_version": "V1"})

    assert errors == []
    assert written
    path = tmp_path / "Firmware" / "SM13" / "oem_192_168_66_82.bin"
    assert path.is_file()
    parsed = parse_oem_bin(path.read_bytes())
    assert parsed["SN"] == "SN9"
    assert parsed["DEVICE_SN"] == "DEV9"
    assert parsed["MAC0"] == "e0a509030e6a"


def test_interface_task_reads_sn_and_writes_oem(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82",
                "test_type": "sm13_interface_test",
                "product_model": "SM13", "profile": ""}
    task._log = lambda msg: None
    wrote = []
    task._write_oem = lambda oem, ds: wrote.append((oem, ds))
    oem = {"sn0": "SN9", "sn1": "DEV9",
           "mac0": "E0A509030E6A", "mac1": "E0A509030E6B"}
    svc = mocker.Mock()
    svc.read_device_oem.return_value = oem
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)

    assert task._read_device_sn() == "DEV9"
    assert wrote == [(oem, "DEV9")]


def _iface_task_for_tftp():
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"station_ip": "192.168.66.82",
                "test_type": "se13_interface_test",
                "product_model": "SE13", "profile": ""}
    task._log = lambda msg: None
    task._stop = __import__("threading").Event()
    task._stop_requested = False
    task._tftp_op_lock = __import__("threading").RLock()
    task._tftp_allow_ident = None
    return task


def test_interface_loop_opens_tftp_with_product_root(tmp_path, mocker):
    root = tmp_path / "Firmware" / "SE13"
    global_pkg = tmp_path / "cv84x6" / "tftp"
    global_pkg.mkdir(parents=True)
    mocker.patch("backend.services.production.flow_manager.product_tftp_dir",
                 return_value=root)
    mocker.patch("backend.services.production.flow_manager.load_config",
                 return_value={})
    # 全局包必须彻底失效：SE13 未开烧录时绝不能同步/挂载 cv84x6 包
    mocker.patch("backend.services.production.firmware_service.package_dir",
                 return_value=global_pkg)
    mocker.patch("backend.services.firmware_manager.tftp_sync_source",
                 return_value=(None, "disabled"))
    mocker.patch("backend.services.firmware_manager."
                 "alert_if_package_but_disabled", return_value="")
    srv = mocker.Mock()
    srv.running = False
    srv.status.return_value = {"root": str(root)}
    srv.start.return_value = True
    mocker.patch("backend.services.production.tftp_server.get_tftp_server",
                 return_value=srv)

    task = _iface_task_for_tftp()
    task._ensure_tftp()

    srv.set_root.assert_called_once_with(root.resolve())
    srv.set_extra_root.assert_called_once_with(None)
    srv.start.assert_called_once()


def test_interface_loop_refuses_other_tftp_root(tmp_path, mocker):
    root = tmp_path / "Firmware" / "SE13"
    other = tmp_path / "Firmware" / "SM13"
    mocker.patch("backend.services.production.flow_manager.product_tftp_dir",
                 return_value=root)
    mocker.patch("backend.services.firmware_manager.tftp_sync_source",
                 return_value=(None, "disabled"))
    srv = mocker.Mock()
    srv.running = True
    srv.status.return_value = {"root": str(other)}
    mocker.patch("backend.services.production.tftp_server.get_tftp_server",
                 return_value=srv)

    task = _iface_task_for_tftp()
    import pytest
    with pytest.raises(RuntimeError, match="已被其它目录占用"):
        task._ensure_tftp()


def test_tftp_oem_event_updates_task_progress(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82"}
    task._log = lambda msg: None
    updates = []
    task._update = lambda **kw: updates.append(kw)

    task._on_tftp_event({"type": "transfer_start",
                         "file": "oem_192_168_66_82.bin", "size": 512})
    task._on_tftp_event({"type": "transfer_done",
                         "file": "oem_192_168_66_82.bin",
                         "sent": 512, "ok": True})

    assert "正在拉取 OEM" in updates[0]["message"]
    assert updates[0].get("oem_transfer_seen") is None
    assert updates[1]["current_step"] == "oem_fetched"
    assert updates[1].get("oem_transfer_seen") == 1
    assert "OEM 已拉取完成" in updates[1]["message"]


def test_tftp_error_without_data_does_not_mark_seen(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82"}
    task._log = lambda msg: None
    task._oem_transfer_seen = False
    task._oem_transfer_active = False
    updates = []
    task._update = lambda **kw: updates.append(kw)

    task._on_tftp_event({"type": "transfer_start",
                         "file": "oem_192_168_66_82.bin", "size": 512})
    assert task._oem_transfer_active is True
    task._on_tftp_event({"type": "transfer_error",
                         "file": "oem_192_168_66_82.bin",
                         "error": "OACK 无应答", "data_sent": 0})
    assert task._oem_transfer_active is False
    assert task._oem_transfer_seen is False
    assert all("oem_transfer_seen" not in kw for kw in updates)


def test_tftp_error_after_data_marks_seen(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82"}
    task._log = lambda msg: None
    task._oem_transfer_seen = False
    task._oem_transfer_active = False
    task._update = lambda **kw: None

    task._on_tftp_event({"type": "transfer_error",
                         "file": "oem_192_168_66_82.bin",
                         "error": "块 1 无 ACK", "data_sent": 512})

    assert task._oem_transfer_seen is True


def test_task_loads_persisted_oem_transfer_seen():
    task = InterfaceLoopTask(None, {"id": "t1", "oem_transfer_seen": 1})
    assert task._oem_transfer_seen is True


def test_update_does_not_override_stopped_status(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"status": "stopped"}
    con = mocker.MagicMock()
    mocker.patch("backend.services.interface_loop._db", return_value=con)

    task._stop_requested = True
    task._update(status="paused", current_step="paused")
    assert task.cfg.get("status") == "stopped"
    sql = con.execute.call_args[0][0]
    assert "status=?" not in sql


def test_write_oem_skips_tftp_after_stop(mocker):
    import threading
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82", "test_type": "se13_interface_test"}
    task._stop = threading.Event()
    task._stop.set()
    task._stop_requested = True
    task._tftp_op_lock = threading.RLock()
    task._tftp_allow_ident = None
    task._log = lambda msg: None
    ensure = mocker.patch.object(InterfaceLoopTask, "_ensure_tftp")

    task._write_oem_item({"device_sn": "DEV1"})

    ensure.assert_not_called()


def test_ensure_tftp_refuses_after_stop():
    import threading
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82", "test_type": "se13_interface_test"}
    task._stop = threading.Event()
    task._stop.set()
    task._stop_requested = True
    task._tftp_op_lock = threading.RLock()
    task._tftp_allow_ident = None

    import pytest
    with pytest.raises(RuntimeError, match="拒绝重新打开 TFTP"):
        task._ensure_tftp()


def test_run_does_not_pause_when_stopped_after_write():
    import threading
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"status": "running", "test_type": "se13_interface_test",
                "product_model": "SE13", "current_cycle": 0}
    task._stop = threading.Event()
    task._pause = threading.Event()
    task._resume = threading.Event()
    task._stop_requested = False
    task._log = lambda msg: None
    updates = []
    task._update = lambda **kw: updates.append(kw)
    task._wait_if_paused = lambda: True
    task.refresh_station_config = lambda: False
    task._claim_item = lambda: {"device_sn": "DEV1", "sn": "SN1"}

    def _write(item):
        task._stop_requested = True
        task._stop.set()

    task._write_oem_item = _write
    task._check_device = lambda ds, item=None: (_ for _ in ()).throw(
        AssertionError("should not check after stop"))

    task._run()

    assert not any(u.get("status") == "paused" for u in updates)


def test_check_device_uses_5s_connect_and_reports_network_failure(mocker):
    import threading
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82"}
    task._stop = threading.Event()
    task._pause = threading.Event()
    task._log = lambda msg: None
    task._update = lambda **kw: None
    svc = mocker.Mock()
    svc.read_device_oem.side_effect = RuntimeError("timed out")
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)
    mocker.patch("backend.services.interface_loop.time.sleep")
    mocker.patch("backend.services.interface_loop.SSH_PROBE_TOTAL", 0)

    import pytest
    with pytest.raises(RuntimeError, match="OEM 读取失败"):
        task._check_device("DEV1")

    svc.read_device_oem.assert_called_with(
        "192.168.66.82", timeout=5, require_fields=True)


def test_check_device_oem_mismatch_stops_immediately(mocker):
    """OEM 内容不符必须立即 OemCheckError，不能被当成网络问题重试。"""
    import threading

    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82",
                "test_type": "se13_interface_test",
                "product_model": "SE13"}
    task._stop = threading.Event()
    task._pause = threading.Event()
    task._log = lambda msg: None
    task._update = lambda **kw: None
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {
        "sn0": "SN1", "sn1": "OTHER_DEV", "mac0": "", "mac1": "",
    }
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)
    sleep = mocker.patch("backend.services.interface_loop.time.sleep")

    import pytest
    with pytest.raises(OemCheckError, match="DEVICE_SN 不一致"):
        task._check_device("DEV1", {"device_sn": "DEV1"})

    assert svc.read_device_oem.call_count == 1
    sleep.assert_not_called()


def test_check_device_missing_device_sn_is_content_error(mocker):
    """OEM 文件可解析但 DEVICE_SN 为空：属于内容问题，立即失败。"""
    import threading

    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"station_ip": "192.168.66.82",
                "test_type": "se13_interface_test",
                "product_model": "SE13"}
    task._stop = threading.Event()
    task._pause = threading.Event()
    task._log = lambda msg: None
    task._update = lambda **kw: None
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {
        "sn0": "SN1", "sn1": "", "mac0": "", "mac1": "",
    }
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)

    import pytest
    with pytest.raises(OemCheckError, match="没有 DEVICE_SN"):
        task._check_device("DEV1", {"device_sn": "DEV1"})

    assert svc.read_device_oem.call_count == 1


def _burn_probe_task():
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"station_ip": "192.168.66.82", "test_code": "TEST1234",
                "current_device_sn": "DEV1", "current_step": "checking_device"}
    task._stop = __import__("threading").Event()
    task._pause = __import__("threading").Event()
    task._resume = __import__("threading").Event()
    task._burned_sn = ""
    task._oem_transfer_seen = False
    task._log = lambda msg: None
    task._update = lambda **kw: None
    return task


def test_is_sn_burned_keeps_on_claim_status_or_transfer(mocker):
    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="burned")
    assert task._is_sn_burned("DEV1") is True

    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="")
    task._oem_transfer_seen = True
    assert task._is_sn_burned("DEV1") is True

    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="")
    task._oem_transfer_active = True
    assert task._is_sn_burned("DEV1") is True


def test_is_sn_burned_only_releases_when_device_has_other_sn(mocker):
    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="")
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {"sn1": "OTHER_DEV", "read_ok": True}
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)

    assert task._is_sn_burned("DEV1") is False


def test_is_sn_burned_releases_when_readable_but_no_device_sn(mocker):
    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="")
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {"sn1": "", "read_ok": True}
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)

    assert task._is_sn_burned("DEV1") is False


def test_is_sn_burned_keeps_when_readback_matches_or_fails(mocker):
    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="")
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {"sn1": "DEV1", "read_ok": True}
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)
    mocker.patch("backend.services.idh_service.set_work_order_sn_claim")
    assert task._is_sn_burned("DEV1") is True
    assert task._burned_sn == "DEV1"

    task = _burn_probe_task()
    mocker.patch("backend.services.idh_service.get_work_order_sn_claim_status",
                 return_value="")
    svc = mocker.Mock()
    svc.read_device_oem.side_effect = RuntimeError("timed out")
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)
    assert task._is_sn_burned("DEV1") is True


def test_check_device_marks_sn_burned_after_oem_match(mocker):
    task = _burn_probe_task()
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {"sn0": "SN1", "sn1": "DEV1"}
    mocker.patch("backend.services.interface_loop.get_oem_service",
                 return_value=svc)
    task._mark_sn_burned = mocker.Mock()

    task._check_device("DEV1", {"device_sn": "DEV1"})

    task._mark_sn_burned.assert_called_once_with("DEV1")


def test_stop_releases_only_when_confirmed_not_burned(mocker):
    task = _burn_probe_task()
    task._current_test_id = ""
    task._release_tftp = lambda: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._is_sn_burned = mocker.Mock(return_value=False)
    release = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")
    task.stop()
    release.assert_called_once_with("TEST1234", "DEV1", "t1")

    task = _burn_probe_task()
    task._current_test_id = ""
    task._release_tftp = lambda: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._is_sn_burned = mocker.Mock(return_value=True)
    release = mocker.patch(
        "backend.services.idh_service.release_work_order_sn_claim")
    task.stop()
    release.assert_not_called()


def test_refresh_work_order_updates_options_and_oem(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"test_code": "TEST1234", "wo_no": "WO1"}
    task._log = lambda msg: None
    updates = {}
    task._update = lambda **kw: updates.update(kw)
    mocker.patch("backend.services.idh_service.fetch_work_order",
                 return_value={"test_options": {"audio_check": True,
                                                "drive_check": False},
                               "oem_config": {"product_type": "0x01"}})

    task.refresh_work_order()

    assert task.cfg["test_options"]["audio_check"] is True
    assert task.cfg["test_options"]["drive_check"] is False
    assert task.cfg["oem_config"]["product_type"] == "0x01"
    assert "test_options" in updates and "oem_config" in updates


def test_replace_station_tasks_hides_existing(tmp_path, mocker):
    import threading

    from backend.config import Config
    from backend.services.interface_loop import _db, ensure_tables

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    ensure_tables()
    con = _db()
    try:
        for tid in ("old1", "old2", "other"):
            con.execute(
                "INSERT INTO interface_loop_tasks(id,station_ip,status,hidden) "
                "VALUES(?,?,?,0)",
                (tid, "1.2.3.4" if tid != "other" else "5.6.7.8", "stopped"))
        con.commit()
    finally:
        con.close()

    mgr = object.__new__(InterfaceLoopManager)
    mgr._tasks = {}
    mgr._lock = threading.Lock()
    stopped = []

    class _T:
        def __init__(self, tid):
            self.tid = tid
            self.cfg = {"last_result": "", "current_step": ""}

        def stop(self, release_claim=True):
            stopped.append(self.tid)

    mgr._task = lambda tid: _T(tid)

    assert mgr._replace_station_tasks("1.2.3.4") == 2
    assert sorted(stopped) == ["old1", "old2"]

    con = _db()
    try:
        hidden = {r["id"]: r["hidden"] for r in con.execute(
            "SELECT id,hidden FROM interface_loop_tasks")}
    finally:
        con.close()
    assert hidden["old1"] == 1 and hidden["old2"] == 1
    assert hidden["other"] == 0


def test_delete_task_clears_task_and_run_data(tmp_path, mocker):
    from backend.config import Config
    from backend.services.interface_loop import _db, ensure_tables

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    ensure_tables()
    con = _db()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS interface_loop_sn_claims("
                    "test_code TEXT, device_sn TEXT, task_id TEXT, "
                    "status TEXT, seq INTEGER)")
        con.execute("INSERT INTO interface_loop_tasks(id,station_ip,status) "
                    "VALUES('t1','1.2.3.4','stopped')")
        con.execute("INSERT INTO interface_loop_runs(task_id,cycle,device_sn) "
                    "VALUES('t1',1,'DEV1')")
        con.execute("INSERT INTO interface_loop_sn_claims"
                    "(test_code,device_sn,task_id,status,seq) "
                    "VALUES('TEST1234','DEV1','t1','failed',0)")
        con.execute("INSERT INTO interface_loop_sn_claims"
                    "(test_code,device_sn,task_id,status,seq) "
                    "VALUES('TEST1234','DEV2','t1','passed',1)")
        con.commit()
    finally:
        con.close()

    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"last_result": ""}
    task.stop = lambda: None

    task.delete()

    con = _db()
    try:
        assert con.execute("SELECT COUNT(*) FROM interface_loop_tasks").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM interface_loop_runs").fetchone()[0] == 0
        rows = con.execute("SELECT device_sn,status FROM interface_loop_sn_claims").fetchall()
    finally:
        con.close()
    assert [(r["device_sn"], r["status"]) for r in rows] == [("DEV2", "passed")]
    # 未确认烧录的 DEV1 释放；已 passed 的 DEV2 必须保留，不能再次烧录


def test_verify_oem_stops_on_device_sn_mismatch():
    from backend.services.interface_loop import OemCheckError

    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"test_type": "se13_interface_test", "product_model": "SE13"}

    task._verify_oem({"sn1": "DEV1"}, "DEV1",
                     {"device_sn": "DEV1"})  # 一致，不抛

    try:
        task._verify_oem({"sn1": "DEV2"}, "DEV1", {"device_sn": "DEV1"})
    except OemCheckError as e:
        assert "DEVICE_SN 不一致" in str(e)
    else:
        raise AssertionError("应抛 OemCheckError")


def test_verify_oem_accepts_mac_with_separators():
    """工单 MAC 带冒号、设备回读是 12 位十六进制时不能误判不一致。"""
    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"test_type": "sm13_interface_test", "product_model": "SM13"}
    item = {"sn": "SN1", "device_sn": "DEV1",
            "mac0": "E0:A5:09:03:10:01", "mac1": "E0-A5-09-03-11-01"}

    task._verify_oem({"sn0": "SN1", "sn1": "DEV1",
                      "mac0": "e0a509031001", "mac1": "e0a509031101"},
                     "DEV1", item)  # 一致，不抛


def test_verify_oem_checks_sm13_sn_and_mac():
    from backend.services.interface_loop import OemCheckError

    task = object.__new__(InterfaceLoopTask)
    task.cfg = {"test_type": "sm13_interface_test", "product_model": "SM13"}
    item = {"sn": "SN1", "device_sn": "DEV1",
            "mac0": "e0a509030e97", "mac1": "e0a509030e33"}

    task._verify_oem({"sn0": "SN1", "sn1": "DEV1",
                      "mac0": "E0A509030E97", "mac1": "e0a509030e33"},
                     "DEV1", item)

    for bad in ({"sn0": "SNX", "sn1": "DEV1",
                 "mac0": "e0a509030e97", "mac1": "e0a509030e33"},
                {"sn0": "SN1", "sn1": "DEV1",
                 "mac0": "e0a509030e98", "mac1": "e0a509030e33"}):
        try:
            task._verify_oem(bad, "DEV1", item)
        except OemCheckError:
            pass
        else:
            raise AssertionError("应抛 OemCheckError")


def test_delete_keeps_claims_after_test_failure(tmp_path, mocker):
    from backend.config import Config
    from backend.services.interface_loop import _db, ensure_tables

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    ensure_tables()
    con = _db()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS interface_loop_sn_claims("
                    "test_code TEXT, device_sn TEXT, task_id TEXT, "
                    "status TEXT, seq INTEGER)")
        con.execute("INSERT INTO interface_loop_tasks(id,station_ip,status) "
                    "VALUES('t1','1.2.3.4','stopped')")
        con.execute("INSERT INTO interface_loop_sn_claims VALUES"
                    "('TEST1234','DEV1','t1','failed',0)")
        con.commit()
    finally:
        con.close()

    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"last_result": "fail", "current_step": "failed"}
    task.stop = lambda: None
    task.delete()

    con = _db()
    try:
        assert con.execute("SELECT COUNT(*) FROM interface_loop_sn_claims"
                           ).fetchone()[0] == 1
    finally:
        con.close()


def test_force_release_claim_removes_burned(tmp_path, mocker):
    from backend.config import Config
    from backend.services import idh_service
    from backend.services.interface_loop import _db, ensure_tables

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    ensure_tables()
    con = _db()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS interface_loop_sn_claims("
                    "test_code TEXT, device_sn TEXT, task_id TEXT, "
                    "status TEXT, seq INTEGER)")
        con.execute("INSERT INTO interface_loop_sn_claims VALUES"
                    "('TEST1234','DEV1','t1','burned',0)")
        con.commit()
    finally:
        con.close()

    prev = idh_service.force_release_work_order_sn_claim("TEST1234", "DEV1", "t1")
    assert prev == "burned"
    con = _db()
    try:
        assert con.execute("SELECT COUNT(*) FROM interface_loop_sn_claims"
                           ).fetchone()[0] == 0
    finally:
        con.close()


def test_delete_releases_claims_after_oem_check_failure(tmp_path, mocker):
    from backend.config import Config
    from backend.services.interface_loop import _db, ensure_tables

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    ensure_tables()
    con = _db()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS interface_loop_sn_claims("
                    "test_code TEXT, device_sn TEXT, task_id TEXT, "
                    "status TEXT, seq INTEGER)")
        con.execute("INSERT INTO interface_loop_tasks(id,station_ip,status) "
                    "VALUES('t1','1.2.3.4','stopped')")
        con.execute("INSERT INTO interface_loop_sn_claims VALUES"
                    "('TEST1234','DEV1','t1','failed',0)")
        con.commit()
    finally:
        con.close()

    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"last_result": "fail", "current_step": "oem_failed"}
    task.stop = lambda: None
    task.delete()

    con = _db()
    try:
        assert con.execute("SELECT COUNT(*) FROM interface_loop_sn_claims"
                           ).fetchone()[0] == 0
    finally:
        con.close()


def test_mark_defective_keeps_claim_and_stops_without_release(mocker):
    task = object.__new__(InterfaceLoopTask)
    task.task_id = "t1"
    task.cfg = {"current_device_sn": "DEV1", "test_code": "TEST1234"}
    task._log = lambda msg: None
    called = {}
    mocker.patch("backend.services.idh_service.set_work_order_sn_claim",
                 side_effect=lambda *a: called.setdefault("claim", a))
    stops = []
    task.stop = lambda release_claim=True: stops.append(release_claim)

    task.mark_defective()

    assert called["claim"][3] == "defective"
    assert stops == [False]


def test_resume_after_fail_regenerates_oem_with_same_sn(mocker):
    task = _bare_task()
    task.cfg.update(status="stopped", last_result="fail",
                    current_step="failed", current_device_sn="DEV1",
                    test_code="ABCD1234", wo_no="WO1")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._update = lambda **kw: None
    task._ensure_tftp = lambda: None
    wrote = []
    task._write_oem_item = lambda item: wrote.append(item)
    task._reset_failed_run = lambda: None
    task.start = lambda **kw: None
    import backend.services.idh_service as idh
    mocker.patch.object(idh, "_work_order_claim_items",
                        return_value=[{"device_sn": "DEV1", "sn": "SN1",
                                       "mac0": "M0", "mac1": "M1"}])

    task.resume()

    assert wrote == [{"device_sn": "DEV1", "sn": "SN1",
                      "mac0": "M0", "mac1": "M1"}]


def test_resume_after_stop_regenerates_oem(mocker):
    task = _bare_task()
    task.cfg.update(status="stopped", last_result="pass",
                    current_step="stopped", current_device_sn="DEV1",
                    test_code="ABCD1234", wo_no="WO1")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._update = lambda **kw: None
    task._ensure_tftp = lambda: None
    wrote = []
    task._write_oem_item = lambda item: wrote.append(item)
    task.start = lambda **kw: None
    import backend.services.idh_service as idh
    mocker.patch.object(idh, "_work_order_claim_items",
                        return_value=[{"device_sn": "DEV1", "sn": "SN1",
                                       "mac0": "", "mac1": ""}])

    task.resume()

    assert len(wrote) == 1
    assert wrote[0]["device_sn"] == "DEV1"


def test_resume_paused_does_not_regenerate_oem(mocker):
    task = _bare_task()
    task.cfg.update(status="paused", last_result="pass",
                    current_step="paused", current_device_sn="DEV1",
                    test_code="ABCD1234", wo_no="WO1")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._ensure_tftp = lambda: None
    wrote = []
    task._write_oem_item = lambda item: wrote.append(item)
    task.start = lambda **kw: None

    task.resume()

    assert wrote == []


def test_resume_after_fail_clears_stop_flag_before_start(mocker):
    task = _bare_task()
    task.cfg.update(status="stopped", last_result="fail",
                    current_step="failed", current_device_sn="DEV1")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._update = lambda **kw: None
    task._ensure_tftp = lambda: None
    task._write_oem_item = lambda item: None
    task._reset_failed_run = lambda: None
    import backend.services.idh_service as idh
    mocker.patch.object(idh, "_work_order_claim_items", return_value=[])
    task._claim_item = lambda: {"device_sn": "DEV1", "sn": "SN1",
                                "mac0": "", "mac1": ""}
    # 模拟人工停止后 _stop 仍置位：start 前必须清掉，否则新线程立刻退出
    task._stop.set()
    seen = []
    task.start = lambda **kw: seen.append(task._stop.is_set())

    task.resume()

    assert seen == [False]


def test_refresh_station_config_updates_ip_from_station_config(mocker):
    task = _bare_task()
    task.cfg.update(station_no="1", station_ip="10.80.40.51",
                    name="工位1")
    updates = []
    task._update = lambda **kw: updates.append(kw)
    from backend.services.production import station_config
    mocker.patch.object(station_config, "load", return_value={"stations": [
        {"no": 1, "name": "工位1", "ip": "10.80.40.55", "enabled": True},
    ]})

    changed = task.refresh_station_config()

    assert changed is True
    assert task.cfg["station_ip"] == "10.80.40.55"
    assert updates and updates[0]["station_ip"] == "10.80.40.55"


def test_resume_after_stop_regenerates_oem_with_new_station_ip(mocker):
    task = _bare_task()
    task.cfg.update(status="stopped", last_result="pass",
                    current_step="stopped", current_device_sn="DEV1",
                    test_code="ABCD1234", wo_no="WO1",
                    station_no="1", station_ip="10.80.40.51")
    task._thread = None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}
    task._ensure_tftp = lambda: None
    task._update = lambda **kw: None
    wrote = []
    task._write_oem_item = lambda item: wrote.append(item)
    task.start = lambda **kw: None
    from backend.services.production import station_config
    mocker.patch.object(station_config, "load", return_value={"stations": [
        {"no": 1, "name": "工位1", "ip": "10.80.40.55", "enabled": True},
    ]})
    import backend.services.idh_service as idh
    mocker.patch.object(idh, "_work_order_claim_items",
                        return_value=[{"device_sn": "DEV1", "sn": "SN1",
                                       "mac0": "", "mac1": ""}])

    task.resume()

    assert task.cfg["station_ip"] == "10.80.40.55"
    assert len(wrote) == 1


def test_pass_prefetches_next_device_before_waiting_power_off(mocker):
    """PASS 后先领下一 Device SN、更新显示、写下一轮 OEM，再去等离线。"""
    task = _bare_task()
    updates = {}
    task._update = lambda **kw: updates.update(kw)
    order = []
    claims = [
        {"device_sn": "DEV1", "sn": "SN1", "mac0": "", "mac1": ""},
        {"device_sn": "DEV2", "sn": "SN2", "mac0": "", "mac1": ""},
    ]

    def claim():
        item = claims.pop(0)
        order.append("claim:" + item["device_sn"])
        return item

    def write_oem(item):
        order.append("write:" + item["device_sn"])

    task._claim_item = claim
    task._write_oem_item = write_oem
    started = []
    task._start_test = lambda ds: started.append(ds) or "T1"
    task._wait_test = lambda tid: (True, [], "")

    def wait_down():
        order.append("wait_down")
        assert updates["current_device_sn"] == "DEV2"
        return False                         # 旧板一直在，只跑一轮

    task._wait_for_ssh_down = wait_down
    con = mocker.MagicMock()
    mocker.patch("backend.services.interface_loop._db", return_value=con)
    mocker.patch("backend.services.idh_service.set_work_order_sn_claim")

    task._run()

    assert started == ["DEV1"]
    assert order == ["claim:DEV1", "write:DEV1", "claim:DEV2", "write:DEV2", "wait_down"]
    assert updates["current_device_sn"] == "DEV2"
    assert updates["current_step"] == "waiting_unplug"
