"""任务 ↔ 工位串口的接线。

现场问题：配置里绑了串口，任务里仍显示"未绑定串口"。
根因是我们只在 start() 打开一次串口，且相对导入写错了一层
（backend.serial_monitor 不存在）导致打开一直失败、UI 又只显示"未绑定"。
这里锁三件事：
- 绑了串口 → 任务打开会话，serial_session/serial_port 落库，serial_error 为空；
- 打开失败 → serial_error 写明原因，serial_port 保留（UI 能区分"未绑定"和"没打开"）；
- 会话失效（转换器重插）→ 下一块板前自动重开。
"""
from __future__ import annotations

import pytest

from backend.services import interface_loop
from backend.services.interface_loop import InterfaceLoopManager, InterfaceLoopTask

BY_ID = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"


@pytest.fixture()
def data_dir(tmp_path, mocker):
    from backend.config import Config
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(InterfaceLoopTask, "pregenerate_oem", lambda self: None)
    interface_loop.ensure_tables()  # _update 直接写 DB，测试要先建表
    return tmp_path


def _bind_station(mocker, port_id: str = BY_ID):
    from backend.services.production import station_config
    mocker.patch.object(station_config, "get_station", return_value={
        "no": 2, "name": "工位2", "ip": "192.168.66.12",
        "serial": {"port_id": port_id, "baudrate": 115200, "enabled": True},
    })


def _task(data_dir, **over):
    cfg = {"id": "t-serial", "station_no": "2", "station_ip": "192.168.66.12",
           "line": "SE13", "test_code": "VTEST", "status": "running"}
    cfg.update(over)
    return InterfaceLoopTask(None, cfg)


def test_task_opens_bound_serial(data_dir, mocker):
    _bind_station(mocker)
    opened = {}

    def fake_open(port, baud, watch_boot=False):
        opened["args"] = (port, baud, watch_boot)
        return {"session": "ser-1", "tty": "ttyUSB0", "baudrate": baud}

    mocker.patch("backend.services.serial_monitor.open_session", side_effect=fake_open)
    task = _task(data_dir)
    task._ensure_station_serial()
    assert opened["args"] == (BY_ID, 115200, True)
    assert task.cfg["serial_session"] == "ser-1"
    assert task.cfg["serial_port"] == BY_ID
    assert task.cfg["serial_error"] == ""


def test_open_failure_is_reported_with_port(data_dir, mocker):
    _bind_station(mocker)
    mocker.patch("backend.services.serial_monitor.open_session",
                 side_effect=RuntimeError("端口被 minicom(123) 占用"))
    task = _task(data_dir)
    task._ensure_station_serial()
    assert task.cfg["serial_session"] == ""
    assert task.cfg["serial_port"] == BY_ID
    assert "minicom" in task.cfg["serial_error"]


def test_dead_session_is_reopened(data_dir, mocker):
    _bind_station(mocker)
    calls = []

    def fake_open(port, baud, watch_boot=False):
        calls.append(port)
        return {"session": f"ser-{len(calls)}", "tty": "ttyUSB0", "baudrate": baud}

    mocker.patch("backend.services.serial_monitor.open_session", side_effect=fake_open)
    mocker.patch("backend.services.serial_monitor.session_alive", return_value=False)
    task = _task(data_dir, serial_session="ser-old")
    task._ensure_station_serial()
    assert calls == [BY_ID]
    assert task.cfg["serial_session"] == "ser-1"


def test_alive_session_is_kept(data_dir, mocker):
    _bind_station(mocker)
    opener = mocker.patch("backend.services.serial_monitor.open_session")
    mocker.patch("backend.services.serial_monitor.session_alive", return_value=True)
    task = _task(data_dir, serial_session="ser-live")
    task._ensure_station_serial()
    opener.assert_not_called()
    assert task.cfg["serial_session"] == "ser-live"


def test_unbound_station_clears_state(data_dir, mocker):
    from backend.services.production import station_config
    mocker.patch.object(station_config, "get_station", return_value={
        "no": 2, "name": "工位2", "ip": "192.168.66.12",
        "serial": {"port_id": "", "baudrate": 115200, "enabled": True}})
    task = _task(data_dir, serial_session="ser-old")
    task._ensure_station_serial()
    assert task.cfg["serial_session"] == ""
    assert task.cfg["serial_port"] == ""
    assert task.cfg["serial_error"] == ""
