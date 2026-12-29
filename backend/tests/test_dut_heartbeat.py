"""DUT 心跳：agent config.txt serverip/routeip、UDP listener 600ms 离线、
换板/同板重启判定、TCP 22 快速回退、SN 自然序与 used 预占回滚。"""
import importlib.util
import socket
import threading
import time
from pathlib import Path

import pytest

from backend.services.production import dut_heartbeat as hb
from backend.services.production import station_loop


def _load_agent():
    root = Path(__file__).resolve().parents[2]
    p = root / "data" / "SM13_test_files" / "dut_heartbeat_agent.py"
    spec = importlib.util.spec_from_file_location("dut_hb_agent", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_agent_reads_serverip_then_routeip(tmp_path):
    mod = _load_agent()
    cfg = tmp_path / "config.txt"
    cfg.write_text("routeip=10.0.0.1\neth1ip=10.0.0.65\n", encoding="utf-8")
    assert mod.read_server_ip([str(cfg)]) == ("10.0.0.1", "routeip")
    cfg.write_text("serverip=10.80.40.1\nrouteip=10.0.0.1\n", encoding="utf-8")
    assert mod.read_server_ip([str(cfg)]) == ("10.80.40.1", "serverip")
    assert mod.read_server_ip([str(cfg)], cli_server="10.9.9.9")[0] == "10.80.40.1"
    empty = tmp_path / "empty.txt"
    empty.write_text("ipaddr=10.0.0.3\n", encoding="utf-8")
    assert mod.read_server_ip([str(empty)]) == ("", "")
    assert mod.read_server_ip([str(empty)], cli_server="10.9.9.9") == (
        "10.9.9.9", "cli")


def test_agent_sends_valid_packet_over_udp(tmp_path):
    mod = _load_agent()
    cfg = tmp_path / "config.txt"
    cfg.write_text("serverip=127.0.0.1\n", encoding="utf-8")
    received = []

    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.settimeout(2)

    def listen():
        try:
            data, addr = srv.recvfrom(2048)
            received.append((data, addr))
        except Exception:
            pass

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    # 直接构造 args 并发送一包（--once），避免依赖本机 config 路径
    class A:
        port = 0
        test_id = "tid-1"
        task_id = "task-1"
        line = "SM13"
        device_sn = "DEV-SN-1"
        boot_id = "boot-1"
        token = "tok"
    mod.read_server_ip = lambda cfg_files=None, cli_server="": ("127.0.0.1", "test")
    mod.read_boot_id = lambda provided="": "boot-1"
    mod.read_board_uid = lambda: "uid-1"
    mod.read_mac = lambda: "AA:BB:CC:DD:EE:FF"
    pkt = mod.build_packet(A, 7, "127.0.0.1", "test")
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv_sock.sendto(__import__("json").dumps(pkt).encode(), ("127.0.0.1", port))
    srv_sock.close()
    t.join(3)
    srv.close()
    assert received
    pkt2 = hb.parse_packet(received[0][0], token="tok")
    assert pkt2["magic"] == hb.MAGIC
    assert pkt2["device_sn"] == "DEV-SN-1"
    assert pkt2["boot_id"] == "boot-1"
    assert pkt2["board_uid"] == "uid-1"
    assert pkt2["token"] == "tok"


def test_parse_packet_rejects_bad_magic_or_token():
    raw = '{"magic":"BAD","test_id":"t","device_sn":"s"}'
    assert hb.parse_packet(raw) is None
    ok = '{"magic":"PT_HB1","test_id":"t","device_sn":"s","token":"abc"}'
    assert hb.parse_packet(ok, token="abc")
    assert hb.parse_packet(ok, token="other") is None


def test_store_offline_after_600ms_and_udp_loss():
    now = [100.0]
    store = hb.HeartbeatStore(clock=lambda: now[0])
    pkt = {"magic": hb.MAGIC, "test_id": "t1", "device_sn": "SN1",
           "boot_id": "b1", "board_uid": "u1", "mac": "A", "seq": 1, "ts": 0}
    assert store.ingest(pkt, addr="10.0.0.5")
    assert store.get("t1")["online"] is True
    now[0] = 100.3  # 丢 1-2 包仍在 600ms 内 -> 在线
    assert store.get("t1")["online"] is True
    now[0] = 100.7  # 超过 600ms 无包 -> 离线
    rec = store.get("t1")
    assert rec["online"] is False
    assert rec["age"] >= 0.6


def test_listener_loopback_receives_packet():
    listener = hb.HeartbeatListener(port=0, bind="127.0.0.1", token="tok")
    assert listener.start()
    try:
        port = listener._sock.getsockname()[1]
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        payload = ('{"magic":"PT_HB1","test_id":"t-udp","line":"SM13",'
                   '"device_sn":"D1","boot_id":"b1","board_uid":"u1",'
                   '"mac":"AA","seq":1,"ts":1,"token":"tok"}')
        s.sendto(payload.encode(), ("127.0.0.1", port))
        s.close()
        deadline = time.time() + 4
        rec = None
        while time.time() < deadline:
            rec = listener.store.get("t-udp")
            if rec:
                break
            time.sleep(0.02)
        assert rec and rec["device_sn"] == "D1" and rec["online"]
    finally:
        listener.stop()


def test_classify_board_change_rules():
    old = {"device_sn": "SN1", "board_uid": "U1", "mac": "AA", "boot_id": "B1"}
    assert hb.classify_board_change(
        old, dict(old, device_sn="SN2")) == "new_board"
    assert hb.classify_board_change(
        old, dict(old, board_uid="U2")) == "new_board"
    assert hb.classify_board_change(
        old, dict(old, mac="BB")) == "new_board"
    assert hb.classify_board_change(
        old, dict(old, boot_id="B2")) == "same_board_reboot"
    assert hb.classify_board_change(old, dict(old)) == "same_board"
    # device_sn 缺失：用硬件 UID/MAC 兜底
    old2 = {"board_uid": "U1", "mac": "AA", "boot_id": "B1"}
    assert hb.classify_board_change(
        old2, {"board_uid": "U1", "mac": "AA", "boot_id": "B2"}) == "same_board_reboot"
    assert hb.classify_board_change(
        old2, {"board_uid": "U2", "mac": "AA", "boot_id": "B2"}) == "new_board"
    # 都没有身份 -> fail-safe unknown
    assert hb.classify_board_change({}, {}) == "unknown"
    assert hb.classify_board_change(old, {}) == "unknown"


def _hb_task(mocker):
    task = object.__new__(station_loop.StationTask)
    task.cfg = {"current_test_id": "tid-hb"}
    task._stop = mocker.Mock()
    task._stop.is_set.return_value = False
    task._pause = mocker.Mock()
    task._pause.is_set.return_value = False
    task._tcp_fail_count = 0
    task._log = lambda msg: None
    task._update = lambda **kw: None
    task._fast_tcp_probe = mocker.Mock(return_value=False)
    task._read_board_identity = mocker.Mock(return_value={})
    return task


def _install_listener(mocker, token=""):
    listener = hb.HeartbeatListener(port=0, bind="127.0.0.1", token=token)
    store = listener.store
    mocker.patch.object(hb, "get_heartbeat_listener",
                        lambda start=True: listener)
    mocker.patch.object(hb, "heartbeat_config",
                        lambda cfg=None: {"enabled": True, "port": 0,
                                          "grace_seconds": 0.6,
                                          "token": token})
    return listener, store


def test_wait_heartbeat_fast_power_off_then_new_board(mocker):
    task = _hb_task(mocker)
    listener, store = _install_listener(mocker)
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb", "device_sn": "NEW-SN",
                  "boot_id": "B9", "board_uid": "U9", "mac": "BB", "seq": 2},
                 addr="10.0.0.5", token="")
    mocker.patch("backend.services.production.station_loop.time.sleep")
    outcome, ident = task._wait_for_board_power_off(
        "10.0.0.5", 5, old_identity=old)
    assert outcome == "new_board"
    assert ident["device_sn"] == "NEW-SN"


def test_wait_heartbeat_same_board_still_online_does_not_advance(mocker):
    """同一块板仍心跳在线（未断电）→ 等待超时，不进入下一轮。"""
    task = _hb_task(mocker)
    listener, store = _install_listener(mocker)
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb", "device_sn": "OLD-SN",
                  "boot_id": "B2", "board_uid": "U1", "mac": "AA", "seq": 2},
                 addr="10.0.0.5", token="")
    # 心跳持续在线：每次 sleep 推进时间到超时
    t = [time.time()]
    mocker.patch("backend.services.production.station_loop.time.time",
                 side_effect=lambda: t.__setitem__(0, t[0] + 5) or t[0])
    mocker.patch("backend.services.production.station_loop.time.sleep")
    outcome, _ = task._wait_for_board_power_off(
        "10.0.0.5", 1.0, old_identity=old)
    assert outcome == "timeout"


def test_wait_heartbeat_offline_same_device_sn_reboot_advances(mocker):
    """同 device_sn 断电离线后重新心跳上线 → 按下一台处理（不拦截）。"""
    task = _hb_task(mocker)
    listener, store = _install_listener(mocker)
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    tick = [100.0]
    store._clock = lambda: tick[0]
    # 旧心跳最后出现在 100，当前 105 -> 已过期（判离线）
    store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb", "device_sn": "OLD-SN",
                  "boot_id": "B1", "board_uid": "U1", "mac": "AA", "seq": 1},
                 addr="10.0.0.5", token="", now=100.0)
    tick[0] = 105.0
    slept = []

    def fake_sleep(_s):
        slept.append(_s)
        if len(slept) == 1:
            # 离线后重新上线（同 device_sn，boot_id 变化）
            tick[0] = 106.0
            store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb",
                          "device_sn": "OLD-SN", "boot_id": "B2",
                          "board_uid": "U1", "mac": "AA", "seq": 2},
                         addr="10.0.0.5", token="", now=106.0)
    mocker.patch("backend.services.production.station_loop.time.sleep",
                 side_effect=fake_sleep)
    outcome, ident = task._wait_for_board_power_off(
        "10.0.0.5", 5, old_identity=old)
    assert outcome == "new_board"
    assert ident["device_sn"] == "OLD-SN"


def test_wait_heartbeat_offline_then_ssh_identity_confirms_new_board(mocker):
    task = _hb_task(mocker)
    listener, store = _install_listener(mocker)
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    # 心跳已过期（旧板断电）；新板经 TCP/SSH 身份确认 DEVICE_SN 变化
    store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb", "device_sn": "OLD-SN",
                  "boot_id": "B1", "board_uid": "U1", "mac": "AA", "seq": 1},
                 addr="10.0.0.5", token="", now=time.monotonic() - 5.0)
    task._fast_tcp_probe = mocker.Mock(return_value=True)
    task._read_board_identity = mocker.Mock(
        return_value={"device_sn": "NEW-SN", "boot_id": "B3",
                      "board_uid": "U3", "mac": "CC"})
    mocker.patch("backend.services.production.station_loop.time.sleep")
    outcome, ident = task._wait_for_board_power_off(
        "10.0.0.5", 5, old_identity=old)
    assert outcome == "new_board"
    assert ident["device_sn"] == "NEW-SN"


def test_wait_heartbeat_offline_same_board_reboot_via_ssh_advances(mocker):
    task = _hb_task(mocker)
    listener, store = _install_listener(mocker)
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb", "device_sn": "OLD-SN",
                  "boot_id": "B1", "board_uid": "U1", "mac": "AA", "seq": 1},
                 addr="10.0.0.5", token="", now=time.monotonic() - 5.0)
    task._fast_tcp_probe = mocker.Mock(return_value=True)
    task._read_board_identity = mocker.Mock(
        return_value={"device_sn": "OLD-SN", "boot_id": "B2",
                      "board_uid": "U1", "mac": "AA"})
    mocker.patch("backend.services.production.station_loop.time.sleep")
    outcome, _ = task._wait_for_board_power_off(
        "10.0.0.5", 5, old_identity=old)
    assert outcome == "new_board"


def test_wait_tcp_fallback_needs_two_consecutive_failures(mocker):
    task = _hb_task(mocker)
    # 无心跳 listener / 无心跳包
    mocker.patch.object(hb, "get_heartbeat_listener",
                        lambda start=True: None)
    mocker.patch.object(hb, "heartbeat_config",
                        lambda cfg=None: {"enabled": False})
    mocker.patch("backend.services.production.station_loop.time.sleep")
    seq = [True, False, True, False, True, False]
    task._fast_tcp_probe = mocker.Mock(
        side_effect=lambda *a, **k: seq.pop(0) if seq else True)
    task._read_board_identity = mocker.Mock(
        return_value={"device_sn": "OLD-SN", "boot_id": "B1",
                      "board_uid": "U1", "mac": "AA"})
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    outcome, _ = task._wait_for_board_power_off(
        "10.0.0.5", 1.0, old_identity=old)
    # 单次失败不算离线（旧板仍在线/恢复），不会盲目换板
    assert task._fast_tcp_probe.call_count >= 2
    assert outcome in ("timeout", "same_board", "unknown")


def test_pick_next_natural_sn_order_and_idh_pairs_fallback(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = __import__("sqlite3").connect(str(tmp_path / "results.db"))
    con.execute("CREATE TABLE oem_sn_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,status TEXT,batch TEXT)")
    con.execute("CREATE TABLE oem_mac_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,mac0 TEXT,mac1 TEXT,status TEXT,batch TEXT)")
    con.execute("CREATE TABLE idh_pairs"
                "(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,mac0 TEXT,mac1 TEXT,batch TEXT)")
    # id 顺序故意乱序：SN10 先入库，SN2 后入库
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SM13','SN10','D10','unused','IDH-W1')")
    con.execute("INSERT INTO oem_sn_pool VALUES(2,'SM13','SN2','D2','unused','IDH-W1')")
    con.execute("INSERT INTO oem_mac_pool VALUES(1,'SM13','M10','M10B','unused','IDH-W1')")
    con.execute("INSERT INTO oem_mac_pool VALUES(2,'SM13','M2','M2B','unused','IDH-W1')")
    con.commit()
    con.close()
    sn, mac = station_loop.StationTask._pick_next("SM13", "IDH-W1")
    assert sn["sn0"] == "SN2"
    assert mac["mac0"] == "M2"

    # idh_pairs 回退也按 SN 自然序（不按 ip.id）
    con = __import__("sqlite3").connect(str(tmp_path / "results.db"))
    con.execute("UPDATE oem_sn_pool SET batch='OTHER'")
    con.execute("INSERT INTO idh_pairs(id,line,sn0,mac0,mac1,batch) "
                "VALUES(1,'SM13','SN10','M10','M10B','IDH-W1')")
    con.execute("INSERT INTO idh_pairs(id,line,sn0,mac0,mac1,batch) "
                "VALUES(2,'SM13','SN2','M2','M2B','IDH-W1')")
    con.commit()
    con.close()
    sn2, mac2 = station_loop.StationTask._pick_next("SM13", "IDH-W1")
    assert sn2["sn0"] == "SN2"
    assert mac2["mac0"] == "M2"


def test_recover_releases_unburned_used_keeps_burned(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = __import__("sqlite3").connect(str(tmp_path / "results.db"))
    con.row_factory = __import__("sqlite3").Row
    con.execute("CREATE TABLE oem_sn_pool(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,"
                "status TEXT,batch TEXT,reserved_at TEXT,reserve_token TEXT)")
    con.execute("CREATE TABLE oem_mac_pool(id INTEGER PRIMARY KEY,line TEXT,mac0 TEXT,mac1 TEXT,"
                "status TEXT,batch TEXT,reserved_at TEXT,reserve_token TEXT)")
    con.execute("CREATE TABLE oem_bindings(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,"
                "mac0 TEXT,mac1 TEXT,result TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SM13','SN1','D1','used','',NULL,NULL)")
    con.execute("INSERT INTO oem_sn_pool VALUES(2,'SM13','SN2','D2','used','',NULL,NULL)")
    con.execute("INSERT INTO oem_mac_pool VALUES(1,'SM13','M1','M1B','used','',NULL,NULL)")
    con.execute("INSERT INTO oem_mac_pool VALUES(2,'SM13','M2','M2B','used','',NULL,NULL)")
    # SN2 已烧 OEM（binding pass）→ 保持 used
    con.execute("INSERT INTO oem_bindings(line,sn0,sn1,mac0,mac1,result) "
                "VALUES('SM13','SN2','D2','M2','M2B','pass')")
    con.commit()

    # 未烧 & last_result!=pass 的 SN1/M1 -> 释放回 unused
    station_loop._release_unburned_used(con, {
        "current_sn_id": 1, "current_mac_id": 1, "last_result": "fail"})
    con.commit()
    # 已烧 SN2/M2 -> 保持 used
    station_loop._release_unburned_used(con, {
        "current_sn_id": 2, "current_mac_id": 2, "last_result": ""})
    con.commit()
    rows = dict(con.execute("SELECT id,status FROM oem_sn_pool").fetchall())
    macs = dict(con.execute("SELECT id,status FROM oem_mac_pool").fetchall())
    con.close()
    assert rows[1] == "unused" and macs[1] == "unused"
    assert rows[2] == "used" and macs[2] == "used"


def test_pause_releases_unburned_used_preclaim(tmp_path, mocker):
    """pause 时：未烧 OEM 且未 PASS 的预占 used 号回 unused；已烧保持 used。"""
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = __import__("sqlite3").connect(str(tmp_path / "results.db"))
    con.row_factory = __import__("sqlite3").Row
    con.execute("CREATE TABLE oem_sn_pool(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,"
                "status TEXT,batch TEXT,reserved_at TEXT,reserve_token TEXT)")
    con.execute("CREATE TABLE oem_mac_pool(id INTEGER PRIMARY KEY,line TEXT,mac0 TEXT,mac1 TEXT,"
                "status TEXT,batch TEXT,reserved_at TEXT,reserve_token TEXT)")
    con.execute("CREATE TABLE oem_bindings(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,"
                "mac0 TEXT,mac1 TEXT,result TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SM13','SN1','D1','used','',NULL,NULL)")
    con.execute("INSERT INTO oem_mac_pool VALUES(1,'SM13','M1','M1B','used','',NULL,NULL)")
    con.commit()
    con.close()

    task = object.__new__(station_loop.StationTask)
    task.task_id = "t-pause"
    task.cfg = {"line": "SM13", "current_sn_id": 1, "current_mac_id": 1,
                "last_result": "", "current_flow_id": ""}
    task._pause = __import__("threading").Event()
    task._resume = __import__("threading").Event()
    task._current_flow_id = ""
    task._update = lambda **kw: task.cfg.update(kw)
    task._log = lambda msg: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {"id": "t-pause"}
    task.pause()

    con = __import__("sqlite3").connect(str(tmp_path / "results.db"))
    sn = con.execute("SELECT status FROM oem_sn_pool WHERE id=1").fetchone()[0]
    mac = con.execute("SELECT status FROM oem_mac_pool WHERE id=1").fetchone()[0]
    con.close()
    assert sn == "unused" and mac == "unused"
    assert task._pause.is_set()


def test_confirm_board_swap_sets_one_shot_flag(mocker):
    task = object.__new__(station_loop.StationTask)
    task.task_id = "t-swap"
    task.cfg = {}
    task._board_swap_confirmed = False
    task._pause = __import__("threading").Event()
    task._resume = __import__("threading").Event()
    task._pause.set()
    task._thread = mocker.Mock()
    task._thread.is_alive.return_value = True
    task._update = lambda **kw: task.cfg.update(kw)
    task._log = lambda msg: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {"id": "t-swap"}
    task.confirm_board_swap()
    assert task._board_swap_confirmed is True
    assert not task._pause.is_set()
    assert task._resume.is_set()


def test_confirm_board_swap_api_route_registered():
    from backend.api import production_api
    paths = [getattr(r, "path", "") for r in production_api.router.routes]
    assert "/api/v1/production/loop/tasks/{task_id}/confirm-board-swap" in paths


def test_agent_start_prefers_python_and_falls_back_shell(tmp_path, mocker):
    """DUT 有 python3 → python agent；无 python3 → shell /dev/udp 回退。"""
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    for line in ("SM13", "SE13"):
        d = tmp_path / f"{line}_test_files"
        d.mkdir(parents=True, exist_ok=True)
        (d / "dut_heartbeat_agent.py").write_text("print(1)\n", encoding="utf-8")
        (d / "dut_heartbeat_agent.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    # cfg 用 SM13（找不到则回退 SM13_test_files）
    cmds = []

    def ssh_py(cmd):
        cmds.append(cmd)
        if "command -v python3" in cmd:
            return "yes"
        return ""

    res = hb.start_agent_on_dut(ssh_py, "SM13", "t1", task_id="task1",
                                device_sn="D1")
    assert res["ok"] and res["kind"] == "python"
    assert any("dut_heartbeat_agent.py" in c or "pt_heartbeat_agent.py" in c
               for c in cmds)
    assert any("nohup setsid python3" in c for c in cmds)

    cmds.clear()

    def ssh_sh(cmd):
        cmds.append(cmd)
        if "command -v python3" in cmd:
            return "no"
        return ""

    res2 = hb.start_agent_on_dut(ssh_sh, "SM13", "t1", task_id="task1",
                                 device_sn="D1")
    assert res2["ok"] and res2["kind"] == "shell_udp"
    assert any("nohup setsid bash" in c for c in cmds)
    # 清理命令同时清 python 与 shell agent
    stop = hb.agent_stop_command()
    assert "pt_heartbeat_agent.py" in stop and "pt_heartbeat_agent.sh" in stop
    assert "pkill -f" in stop


def test_agent_start_failure_returns_error_for_tcp_fallback(tmp_path, mocker):
    """agent 启动失败（SSH 失败/脚本缺失）→ ok=False，不抛异常，由调用方回退 TCP。"""
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)

    def ssh_fail(cmd):
        if "command -v python3" in cmd:
            return "yes"
        return "[ssh 失败] connect timeout"

    res = hb.start_agent_on_dut(ssh_fail, "SM13", "t1", device_sn="D1")
    assert res["ok"] is False
    assert res["error"]


def test_wait_offline_then_online_with_unknown_identity_advances(mocker):
    """按最新口径：unknown 身份缺失不暂停；离线后重新在线（SSH 可达）即可继续下一轮。"""
    task = _hb_task(mocker)
    listener, store = _install_listener(mocker)
    old = {"device_sn": "OLD-SN", "boot_id": "B1", "board_uid": "U1", "mac": "AA"}
    # 旧心跳过期（判离线）
    store.ingest({"magic": hb.MAGIC, "test_id": "tid-hb", "device_sn": "OLD-SN",
                  "boot_id": "B1", "board_uid": "U1", "mac": "AA", "seq": 1},
                 addr="10.0.0.5", token="", now=time.monotonic() - 5.0)
    task._fast_tcp_probe = mocker.Mock(return_value=True)
    task._read_board_identity = mocker.Mock(return_value={})  # 身份读不到
    mocker.patch("backend.services.production.station_loop.time.sleep")
    outcome, ident = task._wait_for_board_power_off(
        "10.0.0.5", 5, old_identity=old)
    assert outcome == "new_board"
    assert ident == {}
