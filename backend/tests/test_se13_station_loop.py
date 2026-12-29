"""SE13 工位循环产测：OEM 字段、无 MAC 取号、创建时预生成 oem_<IP>.bin。"""
import json
import sqlite3

from backend.services.production import station_loop
from backend.services.production.oem_bin import build_oem_bin, parse_oem_bin
from backend.services.production.oem_text import line_fields


def _product():
    return {
        "product_type": "0x01",
        "module_type": "S64-A0-A3-10",
        "dts_type": "cv84x6_se13v1_32G",
        "product": "SE13",
        "chip": "CV84X6",
        "hw_version": "V1.0",
        "vender": "SOPHGO",
    }


def test_se13_oem_fields_zero_sn_and_mac():
    fields = line_fields("SE13", "SN0-SHOULD-NOT-WRITE", "HQDZTE0BFABBC0000",
                        "aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02", _product())
    parsed = parse_oem_bin(build_oem_bin(fields))

    assert parsed["SN"] == ""
    assert parsed["MAC0"] == "000000000000"
    assert parsed["MAC1"] == "000000000000"
    assert parsed["DEVICE_SN"] == "HQDZTE0BFABBC0000"
    assert parsed["DTS_TYPE"] == "cv84x6_se13v1_32G"
    assert parsed["PRODUCT"] == "SE13"


def test_se13_pick_next_does_not_require_mac(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    con.execute("CREATE TABLE oem_sn_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,status TEXT,batch TEXT)")
    con.execute("CREATE TABLE oem_mac_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,mac0 TEXT,mac1 TEXT,status TEXT,batch TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SE13','SN0','DEV1','unused','IDH-WO1')")
    con.commit()
    con.close()

    sn, mac = station_loop.StationTask._pick_next("SE13", "IDH-WO1")
    assert sn and sn["sn1"] == "DEV1"
    assert mac is None


def test_sm13_pick_next_still_requires_mac(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    con.execute("CREATE TABLE oem_sn_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,status TEXT,batch TEXT)")
    con.execute("CREATE TABLE oem_mac_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,mac0 TEXT,mac1 TEXT,status TEXT,batch TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SM13','SN0','DEV1','unused','IDH-WO1')")
    con.commit()
    con.close()

    assert station_loop.StationTask._pick_next("SM13", "IDH-WO1") == (None, None)


def test_loop_params_accepts_se13():
    from backend.api.production_api import LoopRequest, _loop_params
    p = _loop_params(LoopRequest(line="SE13", device_ip="10.0.0.5",
                                 server_ip="10.0.0.1"))
    assert p["line"] == "SE13"


def test_pregenerate_writes_zero_sn_mac_bin(tmp_path, mocker):
    task = object.__new__(station_loop.StationTask)
    task.cfg = {
        "line": "SE13", "station_ip": "10.0.0.5", "station_no": "5",
        "current_sn_id": 1,
        "tftp_root": str(tmp_path / "task_tftp"),
        "product_type": "0x01", "module_type": "S64-A0-A3-10",
        "dts_type": "cv84x6_se13v1_32G", "product": "SE13",
        "chip": "CV84X6", "hw_version": "V1.0",
    }
    task._reserved_sn = lambda: {
        "id": 1, "sn0": "SN0", "sn1": "HQDZTE0BFABBC0000",
        "status": "reserved",
    }
    task._batch = lambda: "IDH-WO1"
    task._log = lambda msg: None
    task._update = lambda **kw: None
    oem_dir = tmp_path / "oem"
    mocker.patch.object(station_loop, "OEM_TFTP_DIR", oem_dir)
    mocker.patch.object(station_loop, "load_config", return_value={})
    mocker.patch.object(station_loop.firmware_service, "package_dir", return_value=None)

    task.pregenerate_oem()

    path = oem_dir / "oem_10_0_0_5.bin"
    assert path.is_file()
    parsed = parse_oem_bin(path.read_bytes())
    assert parsed["SN"] == ""
    assert parsed["MAC0"] == "000000000000"
    assert parsed["MAC1"] == "000000000000"
    assert parsed["DEVICE_SN"] == "HQDZTE0BFABBC0000"


def test_se13_oem_check_only_verifies_device_sn(mocker):
    import threading
    from backend.services.production.flow_manager import FlowManager

    fm = object.__new__(FlowManager)
    fm._log = lambda *a, **k: None
    flow = {
        "params": {"line": "SE13", "sn0": "SN0", "sn1": "DEV1",
                   "mac0": "", "mac1": ""},
        "abort": threading.Event(),
    }
    svc = mocker.Mock()
    # 板上 SN/MAC 是出厂值，和平台不同也必须通过；只看 DEVICE_SN
    svc.read_device_oem.return_value = {
        "sn0": "FACTORY-SN", "sn1": "DEV1",
        "mac0": "aa:bb:cc:dd:ee:ff", "mac1": "aa:bb:cc:dd:ee:01",
    }
    mocker.patch("backend.services.oem_service.get_oem_service", return_value=svc)

    fm._ensure_oem_sn(flow, {}, "10.0.0.5", 1)  # 不抛异常即通过


def test_claim_first_sn_reserves_distinct_rows(tmp_path, mocker):
    from backend.config import Config
    from backend.services.oem_service import get_oem_service
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(station_loop, "OEM_TFTP_DIR", tmp_path / "tftp")
    mocker.patch.object(station_loop, "product_tftp_base", lambda: tmp_path / "Firmware")
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SE13','SN0','DEV0','unused','IDH-W1')")
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SE13','SN1','DEV1','unused','IDH-W1')")
        con.commit()
    finally:
        con.close()

    a = station_loop.StationTask._claim_first_sn("SE13", "IDH-W1")
    b = station_loop.StationTask._claim_first_sn("SE13", "IDH-W1")
    assert a and b
    assert a["id"] != b["id"]
    assert a["sn1"] != b["sn1"]

    con = svc._db()
    try:
        rows = con.execute(
            "SELECT status FROM oem_sn_pool WHERE id IN (?,?)",
            (a["id"], b["id"])).fetchall()
    finally:
        con.close()
    assert [r["status"] for r in rows] == ["used", "used"]


def test_create_se13_task_reserves_sn_before_pregenerate(tmp_path, mocker):
    from backend.config import Config
    from backend.services.oem_service import get_oem_service
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(station_loop, "OEM_TFTP_DIR", tmp_path / "tftp")
    mocker.patch.object(station_loop, "product_tftp_base", lambda: tmp_path / "Firmware")
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SE13','SN9','DEV9','unused','IDH-W9')")
        con.commit()
    finally:
        con.close()

    mocker.patch.object(station_loop.StationTask, "pregenerate_oem", lambda self: None)
    mocker.patch.object(station_loop.StationTask, "start", lambda self: None)
    mgr = station_loop.StationTaskManager()
    task = mgr.create({
        "line": "SE13", "station_ip": "10.0.0.9",
        "server_ip": "10.0.0.1", "firmware": "tftp",
        "wo_no": "W9",
    })
    assert task["current_sn_id"]
    assert task["current_sn"] == "SN9"
    con = svc._db()
    try:
        row = con.execute("SELECT status FROM oem_sn_pool WHERE id=?",
                          (task["current_sn_id"],)).fetchone()
    finally:
        con.close()
    assert row["status"] == "used"


def test_task_tftp_root_is_per_product(tmp_path, mocker):
    fw = tmp_path / "data" / "Firmware"
    global_tftp = tmp_path / "tftp"
    fw.mkdir(parents=True)
    mocker.patch.object(station_loop, "OEM_TFTP_DIR", global_tftp)
    mocker.patch.object(station_loop, "product_tftp_base", lambda: fw)

    product = station_loop.task_tftp_root("SE13", "")
    assert product == fw / "SE13"          # data/Firmware/SE13，不是 /data/tftp/SE13
    assert product.is_dir()

    # 页面传全局共享目录时也落到产品目录
    assert station_loop.task_tftp_root("SE13", str(global_tftp)) == fw / "SE13"
    assert station_loop.task_tftp_root("SM13", str(global_tftp)) == fw / "SM13"

    custom = station_loop.task_tftp_root("SE13", str(tmp_path / "custom"))
    assert custom == (tmp_path / "custom").resolve()
    assert custom.is_dir()


def test_tftp_resolve_falls_back_to_firmware_package(tmp_path):
    from backend.services.production.tftp_server import TFTPServer

    prod = tmp_path / "SE13"
    pkg = tmp_path / "pkg"
    prod.mkdir()
    pkg.mkdir()
    (prod / "oem_10_0_0_5.bin").write_bytes(b"\0" * 512)
    (pkg / "boot.scr").write_bytes(b"boot")

    server = TFTPServer()
    server.set_root(prod)
    server.set_extra_root(pkg)

    assert server._resolve("oem_10_0_0_5.bin") == prod / "oem_10_0_0_5.bin"
    assert server._resolve("boot.scr") == pkg / "boot.scr"
    assert server._resolve("missing.bin") is None


def _se13_flow(sn1="DEV1"):
    return {"params": {"line": "SE13", "sn0": "SN0", "sn1": sn1,
                       "mac0": "", "mac1": ""}}


def test_se13_oem_check_retries_20s_three_times_then_fails(mocker):
    from backend.services.production.flow_manager import FlowManager

    fm = object.__new__(FlowManager)
    fm._log = lambda *a, **k: None
    mocker.patch.object(fm, "_should_stop", return_value=False)
    svc = mocker.Mock()
    svc.read_device_oem.return_value = {"sn0": "X", "sn1": "OTHER",
                                        "mac0": "", "mac1": ""}
    mocker.patch("backend.services.oem_service.get_oem_service", return_value=svc)
    sleep = mocker.patch("backend.services.production.flow_manager.time.sleep")

    import pytest
    with pytest.raises(RuntimeError, match="OEM 检查失败"):
        fm._ensure_oem_sn(_se13_flow(), {}, "10.0.0.5", 1)

    # 首次 + 3 次重试，三次等待都是 20 秒
    assert svc.read_device_oem.call_count == 4
    assert [c.args[0] for c in sleep.call_args_list] == [20, 20, 20]


def test_se13_oem_check_passes_after_reconnect(mocker):
    from backend.services.production.flow_manager import FlowManager

    fm = object.__new__(FlowManager)
    fm._log = lambda *a, **k: None
    mocker.patch.object(fm, "_should_stop", return_value=False)
    svc = mocker.Mock()
    svc.read_device_oem.side_effect = [
        {"sn0": "X", "sn1": "OTHER", "mac0": "", "mac1": ""},
        {"sn0": "X", "sn1": "DEV1", "mac0": "", "mac1": ""},
    ]
    mocker.patch("backend.services.oem_service.get_oem_service", return_value=svc)
    sleep = mocker.patch("backend.services.production.flow_manager.time.sleep")

    fm._ensure_oem_sn(_se13_flow(), {}, "10.0.0.5", 1)

    assert svc.read_device_oem.call_count == 2
    assert [c.args[0] for c in sleep.call_args_list] == [20]


def test_flow_reports_identity_after_ssh_ready(mocker):
    from backend.services.production.flow_manager import FlowManager

    fm = object.__new__(FlowManager)
    fm._log = lambda *a, **k: None
    flow = {"params": {"line": "SE13", "wo_no": "WO1", "test_code": "ABCD1234"}}
    sync = mocker.patch(
        "backend.services.idh_service.sync_device_identity",
        return_value={"updated": 1, "skipped": 0, "wo_no": "WO1"})

    fm._report_identity(flow, "10.0.0.5")

    sync.assert_called_once_with("10.0.0.5", "WO1", "ABCD1234", "SE13")
    assert flow["identity"]["updated"] == 1


def test_flow_identity_failure_does_not_break_test(mocker):
    from backend.services.production.flow_manager import FlowManager

    fm = object.__new__(FlowManager)
    logs = []
    fm._log = lambda flow, msg: logs.append(msg)
    flow = {"params": {"line": "SE13", "wo_no": "WO1", "test_code": "ABCD1234"}}
    mocker.patch("backend.services.idh_service.sync_device_identity",
                 side_effect=RuntimeError("IDH down"))

    fm._report_identity(flow, "10.0.0.5")  # 不抛异常

    assert any("身份回传异常" in x for x in logs)


def test_claim_first_pair_distinct_for_sm13(tmp_path, mocker):
    from backend.config import Config
    from backend.services.oem_service import get_oem_service
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SM13','SN0','DEV0','unused','IDH-W1')")
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SM13','SN1','DEV1','unused','IDH-W1')")
        con.execute("INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) "
                    "VALUES('SM13','M0','M0B','unused','IDH-W1')")
        con.execute("INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) "
                    "VALUES('SM13','M1','M1B','unused','IDH-W1')")
        con.commit()
    finally:
        con.close()

    sn_a, mac_a = station_loop.StationTask._claim_first_pair("SM13", "IDH-W1")
    sn_b, mac_b = station_loop.StationTask._claim_first_pair("SM13", "IDH-W1")

    assert sn_a and mac_a and sn_b and mac_b
    assert sn_a["id"] != sn_b["id"]
    assert mac_a["id"] != mac_b["id"]
    con = svc._db()
    try:
        sn_status = [r["status"] for r in con.execute(
            "SELECT status FROM oem_sn_pool WHERE id IN (?,?)",
            (sn_a["id"], sn_b["id"]))]
        mac_status = [r["status"] for r in con.execute(
            "SELECT status FROM oem_mac_pool WHERE id IN (?,?)",
            (mac_a["id"], mac_b["id"]))]
    finally:
        con.close()
    assert sn_status == ["used", "used"]
    assert mac_status == ["used", "used"]


def test_create_sm13_task_preclaims_pair(tmp_path, mocker):
    from backend.config import Config
    from backend.services.oem_service import get_oem_service
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(station_loop, "OEM_TFTP_DIR", tmp_path / "tftp")
    mocker.patch.object(station_loop, "product_tftp_base", lambda: tmp_path / "Firmware")
    mocker.patch.object(station_loop, "load_config", return_value={})
    mocker.patch.object(station_loop.firmware_service, "package_dir", return_value=None)
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SM13','SN9','DEV9','unused','IDH-W9')")
        con.execute("INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) "
                    "VALUES('SM13','E0A509030E6A','E0A509030E6B','unused','IDH-W9')")
        con.commit()
    finally:
        con.close()

    mocker.patch.object(station_loop.StationTask, "start", lambda self: None)
    mgr = station_loop.StationTaskManager()
    task = mgr.create({
        "line": "SM13", "station_ip": "10.0.0.9",
        "server_ip": "10.0.0.1", "firmware": "tftp",
        "wo_no": "W9", "product_type": "0x16",
        "module_type": "S64-N3-83-10",
        "dts_type": "cv84x6_sm13v1_32G",
        "product": "SM13", "chip": "CV84X6", "hw_version": "V1.0",
    })
    assert task["current_sn_id"] and task["current_mac_id"]
    assert task["current_sn"] == "SN9"
    assert task["current_mac"] == "E0A509030E6A"
    con = svc._db()
    try:
        sn = con.execute("SELECT status FROM oem_sn_pool WHERE id=?",
                         (task["current_sn_id"],)).fetchone()
        mac = con.execute("SELECT status FROM oem_mac_pool WHERE id=?",
                          (task["current_mac_id"],)).fetchone()
    finally:
        con.close()
    assert sn["status"] == "used"
    assert mac["status"] == "used"

    # 创建时就生成 oem_<IP>.bin，内容含本轮 SN/MAC
    oem = tmp_path / "Firmware" / "SM13" / "oem_10_0_0_9.bin"
    assert oem.is_file()
    parsed = parse_oem_bin(oem.read_bytes())
    assert parsed["SN"] == "SN9"
    assert parsed["DEVICE_SN"] == "DEV9"
    assert parsed["MAC0"] == "e0a509030e6a"


def _seed_used_pair(tmp_path, mocker):
    from backend.config import Config
    from backend.services.oem_service import get_oem_service
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        con.execute("INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                    "VALUES('SE13','SN9','DEV9','used','IDH-W9')")
        con.execute("INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) "
                    "VALUES('SE13','M9','M9B','used','IDH-W9')")
        con.commit()
        sn_id = con.execute("SELECT id FROM oem_sn_pool").fetchone()[0]
        mac_id = con.execute("SELECT id FROM oem_mac_pool").fetchone()[0]
    finally:
        con.close()
    return svc, sn_id, mac_id


def test_cancel_releases_unpassed_preclaimed_pair(tmp_path, mocker):
    svc, sn_id, mac_id = _seed_used_pair(tmp_path, mocker)
    task = object.__new__(station_loop.StationTask)
    task.cfg = {"current_sn_id": sn_id, "current_mac_id": mac_id,
                "last_result": ""}
    task._release_claims()

    con = svc._db()
    try:
        sn = con.execute("SELECT status FROM oem_sn_pool WHERE id=?", (sn_id,)).fetchone()
        mac = con.execute("SELECT status FROM oem_mac_pool WHERE id=?", (mac_id,)).fetchone()
    finally:
        con.close()
    assert sn["status"] == "unused"
    assert mac["status"] == "unused"


def test_cancel_keeps_used_pair_after_pass(tmp_path, mocker):
    svc, sn_id, mac_id = _seed_used_pair(tmp_path, mocker)
    task = object.__new__(station_loop.StationTask)
    task.cfg = {"current_sn_id": sn_id, "current_mac_id": mac_id,
                "last_result": "pass"}
    task._release_claims()

    con = svc._db()
    try:
        sn = con.execute("SELECT status FROM oem_sn_pool WHERE id=?", (sn_id,)).fetchone()
        mac = con.execute("SELECT status FROM oem_mac_pool WHERE id=?", (mac_id,)).fetchone()
    finally:
        con.close()
    assert sn["status"] == "used"
    assert mac["status"] == "used"


def test_delete_force_releases_used_sn_mac(tmp_path, mocker):
    import sqlite3
    from backend.config import Config
    from backend.services.production.station_loop import StationTask

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(tmp_path / "results.db")
    for table in ("oem_sn_pool", "oem_mac_pool"):
        con.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, status TEXT, "
                    "reserve_token TEXT, reserved_at TEXT)")
        con.execute(f"INSERT INTO {table}(id,status) VALUES(1,'used')")
    con.commit()
    con.close()

    task = object.__new__(StationTask)
    task.task_id = "t1"
    task.cfg = {"current_sn_id": 1, "current_mac_id": 1, "last_result": "pass"}
    task._log = lambda msg: None

    # 普通取消：已通过的任务保留 used
    task._release_claims()
    con = sqlite3.connect(tmp_path / "results.db")
    try:
        assert con.execute("SELECT status FROM oem_sn_pool WHERE id=1").fetchone()[0] == "used"
    finally:
        con.close()

    # 删除任务：force 释放 used 的 SN 和 MAC
    task._release_claims(force=True)
    con = sqlite3.connect(tmp_path / "results.db")
    try:
        assert con.execute("SELECT status FROM oem_sn_pool WHERE id=1").fetchone()[0] == "unused"
        assert con.execute("SELECT status FROM oem_mac_pool WHERE id=1").fetchone()[0] == "unused"
    finally:
        con.close()


def test_oem_burned_detection_keeps_claims_on_failure(tmp_path, mocker):
    import sqlite3
    from backend.config import Config
    from backend.services.production.station_loop import StationTask

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(tmp_path / "results.db")
    con.execute("CREATE TABLE oem_sn_pool(id INTEGER PRIMARY KEY, sn0 TEXT, sn1 TEXT)")
    con.execute("CREATE TABLE oem_mac_pool(id INTEGER PRIMARY KEY, mac0 TEXT, mac1 TEXT)")
    con.execute("CREATE TABLE oem_bindings(sn0 TEXT, sn1 TEXT, mac0 TEXT, mac1 TEXT, "
                "result TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SN1','DEV1')")
    con.execute("INSERT INTO oem_mac_pool VALUES(1,'e0a509030e97','e0a509030e33')")
    con.commit()
    con.close()

    task = object.__new__(StationTask)
    task.cfg = {"current_sn_id": 1, "current_mac_id": 1, "last_result": ""}
    assert task._oem_burned_for_current() is False

    # OEM 检查失败（fail 且没有 binding）→ 删除时释放
    task.cfg["last_result"] = "fail"
    assert task._oem_burned_for_current() is False

    # 有 binding → 已写入 boot 分区，保留
    con = sqlite3.connect(tmp_path / "results.db")
    con.execute("INSERT INTO oem_bindings(sn0,sn1,result) VALUES('SN1','DEV1','pass')")
    con.commit()
    con.close()
    assert task._oem_burned_for_current() is True


def test_mark_defective_sets_pool_status(tmp_path, mocker):
    import sqlite3
    from backend.config import Config
    from backend.services.production.station_loop import StationTask

    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(tmp_path / "results.db")
    for t in ("oem_sn_pool", "oem_mac_pool"):
        con.execute(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY, status TEXT, "
                    "reserve_token TEXT, reserved_at TEXT)")
        con.execute(f"INSERT INTO {t}(id,status) VALUES(1,'used')")
    con.commit(); con.close()

    task = object.__new__(StationTask)
    task.task_id = "t1"
    task.cfg = {"current_sn_id": 1, "current_mac_id": 1}
    task._log = lambda msg: None
    task.cancel = lambda release_pool=True: None
    task.manager = mocker.Mock()
    task.manager.get.return_value = {}

    task.mark_defective()

    con = sqlite3.connect(tmp_path / "results.db")
    try:
        assert con.execute("SELECT status FROM oem_sn_pool WHERE id=1").fetchone()[0] == "defective"
        assert con.execute("SELECT status FROM oem_mac_pool WHERE id=1").fetchone()[0] == "defective"
    finally:
        con.close()


def test_pick_retry_skips_passed_pair(tmp_path, mocker):
    """PASS 后 current_* 只为删除/占用判断保留，下一轮必须取新号。"""
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = sqlite3.connect(str(tmp_path / "results.db"))
    con.execute("CREATE TABLE oem_sn_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,sn0 TEXT,sn1 TEXT,status TEXT,batch TEXT)")
    con.execute("CREATE TABLE oem_mac_pool"
                "(id INTEGER PRIMARY KEY,line TEXT,mac0 TEXT,mac1 TEXT,status TEXT,batch TEXT)")
    con.execute("INSERT INTO oem_sn_pool VALUES(1,'SM13','SN0','DEV1','used','')")
    con.execute("INSERT INTO oem_mac_pool VALUES(1,'SM13','e0a509030e97','e0a509030e33','used','')")
    con.commit()
    con.close()

    task = object.__new__(station_loop.StationTask)
    task.cfg = {"line": "SM13", "current_sn_id": 1, "current_mac_id": 1,
                "last_result": "pass"}
    assert task._pick_retry() == (None, None)


def test_wait_for_board_power_off_detects_tcp_down_fallback(mocker):
    """心跳缺失时回退快速 TCP 探测：连续 2 次失败判旧板离线。"""
    task = object.__new__(station_loop.StationTask)
    task.cfg = {}
    task._stop = mocker.Mock()
    task._stop.is_set.return_value = False
    task._ssh_ok = mocker.Mock(return_value=False)
    task._log = lambda msg: None
    task._fast_tcp_probe = mocker.Mock(side_effect=[False, False, True, True])
    task._read_board_identity = mocker.Mock(return_value={"device_sn": "NEW1"})
    task._pause = mocker.Mock()
    task._pause.is_set.return_value = False
    mocker.patch("backend.services.production.station_loop.time.sleep")
    outcome, ident = task._wait_for_board_power_off(
        "10.0.0.1", 10, old_identity={"device_sn": "OLD1"})
    assert outcome == "new_board"
    assert ident.get("device_sn") == "NEW1"


def _seed_pool(tmp_path, mocker, line="SE13", n=6):
    from backend.config import Config
    from backend.services.oem_service import get_oem_service
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    svc = get_oem_service()
    svc.ensure_tables()
    con = svc._db()
    try:
        for i in range(n):
            con.execute(
                "INSERT INTO oem_sn_pool(line,sn0,sn1,status,batch) "
                "VALUES(?,?,?,'unused','IDH-W1')",
                (line, f"SN{i}", f"DEV{i}"))
            if line != "SE13":
                con.execute(
                    "INSERT INTO oem_mac_pool(line,mac0,mac1,status,batch) "
                    "VALUES(?,?,?,'unused','IDH-W1')",
                    (line, f"M{i}", f"M{i}B"))
        con.commit()
    finally:
        con.close()
    return svc


def test_claim_first_sn_concurrent_threads_unique(tmp_path, mocker):
    """C-05：3+ 工位并发创建时，_claim_first_sn 不能拿到重复 SN。"""
    import threading
    svc = _seed_pool(tmp_path, mocker, "SE13", 6)
    workers = 6
    barrier = threading.Barrier(workers)
    results, errors = [], []

    def claim():
        try:
            barrier.wait(timeout=10)
            results.append(station_loop.StationTask._claim_first_sn("SE13", "IDH-W1"))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=claim) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors
    assert len(results) == workers
    assert all(r for r in results)
    ids = [r["id"] for r in results]
    sns = [r["sn0"] for r in results]
    assert len(set(ids)) == workers
    assert len(set(sns)) == workers
    con = svc._db()
    try:
        rows = con.execute(
            "SELECT id,status FROM oem_sn_pool WHERE id IN (%s)"
            % ",".join("?" * workers), ids).fetchall()
    finally:
        con.close()
    assert len(rows) == workers
    assert all(r["status"] == "used" for r in rows)


def test_claim_first_pair_concurrent_threads_unique(tmp_path, mocker):
    """C-05：SM13 并发创建时 SN 与 MAC 都不能重复。"""
    import threading
    svc = _seed_pool(tmp_path, mocker, "SM13", 6)
    workers = 6
    barrier = threading.Barrier(workers)
    results, errors = [], []

    def claim():
        try:
            barrier.wait(timeout=10)
            results.append(station_loop.StationTask._claim_first_pair("SM13", "IDH-W1"))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=claim) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors
    assert len(results) == workers
    assert all(sn and mac for sn, mac in results)
    sn_ids = [sn["id"] for sn, _ in results]
    mac_ids = [mac["id"] for _, mac in results]
    sns = [sn["sn0"] for sn, _ in results]
    macs = [mac["mac0"] for _, mac in results]
    assert len(set(sn_ids)) == workers
    assert len(set(mac_ids)) == workers
    assert len(set(sns)) == workers
    assert len(set(macs)) == workers
    con = svc._db()
    try:
        sn_rows = con.execute(
            "SELECT status FROM oem_sn_pool WHERE id IN (%s)"
            % ",".join("?" * workers), sn_ids).fetchall()
        mac_rows = con.execute(
            "SELECT status FROM oem_mac_pool WHERE id IN (%s)"
            % ",".join("?" * workers), mac_ids).fetchall()
    finally:
        con.close()
    assert all(r["status"] == "used" for r in sn_rows)
    assert all(r["status"] == "used" for r in mac_rows)
