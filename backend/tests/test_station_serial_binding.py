"""工位绑串口（cfg/station_config.json 的 serial 块）。

口径：
- port_id 必须存 /dev/serial/by-id/...（ttyUSBn 会因枚举顺序变化而错位）；
- 同一串口不允许被两个工位同时绑定（否则第二个工位的任务会读到别人的板子）；
- 读盘要宽容（老配置没有 serial / 波特率非法 → 回落到未绑定 + 115200），
  写盘要严格（提交非 by-id 路径或重复端口直接报错）。
"""
from __future__ import annotations

import json

import pytest

from backend.services.production import station_config as sc

BY_ID = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"
BY_ID2 = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A50285BI-if00-port0"


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "CONFIG_PATH", tmp_path / "station_config.json")
    return tmp_path


def _station(no: int, ip: str, port_id: str = "") -> dict:
    return {
        "no": no,
        "name": f"工位{no}",
        "ip": ip,
        "enabled": True,
        "serial": {"port_id": port_id, "baudrate": 115200, "enabled": True},
    }


def test_roundtrip_with_serial(cfg):
    sc.save({"stations": [_station(1, "192.168.66.201", BY_ID),
                          _station(2, "192.168.66.202")]})
    data = sc.load()
    assert data["stations"][0]["serial"] == {
        "port_id": BY_ID, "baudrate": 115200, "enabled": True}
    assert data["stations"][1]["serial"]["port_id"] == ""


def test_duplicate_port_rejected(cfg):
    with pytest.raises(ValueError, match="同时被工位"):
        sc.save({"stations": [_station(1, "192.168.66.201", BY_ID),
                              _station(2, "192.168.66.202", BY_ID)]})


def test_non_by_id_port_rejected(cfg):
    with pytest.raises(ValueError, match="by-id"):
        sc.save({"stations": [_station(1, "192.168.66.201", "/dev/ttyUSB0")]})


def test_legacy_config_without_serial_is_tolerated(cfg):
    (cfg / "station_config.json").write_text(json.dumps({"stations": [
        {"no": 1, "name": "工位1", "ip": "192.168.66.201", "enabled": True}]}),
        encoding="utf-8")
    station = sc.load()["stations"][0]
    assert station["serial"] == {"port_id": "", "baudrate": 115200, "enabled": True}


def test_bad_baudrate_falls_back(cfg):
    (cfg / "station_config.json").write_text(json.dumps({"stations": [
        {"no": 1, "name": "工位1", "ip": "192.168.66.201", "enabled": True,
         "serial": {"port_id": BY_ID, "baudrate": 12}}]}), encoding="utf-8")
    assert sc.load()["stations"][0]["serial"]["baudrate"] == 115200


def test_get_station_returns_serial(cfg):
    sc.save({"stations": [_station(3, "192.168.66.203", BY_ID2)]})
    assert sc.get_station(3)["serial"]["port_id"] == BY_ID2
    assert sc.get_station("3")["serial"]["port_id"] == BY_ID2
