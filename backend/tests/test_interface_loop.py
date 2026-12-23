"""接口测试按工位循环：纯决策函数 + worker/API 冒烟测试。"""
import time

from backend.services.interface_loop import (
    InterfaceLoopManager, InterfaceLoopTask, decide_device_sn,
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
    mocker.patch.object(
        InterfaceLoopTask, "_read_device_sn",
        side_effect=RuntimeError("SSH 连接 10.255.255.1 失败"))

    mgr = InterfaceLoopManager()
    task = mgr.create({
        "station_no": 1, "station_ip": "10.255.255.1",
        "test_type": "se13_interface_test", "product_model": "SE13",
        "sn_same_retries": 3, "sn_same_wait_seconds": 1,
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
    assert row["current_step"] == "error"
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
    task._read_device_sn = lambda: "DEV1"
    task._wait_for_new_sn = lambda ds: ("continue", ds)
    return task


def test_loop_stops_after_failed_round(mocker):
    task = _bare_task()
    updates = {}
    task._update = lambda **kw: updates.update(kw)
    task._start_test = lambda ds: "T1"
    task._wait_test = lambda tid: (False, ["USB检查: fail"], "err")
    con = mocker.MagicMock()
    mocker.patch("backend.services.interface_loop._db", return_value=con)

    task._run()

    assert updates["status"] == "stopped"
    assert updates["last_result"] == "fail"
    assert updates["current_test_id"] == "T1"   # 详情中间栏保留失败结果
    assert updates["current_step"] == "failed"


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

    task._run()

    assert started == ["DEV1"]                   # 只跑一轮
    assert updates["current_test_id"] == "T1"    # 结果留在详情
    assert updates["last_result"] == "pass"
    assert "status" not in updates or updates["status"] != "stopped"
