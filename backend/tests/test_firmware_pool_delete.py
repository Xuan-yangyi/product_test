"""固件池删除固件（DELETE /api/v1/firmware/pool/{line}/{version}）。

覆盖：正常删除 archive+meta+index、写审计；不存在 404；非法 400；
绑定版本/已 apply/运行中任务 409；共享包只删本线路径并提示。
"""
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import firmware_api
from backend.config import Config
from backend.services import firmware_manager as fm


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    fm._INDEX_BOOTSTRAPPED.clear()
    yield
    fm._INDEX_BOOTSTRAPPED.clear()


def _make_pkg(line: str, version: str, body: bytes = b"pkg") -> Path:
    pool = fm.pool_root() / line
    pool.mkdir(parents=True, exist_ok=True)
    p = pool / version
    p.write_bytes(body)
    (pool / (version + ".meta.json")).write_text(
        json.dumps({"imported_at": "2026-12-29", "source": "test"}),
        encoding="utf-8")
    return p


def _index_row(line: str, archive: Path):
    fm.index_package(line, archive)


def test_delete_pool_item_removes_archive_meta_and_index():
    archive = _make_pkg("SE13", "v9.9.9_20261229.tgz", b"x" * 100)
    meta = archive.with_name(archive.name + ".meta.json")
    fm.index_package("SE13", archive)
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    assert any(r["filename"] == archive.name for r in fm.pool_index_items("SE13"))

    res = fm.delete_pool_item("SE13", archive.name, operator="tester",
                              reason="cleanup")
    assert res["line"] == "SE13"
    assert res["version"] == archive.name
    assert res["removed_bytes"] >= 100
    assert res["index_removed"] == 1
    assert not archive.exists()
    assert not meta.exists()
    assert not any(r["filename"] == archive.name
                   for r in fm.pool_index_items("SE13"))
    logs = fm.logs(10)
    assert logs[0]["action"] == "delete"
    assert logs[0]["status"] == "success"
    assert logs[0]["operator"] == "tester"
    assert logs[0]["version"] == archive.name


def test_delete_pool_item_not_found():
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    with pytest.raises(fm.PoolItemNotFound):
        fm.delete_pool_item("SE13", "v9.9.9_nope.tgz")
    assert fm.logs(5)[0]["action"] == "delete"
    assert fm.logs(5)[0]["status"] == "failed"


def test_delete_pool_item_invalid_line_or_version():
    with pytest.raises(ValueError):
        fm.delete_pool_item("../etc", "v1.tgz")
    with pytest.raises(ValueError):
        fm.delete_pool_item("SE13", "../v1.tgz")


def test_delete_pool_item_rejects_bound_version():
    archive = _make_pkg("SE13", "v1.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {
        "flash_enabled": False, "version": "v1.0.0.tgz"}}})
    fm.index_package("SE13", archive)
    with pytest.raises(fm.PoolDeleteConflict, match="绑定"):
        fm.delete_pool_item("SE13", archive.name)
    assert archive.exists()  # 文件未被删
    # 解绑后可删
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    res = fm.delete_pool_item("SE13", archive.name)
    assert res["version"] == archive.name
    assert not archive.exists()


def test_delete_pool_item_rejects_applied_version(tmp_path):
    archive = _make_pkg("SE13", "v2.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    applied = fm.firmware_root("SE13") / fm.APPLIED_NAME
    applied.parent.mkdir(parents=True, exist_ok=True)
    applied.write_text(json.dumps({"version": "v2.0.0.tgz"}), encoding="utf-8")
    with pytest.raises(fm.PoolDeleteConflict, match="clean"):
        fm.delete_pool_item("SE13", archive.name)
    assert archive.exists()
    applied.unlink()
    res = fm.delete_pool_item("SE13", archive.name)
    assert res["version"] == archive.name
    assert not archive.exists()


def test_delete_pool_item_shared_package_only_removes_this_line():
    a = _make_pkg("SE13", "v3.0.0.tgz")
    pool_sm = fm.pool_root() / "SM13"
    pool_sm.mkdir(parents=True, exist_ok=True)
    b = pool_sm / "v3.0.0.tgz"
    os.link(a, b)  # 硬链接模拟跨线共享
    fm._write_raw_config({"lines": {
        "SE13": {"flash_enabled": False, "version": ""},
        "SM13": {"flash_enabled": False, "version": ""}}})
    fm.index_package("SE13", a)
    fm.index_package("SM13", b)
    res = fm.delete_pool_item("SE13", a.name)
    assert not a.exists()
    assert b.exists()  # 另一条线仍有该包
    assert res["nlink"] > 1
    assert res["shared_with"], res
    assert "共享" in res["note"]
    assert fm.logs(5)[0]["action"] == "delete"
    assert "共享" in (fm.logs(5)[0]["error"] or "")


def test_api_delete_pool_item_codes(client, monkeypatch):
    archive = _make_pkg("SE13", "v4.0.0.tgz")
    _make_pkg("SE13", "v5.0.0.tgz")
    fm._write_raw_config({"lines": {
        "SE13": {"flash_enabled": False, "version": "v5.0.0.tgz"}}})
    fm.set_enabled(True)
    fm.index_package("SE13", archive)
    monkeypatch.setattr(firmware_api, "_active_tasks", lambda line: [])

    r = client.delete("/api/v1/firmware/pool/BAD!/v4.0.0.tgz")
    assert r.status_code == 400
    r = client.delete("/api/v1/firmware/pool/SE13/v1..2.tgz")
    assert r.status_code == 400
    r = client.delete("/api/v1/firmware/pool/SE13/not-exist.tgz")
    assert r.status_code == 404
    # 绑定版本 409
    r = client.delete("/api/v1/firmware/pool/SE13/v5.0.0.tgz")
    assert r.status_code == 409
    assert "绑定" in r.json()["detail"]
    # 运行中任务 409
    monkeypatch.setattr(firmware_api, "_active_tasks",
                        lambda line: ["interface_loop:t1"])
    r = client.delete("/api/v1/firmware/pool/SE13/v4.0.0.tgz")
    assert r.status_code == 409
    assert "运行中任务" in r.json()["detail"]
    # 正常删除 200
    monkeypatch.setattr(firmware_api, "_active_tasks", lambda line: [])
    r = client.delete("/api/v1/firmware/pool/SE13/v4.0.0.tgz",
                      params={"operator": "tester", "reason": "cleanup"})
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert body["data"]["version"] == "v4.0.0.tgz"
    assert body["data"]["index_removed"] == 1
    assert not archive.exists()


def test_api_delete_pool_item_disabled_409(client):
    fm.set_enabled(False)
    _make_pkg("SE13", "v6.0.0.tgz")
    r = client.delete("/api/v1/firmware/pool/SE13/v6.0.0.tgz")
    assert r.status_code == 409
    assert "固件版本管理未启用" in r.json()["detail"]


def test_delete_index_failure_keeps_files_and_retry_succeeds(monkeypatch):
    """F1：索引删除失败 → archive/meta 仍在，且可重试成功。"""
    archive = _make_pkg("SE13", "v7.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    fm.index_package("SE13", archive)
    meta = archive.with_name(archive.name + ".meta.json")
    orig = fm._pool_index_conn

    def boom():
        raise RuntimeError("db locked")

    monkeypatch.setattr(fm, "_pool_index_conn", boom)
    with pytest.raises(ValueError, match="索引失败"):
        fm.delete_pool_item("SE13", archive.name)
    assert archive.exists() and meta.exists()
    assert fm.logs(5)[0]["action"] == "delete"
    assert fm.logs(5)[0]["status"] == "failed"

    monkeypatch.setattr(fm, "_pool_index_conn", orig)
    res = fm.delete_pool_item("SE13", archive.name)
    assert res["index_removed"] == 1
    assert not archive.exists() and not meta.exists()


def test_delete_unlink_failure_keeps_file_and_retry_succeeds(monkeypatch):
    """F1：unlink 失败 → 索引已删但文件保留，重试（index_removed=0）可删。"""
    archive = _make_pkg("SE13", "v8.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    fm.index_package("SE13", archive)
    orig_unlink = Path.unlink

    def fail_unlink(self, *a, **kw):
        if self == archive:
            raise PermissionError("busy")
        return orig_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    with pytest.raises(ValueError, match="文件失败"):
        fm.delete_pool_item("SE13", archive.name)
    assert archive.exists()
    assert not any(r["filename"] == archive.name
                   for r in fm.pool_index_items("SE13"))

    monkeypatch.setattr(Path, "unlink", orig_unlink)
    res = fm.delete_pool_item("SE13", archive.name)
    assert res["index_removed"] == 0
    assert not archive.exists()


def test_delete_audit_includes_reason():
    """F2：reason 写入审计 error；无共享时就是 reason。"""
    archive = _make_pkg("SE13", "v9.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    fm.delete_pool_item("SE13", archive.name, operator="tester",
                        reason="UI 手动删除")
    assert fm.logs(5)[0]["error"] == "UI 手动删除"


def test_delete_uses_apply_lock():
    """F4：delete_pool_item 用 _APPLY_LOCK 包住，与 apply 串行。"""
    import inspect
    import threading
    src = inspect.getsource(fm.delete_pool_item)
    assert "with _APPLY_LOCK:" in src
    archive = _make_pkg("SE13", "v10.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    fm._APPLY_LOCK.acquire()
    done = []
    t = threading.Thread(target=lambda: (fm.delete_pool_item("SE13", archive.name),
                                         done.append(True)))
    try:
        t.start()
        t.join(0.2)
        assert not done  # 被锁挡住
        assert archive.exists()
    finally:
        fm._APPLY_LOCK.release()
    t.join(2)
    assert done and not archive.exists()


def test_delete_cleans_other_line_shared_meta_and_filters_self():
    """F5/F6：其它线 meta 的 shared_lines 移除本线；返回/note 不含本线。"""
    a = _make_pkg("SE13", "v11.0.0.tgz")
    pool_sm = fm.pool_root() / "SM13"
    pool_sm.mkdir(parents=True, exist_ok=True)
    b = pool_sm / "v11.0.0.tgz"
    os.link(a, b)
    (pool_sm / (b.name + ".meta.json")).write_text(
        json.dumps({"shared_lines": ["SE13", "SM13"]}), encoding="utf-8")
    fm._write_raw_config({"lines": {
        "SE13": {"flash_enabled": False, "version": ""},
        "SM13": {"flash_enabled": False, "version": ""}}})
    res = fm.delete_pool_item("SE13", a.name, reason="cleanup")
    assert "SE13" not in res["shared_lines"]
    assert "SM13" in res["shared_lines"]
    assert "SE13" not in res["note"]
    assert not a.exists() and b.exists()
    other_meta = json.loads((pool_sm / (b.name + ".meta.json")).read_text())
    assert other_meta["shared_lines"] == ["SM13"]
    assert "cleanup" in fm.logs(5)[0]["error"]
