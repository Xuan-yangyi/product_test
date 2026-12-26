"""产测循环（auto_tftp）每轮必须清 U-Boot ATFT，并给 waiting_flash 状态。

现场问题：上一轮刷机成功后 U-Boot 置 ATFT，重启时整段自动 TFTP 被跳过，
第二轮既不刷机也不烧 OEM；产测循环此前只有 interface_loop 清过标记。
"""
import json
import threading

import pytest

from backend.services.production.flow_manager import FlowManager
from backend.services.production.station_loop import StationTask


def test_flow_auto_tftp_clears_atft_and_marks_step(monkeypatch):
    f = object.__new__(FlowManager)
    steps = []
    f._step = lambda flow, name, detail="": steps.append(("start", name))
    f._step_done = lambda flow, ok=True, detail="": steps.append(("done", ok, detail))
    f._log = lambda flow, msg: None
    cleared = {"ok": True, "ip": "192.168.1.10"}
    f._clear_autotftp_marker = lambda flow: cleared

    flow = {"flow_id": "f1", "params": {"device_ip": "192.168.1.10"},
            "logs": [], "steps": [], "step": "prepare"}
    cfg = {"uboot": {"auto_tftp": True}}

    assert f._uboot(flow, cfg) is True
    assert ("start", "waiting_flash") in steps
    assert flow["atft_clear"] == cleared
    assert any(d[0] == "done" and "ATFT" in str(d[2]) for d in steps)


def test_flow_clear_atft_tolerates_ssh_failure(monkeypatch):
    f = object.__new__(FlowManager)
    logs = []
    f._log = lambda flow, msg: logs.append(msg)
    from backend.services import oem_service

    class _Svc:
        def clear_autotftp_marker(self, ip):
            raise RuntimeError("SSH 连接失败")

    monkeypatch.setattr(oem_service, "get_oem_service", lambda: _Svc())
    flow = {"flow_id": "f1", "params": {"device_ip": "192.168.1.10"},
            "logs": [], "steps": [], "step": "prepare"}

    r = f._clear_autotftp_marker(flow)
    assert r["ok"] is False and "SSH" in r["error"]
    assert any("清除 ATFT" in m for m in logs)


def test_station_task_clear_atft_records_result(mocker):
    task = object.__new__(StationTask)
    task.task_id = "t1"
    task.cfg = {"station_ip": "192.168.1.10"}
    task._log = lambda msg: None
    updates = []
    task._update = lambda **kw: updates.append(kw)

    from backend.services import oem_service

    class _Svc:
        def clear_autotftp_marker(self, ip):
            return {"ok": True, "ip": ip}

    mocker.patch.object(oem_service, "get_oem_service", lambda: _Svc())

    r = task._clear_atft_for_flash("192.168.1.10")
    assert r["ok"] is True
    assert updates and json.loads(updates[0]["atft_clear"])["ok"] is True


def test_station_task_clear_atft_failure_not_fatal(mocker):
    task = object.__new__(StationTask)
    task.task_id = "t1"
    task.cfg = {"station_ip": "192.168.1.10"}
    task._log = lambda msg: None
    updates = []
    task._update = lambda **kw: updates.append(kw)

    r = task._clear_atft_for_flash("")
    assert r["ok"] is False
    assert updates == []
