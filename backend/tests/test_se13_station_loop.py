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
        "tftp_root": str(tmp_path / "task_tftp"),
        "product_type": "0x01", "module_type": "S64-A0-A3-10",
        "dts_type": "cv84x6_se13v1_32G", "product": "SE13",
        "chip": "CV84X6", "hw_version": "V1.0",
    }
    task._pick_next = lambda line, batch: (
        {"id": 1, "sn0": "SN0", "sn1": "HQDZTE0BFABBC0000"}, None)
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
