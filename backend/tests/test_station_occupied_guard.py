"""同工位已有运行/暂停任务时，创建必须 409，不能静默替换正在跑的测试。

现场 21:00:54：同工位再次创建任务，把正在跑的任务替换成「已停止」。
"""
import threading

import pytest

from backend.services import interface_loop as il


class _FakeCon:
    def execute(self, sql, params=()):
        return self

    def fetchone(self):
        return {"id": "t1", "status": "running"}

    def close(self):
        pass


def test_create_rejects_occupied_station(monkeypatch):
    monkeypatch.setattr(il, "_db", lambda: _FakeCon())
    mgr = object.__new__(il.InterfaceLoopManager)
    mgr._create_lock = threading.Lock()
    with pytest.raises(ValueError, match="占用"):
        mgr.create({"station_ip": "192.168.1.9"})
