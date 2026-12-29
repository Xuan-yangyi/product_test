"""interface_loop 工位互斥（station_lease）回归测试。

station_lease.py 由 product_test 合并；未就绪时 interface_loop 必须 fail-open，
合并后按 acquire/heartbeat/release 契约生效。
"""
import sys
import types

import pytest

from backend.services.interface_loop import InterfaceLoopTask


def _fake_lease(monkeypatch, conflict=None):
    calls = {"acquire": [], "heartbeat": [], "release": []}
    mod = types.ModuleType("backend.services.station_lease")

    def acquire(resources, kind, owner_id, ttl=120):
        calls["acquire"].append((list(resources), kind, owner_id, ttl))
        if conflict:
            return {"ok": False, "owner": conflict}
        return {"ok": True}

    def heartbeat(resources, kind, owner_id):
        calls["heartbeat"].append((list(resources), kind, owner_id))

    def release(resources, kind, owner_id):
        calls["release"].append((list(resources), kind, owner_id))

    mod.acquire = acquire
    mod.heartbeat = heartbeat
    mod.release = release
    monkeypatch.setitem(sys.modules, "backend.services.station_lease", mod)
    return calls


class _Manager:
    def get(self, task_id):
        return {"id": task_id}


def _task(monkeypatch, ip="192.168.1.9"):
    t = InterfaceLoopTask(_Manager(), {"id": "t1", "station_ip": ip,
                                       "status": "paused"})
    updates = []
    monkeypatch.setattr(t, "_update", lambda **kw: updates.append(kw))
    monkeypatch.setattr(t, "_release_tftp", lambda: None)
    return t, updates


def test_acquire_ok_and_release(monkeypatch):
    calls = _fake_lease(monkeypatch)
    t, _ = _task(monkeypatch)
    try:
        assert t._lease_acquire_or_block() is True
        assert calls["acquire"] == [
            (["station:192.168.1.9"], "interface", "interface_loop:t1", 120)]

        t._lease_release()
        assert calls["release"] == [
            (["station:192.168.1.9"], "interface", "interface_loop:t1")]
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_conflict_blocks_start_and_names_owner(monkeypatch):
    _fake_lease(monkeypatch, conflict={
        "owner_id": "production:abc", "kind": "production"})
    t, updates = _task(monkeypatch)
    try:
        t.start()
        # 没有起线程，状态直接 stopped，并写明占用方
        assert t._thread is None
        assert updates and updates[-1]["status"] == "stopped"
        assert "production:abc" in updates[-1]["message"]
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_heartbeat_each_round(monkeypatch):
    calls = _fake_lease(monkeypatch)
    t, _ = _task(monkeypatch)
    try:
        assert t._lease_acquire_or_block() is True
        assert t._lease_heartbeat_round() is True
        assert calls["heartbeat"] == [
            (["station:192.168.1.9"], "interface", "interface_loop:t1")]
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_pause_does_not_release(monkeypatch):
    calls = _fake_lease(monkeypatch)
    t, _ = _task(monkeypatch)
    try:
        assert t._lease_acquire_or_block() is True
        t.pause()
        assert calls["release"] == []
        assert t._lease_held is True
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_stop_releases_lease(monkeypatch):
    calls = _fake_lease(monkeypatch)
    t, _ = _task(monkeypatch)
    try:
        assert t._lease_acquire_or_block() is True
        t.stop_sync()
        assert calls["release"] == [
            (["station:192.168.1.9"], "interface", "interface_loop:t1")]
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_station_ip_change_releases_old_and_acquires_new(monkeypatch):
    calls = _fake_lease(monkeypatch)
    t, _ = _task(monkeypatch)
    try:
        assert t._lease_acquire_or_block() is True
        t.cfg["station_ip"] = "192.168.1.10"
        assert t._lease_heartbeat_round() is True
        assert calls["release"] == [
            (["station:192.168.1.9"], "interface", "interface_loop:t1")]
        assert calls["acquire"][-1] == (
            ["station:192.168.1.10"], "interface", "interface_loop:t1", 120)
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_lease_unavailable_is_fail_open(monkeypatch):
    monkeypatch.setitem(sys.modules, "backend.services.station_lease", None)
    t, updates = _task(monkeypatch)
    try:
        assert t._lease_acquire_or_block() is True
        assert t._lease_held is False
        t._lease_release()  # 不应抛异常
        assert not updates
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_acquire_skips_when_already_backfilled(monkeypatch):
    calls = _fake_lease(monkeypatch)
    t, _ = _task(monkeypatch)
    try:
        t._lease_held = True
        t._leased_resources = ["station:192.168.1.9"]
        assert t._lease_acquire_or_block() is True
        assert calls["acquire"] == []
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_backfill_calls_common_helper(monkeypatch):
    from backend.services import interface_loop as il

    mod = types.ModuleType("backend.services.station_lease")
    captured = []

    def backfill_leases(items):
        captured.extend(items)
        return len(items)

    mod.backfill_leases = backfill_leases
    monkeypatch.setitem(sys.modules, "backend.services.station_lease", mod)
    try:
        n = il.backfill_interface_leases([
            {"id": "t1", "station_ip": "192.168.1.9"}])
        assert n == 1
        assert captured == [{
            "resources": ["station:192.168.1.9"],
            "kind": "interface",
            "owner_id": "interface_loop:t1",
        }]
    finally:
        sys.modules.pop("backend.services.station_lease", None)


def test_backfill_accepts_sqlite_rows(monkeypatch):
    """启动补登记拿到的 rows 是 sqlite3.Row，不能 dict(row) 直接炸。"""
    import sqlite3
    from backend.services import interface_loop as il

    captured = []
    _fake_lease(monkeypatch, )
    mod = sys.modules["backend.services.station_lease"]

    def backfill_leases(items):
        captured.extend(items)
        return len(items)

    mod.backfill_leases = backfill_leases
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE t(id TEXT, station_ip TEXT, status TEXT)")
    con.execute("INSERT INTO t VALUES('t1','10.0.0.1','running')")
    rows = con.execute("SELECT * FROM t").fetchall()
    con.close()

    assert il.backfill_interface_leases(rows) == 1
    assert captured == [{
        "resources": ["station:10.0.0.1"],
        "kind": "interface",
        "owner_id": "interface_loop:t1",
    }]
