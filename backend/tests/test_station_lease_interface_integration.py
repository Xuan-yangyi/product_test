"""interface_loop × 真实 station_lease 的集成测试（本地 results.db 临时目录）。"""
import pytest

from backend.config import Config
from backend.services import interface_loop as il
from backend.services import station_lease


class _Mgr:
    def get(self, task_id):
        return {"id": task_id}


def _station_rows():
    """共享 DB 可能还有 tftp: 共享租约；集成用例只断言 station: 行。"""
    return [r for r in station_lease.list_leases()
            if r["resource"].startswith("station:")]


def _task(tid, ip="192.168.1.9"):
    t = il.InterfaceLoopTask(_Mgr(), {"id": tid, "station_ip": ip,
                                      "status": "paused"})
    t._update = lambda **kw: t.cfg.update(kw)
    t._release_tftp = lambda: None
    return t


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    yield
    # 隔离到底：每个用例结束后清空租约表（含 tftp: 共享行），
    # 避免共享 DB/乱序执行时把残留行带进下一个用例。
    con = station_lease._db()
    try:
        con.execute("DELETE FROM station_leases")
        con.commit()
    finally:
        con.close()


def test_real_mutual_exclusion_and_release(tmp_path):
    a = _task("a")
    b = _task("b")

    assert a._lease_acquire_or_block() is True
    rows = _station_rows()
    assert [(r["resource"], r["owner_id"]) for r in rows] == [
        ("station:192.168.1.9", "interface_loop:a")]

    assert b._lease_acquire_or_block() is False
    assert b.cfg["status"] == "stopped"
    assert "interface_loop:a" in b.cfg["message"]

    a._lease_release()
    assert _station_rows() == []
    assert b._lease_acquire_or_block() is True
    b._lease_release()


def test_pause_keeps_lease_stop_releases(tmp_path):
    a = _task("a")
    assert a._lease_acquire_or_block() is True
    a.pause()
    rows = _station_rows()
    assert rows and rows[0]["owner_id"] == "interface_loop:a"

    a.stop_sync()
    assert _station_rows() == []


def test_heartbeat_extends_expiry(tmp_path):
    a = _task("a")
    assert a._lease_acquire_or_block() is True
    before = _station_rows()[0]["expires_at"]
    assert a._lease_heartbeat_round() is True
    after = _station_rows()[0]["expires_at"]
    assert after >= before


def test_backfill_registers_running_task(tmp_path):
    # 模拟共享 DB 里已有别的工位/产品线的 tftp 共享租约；本用例只关心 station: 行
    station_lease.acquire_shared("tftp:/data/Firmware/SE13", "production",
                                 "production:other")
    n = il.backfill_interface_leases([
        {"id": "x", "station_ip": "10.0.0.1", "status": "running"},
        {"id": "y", "station_ip": "", "status": "running"},
    ])
    assert n == 1
    rows = _station_rows()
    assert [(r["resource"], r["owner_id"]) for r in rows] == [
        ("station:10.0.0.1", "interface_loop:x")]
