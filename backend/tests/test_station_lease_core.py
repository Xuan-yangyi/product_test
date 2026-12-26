"""station_lease 核心：工位租约表、冲突、续租、释放、过期接管。"""
import sqlite3
from datetime import datetime, timedelta

from backend.config import Config
from backend.services import station_lease


def _db(tmp_path):
    return sqlite3.connect(str(tmp_path / "results.db"))


def test_acquire_and_release(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    res = ["station:192.168.1.9"]
    out = station_lease.acquire(res, "interface", "interface_loop:t1", ttl=120)
    assert out["ok"] is True
    leases = station_lease.list_leases()
    assert len(leases) == 1
    assert leases[0]["resource"] == res[0]
    assert leases[0]["owner_id"] == "interface_loop:t1"
    assert leases[0]["kind"] == "interface"

    rel = station_lease.release(res, "interface", "interface_loop:t1")
    assert rel["released"] == 1
    assert station_lease.list_leases() == []


def test_conflict_names_owner(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    res = ["station:192.168.1.9"]
    assert station_lease.acquire(res, "interface", "interface_loop:t1")["ok"]
    out = station_lease.acquire(res, "production", "production:p1")
    assert out["ok"] is False
    assert out["owner"] == "interface_loop:t1"
    assert out["conflicts"][0]["resource"] == res[0]
    assert out["conflicts"][0]["kind"] == "interface"


def test_same_owner_reacquire_renews(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    res = ["station:192.168.1.9"]
    first = station_lease.acquire(res, "production", "production:p1", ttl=120)
    second = station_lease.acquire(res, "production", "production:p1", ttl=600)
    assert second["ok"] is True
    assert len(station_lease.list_leases()) == 1
    assert second["expires_at"] >= first["expires_at"]


def test_expired_lease_can_be_taken_over(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.ensure_table()
    past = (datetime.now() - timedelta(seconds=5)).strftime("%Y-%m-%d %H:%M:%S")
    con = _db(tmp_path)
    con.execute(
        "INSERT INTO station_leases(resource,kind,owner_id,acquired_at,"
        "heartbeat_at,expires_at,ttl_seconds) VALUES(?,?,?,?,?,?,?)",
        ("station:192.168.1.9", "interface", "interface_loop:old",
         past, past, past, 120))
    con.commit()
    con.close()

    out = station_lease.acquire(["station:192.168.1.9"], "production", "production:p1")
    assert out["ok"] is True
    leases = station_lease.list_leases()
    assert len(leases) == 1
    assert leases[0]["owner_id"] == "production:p1"


def test_heartbeat_only_owner_and_extends(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    res = ["station:192.168.1.9"]
    station_lease.acquire(res, "interface", "interface_loop:t1", ttl=60)
    before = station_lease.list_leases()[0]["expires_at"]

    assert station_lease.heartbeat(res, "interface", "interface_loop:t1", ttl=300)["ok"]
    after = station_lease.list_leases()[0]["expires_at"]
    assert after >= before

    other = station_lease.heartbeat(res, "interface", "interface_loop:other", ttl=300)
    assert other["ok"] is False
    assert other["updated"] == 0


def test_release_only_own_rows(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    res = ["station:192.168.1.9"]
    station_lease.acquire(res, "interface", "interface_loop:t1")
    assert station_lease.release(res, "interface", "interface_loop:other")["released"] == 0
    assert len(station_lease.list_leases()) == 1
    assert station_lease.release(res, "interface", "interface_loop:t1")["released"] == 1


def test_backfill_skips_conflicts(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.acquire(["station:192.168.1.9"], "interface", "interface_loop:t1")
    n = station_lease.backfill_leases([
        {"resources": ["station:192.168.1.9"], "kind": "production",
         "owner_id": "production:p1"},
        {"resources": ["station:192.168.1.10"], "kind": "production",
         "owner_id": "production:p2"},
    ])
    assert n == 1
    owners = {x["owner_id"] for x in station_lease.list_leases()}
    assert owners == {"interface_loop:t1", "production:p2"}


def test_device_ip_and_meta_persisted(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.acquire(["station:192.168.1.9"], "production",
                          "production:p1", device_ip="192.168.1.9",
                          meta={"wo_no": "WO1"})
    row = station_lease.list_leases()[0]
    assert row["device_ip"] == "192.168.1.9"
    assert row["meta"] == {"wo_no": "WO1"}


def test_shared_lease_refcount(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    res = "tftp:/data/Firmware/SE13"
    assert station_lease.acquire_shared(res, "production", "production:p1")["ok"]
    assert station_lease.acquire_shared(res, "interface", "interface_loop:t1")["ok"]
    row = station_lease.list_leases()[0]
    assert set(row["meta"]["owners"]) == {"production:p1", "interface_loop:t1"}

    station_lease.release_shared(res, "production:p1")
    row = station_lease.list_leases()[0]
    assert set(row["meta"]["owners"]) == {"interface_loop:t1"}

    station_lease.release_shared(res, "interface_loop:t1")
    assert station_lease.list_leases() == []


def test_old_table_gets_device_ip_and_meta_columns(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    con = _db(tmp_path)
    con.execute(
        "CREATE TABLE station_leases (resource TEXT PRIMARY KEY, kind TEXT, "
        "owner_id TEXT, acquired_at TEXT, heartbeat_at TEXT, expires_at TEXT, "
        "ttl_seconds INTEGER)")
    con.commit()
    con.close()

    station_lease.acquire(["station:192.168.1.9"], "production",
                          "production:p1", device_ip="192.168.1.9")
    row = station_lease.list_leases()[0]
    assert row["device_ip"] == "192.168.1.9"
    assert row["meta"] == {}


def test_purge_kinds_clears_manual_cluster_only(tmp_path, mocker):
    mocker.patch.object(Config, "DATA_DIR", tmp_path)
    station_lease.acquire(["station:192.168.1.9"], "manual", "manual:t1")
    station_lease.acquire(["station:192.168.1.10"], "cluster", "cluster:c1")
    station_lease.acquire(["station:192.168.1.11"], "production", "production:p1")
    station_lease.acquire_shared("tftp:/data/Firmware/SE13", "manual", "manual:t1")
    station_lease.acquire_shared("tftp:/data/Firmware/SE13", "production",
                                 "production:p1")

    removed = station_lease.purge_kinds(["manual", "cluster"])

    assert removed >= 3
    rows = station_lease.list_leases()
    assert {r["resource"] for r in rows} == {
        "station:192.168.1.11", "tftp:/data/Firmware/SE13"}
    shared = [r for r in rows if r["resource"].startswith("tftp:")][0]
    assert set(shared["meta"]["owners"]) == {"production:p1"}
