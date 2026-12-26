"""生产循环接入工位租约：启动拦截、取消释放、创建冲突 409。"""
import sqlite3

import pytest

from backend.config import Config
from backend.services.production import station_loop


class _Manager:
    def get(self, task_id):
        return {"id": task_id}


def _task(tmp_path, mocker, ip="192.168.1.9"):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_loop.station_lease.ensure_table()
    t = station_loop.StationTask(_Manager(), "p1",
                                 {"id": "p1", "station_ip": ip, "line": "SE13"})
    updates = []
    mocker.patch.object(t, "_update", lambda **kw: updates.append(kw))
    mocker.patch.object(t, "_log", lambda *a, **k: None)
    return t, updates


def test_start_blocked_by_interface_lease(tmp_path, mocker):
    t, updates = _task(tmp_path, mocker)
    station_loop.station_lease.acquire(
        ["station:192.168.1.9"], "interface", "interface_loop:t1")

    t.start()

    assert t._thread is None
    assert updates and updates[-1]["status"] == "stopped"
    assert "interface_loop:t1" in updates[-1]["message"]


def test_start_acquires_and_cancel_releases(tmp_path, mocker):
    t, _ = _task(tmp_path, mocker)
    assert t._lease_acquire_or_block() is True
    station_rows = [x for x in station_loop.station_lease.list_leases()
                    if x["resource"].startswith("station:")]
    assert [x["owner_id"] for x in station_rows] == ["production:p1"]

    # 不再启动线程，直接走 cancel 的无线程释放分支
    t._thread = None
    mocker.patch.object(t, "_release_claims", lambda *a, **k: None)
    t.cancel()

    left = [x for x in station_loop.station_lease.list_leases()
            if x["resource"].startswith("station:")]
    assert left == []


def test_two_stations_same_line_share_tftp(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(station_loop, "task_tftp_root",
                        lambda *a, **k: tmp_path / "Firmware" / "SE13")
    station_loop.station_lease.ensure_table()
    a = station_loop.StationTask(_Manager(), "p1",
                                 {"id": "p1", "station_ip": "192.168.1.9",
                                  "line": "SE13"})
    b = station_loop.StationTask(_Manager(), "p2",
                                 {"id": "p2", "station_ip": "192.168.1.10",
                                  "line": "SE13"})
    mocker.patch.object(a, "_log", lambda *x, **k: None)
    mocker.patch.object(b, "_log", lambda *x, **k: None)
    assert a._lease_acquire_or_block() is True
    assert b._lease_acquire_or_block() is True

    rows = station_loop.station_lease.list_leases()
    shared = [x for x in rows if x["resource"].startswith("tftp:")]
    assert len(shared) == 1
    assert set(shared[0]["meta"]["owners"]) == {"production:p1", "production:p2"}
    stations = [x for x in rows if x["resource"].startswith("station:")]
    assert len(stations) == 2

    a._lease_release()
    b._lease_release()
    assert station_loop.station_lease.list_leases() == []


def test_create_returns_conflict_without_leaving_row(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    mocker.patch.object(station_loop, "task_tftp_root", lambda *a, **k: tmp_path)
    station_loop.ensure_task_tables()
    station_loop.station_lease.acquire(
        ["station:192.168.1.9"], "interface", "interface_loop:t1")

    mgr = station_loop.StationTaskManager.__new__(station_loop.StationTaskManager)
    import threading
    mgr._lock = threading.Lock()
    mgr._tasks = {}

    with pytest.raises(ValueError) as ei:
        mgr.create({
            "station_ip": "192.168.1.9", "line": "SE13",
            "firmware": "fw.bin", "server_ip": "192.168.1.5",
            "dts_type": "", "product": "SE13",
        })
    assert "interface_loop:t1" in str(ei.value)

    con = sqlite3.connect(str(tmp_path / "results.db"))
    n = con.execute("SELECT COUNT(*) FROM station_tasks").fetchone()[0]
    con.close()
    assert n == 0
