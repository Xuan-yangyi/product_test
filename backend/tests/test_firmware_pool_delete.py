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


def test_r1_meta_unlink_failure_still_success_and_cleans_orphan(monkeypatch):
    """R1：archive unlink 成功、meta unlink 失败 → 仍返回成功+warning，bytes 只计 archive；
    再次删除（404 分支）清理孤立 meta。"""
    archive = _make_pkg("SE13", "v12.0.0.tgz", b"x" * 10)
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    fm.index_package("SE13", archive)
    meta = archive.with_name(archive.name + ".meta.json")
    orig_unlink = Path.unlink

    def fail_meta(self, *a, **kw):
        if self == meta:
            raise PermissionError("meta busy")
        return orig_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", fail_meta)
    res = fm.delete_pool_item("SE13", archive.name)
    assert res["removed_bytes"] == 10
    assert not archive.exists()
    assert meta.exists()
    assert res["warnings"] and "meta" in res["warnings"][0]
    ag = fm.logs(5)[0]
    assert ag["status"] == "success"
    assert ag["bytes"] == 10
    assert "meta" in (ag["error"] or "")

    monkeypatch.setattr(Path, "unlink", orig_unlink)
    # 重试（文件已不存在 → 404 分支）会 best-effort 清理孤立 meta
    with pytest.raises(fm.PoolItemNotFound):
        fm.delete_pool_item("SE13", archive.name)
    assert not meta.exists()


def test_r2_shared_delete_keeps_other_line_identity_attested():
    """R2：share SE13+SM13 → 删 SE13 → SM13 identity 仍为 attested。"""
    a = _make_pkg("SE13", "v13.0.0.tgz")
    pool_sm = fm.pool_root() / "SM13"
    pool_sm.mkdir(parents=True, exist_ok=True)
    b = pool_sm / "v13.0.0.tgz"
    os.link(a, b)
    shared = ["SE13", "SM13"]
    for p in (a, b):
        (p.with_name(p.name + ".meta.json")).write_text(
            json.dumps({"shared_lines": shared, "shared_by": "tester",
                        "shared_reason": "共用"}), encoding="utf-8")
    fm._write_raw_config({"lines": {
        "SE13": {"flash_enabled": False, "version": ""},
        "SM13": {"flash_enabled": False, "version": ""}}})
    items_before = {i["version"]: i for i in fm.pool_items("SM13")}
    assert items_before["v13.0.0.tgz"]["identity"] == "attested"
    fm.delete_pool_item("SE13", a.name)
    items_after = {i["version"]: i for i in fm.pool_items("SM13")}
    assert items_after["v13.0.0.tgz"]["identity"] == "attested"
    assert items_after["v13.0.0.tgz"]["identity_detail"]["reasons"]


def test_r3_failed_audit_includes_reason():
    """R3：所有 failed 路径的 error 携带请求 reason。"""
    fm._write_raw_config({"lines": {"SE13": {"flash_enabled": False, "version": ""}}})
    with pytest.raises(fm.PoolItemNotFound):
        fm.delete_pool_item("SE13", "v404.tgz", reason="UI 手动删除")
    assert "UI 手动删除" in fm.logs(5)[0]["error"]
    archive = _make_pkg("SE13", "v14.0.0.tgz")
    fm._write_raw_config({"lines": {"SE13": {
        "flash_enabled": False, "version": "v14.0.0.tgz"}}})
    with pytest.raises(fm.PoolDeleteConflict):
        fm.delete_pool_item("SE13", archive.name, reason="UI 手动删除")
    assert "UI 手动删除" in fm.logs(5)[0]["error"]


def test_r5_pool_index_items_reads_shared_lines():
    """R5：pool_index_items 从正确列（r[15]）读取 shared_lines。"""
    archive = _make_pkg("SE13", "v15.0.0.tgz")
    fm.index_package("SE13", archive)
    con = fm._pool_index_conn()
    try:
        con.execute(
            "UPDATE firmware_pool_index SET shared_lines=? "
            "WHERE line='SE13' AND filename=?",
            (json.dumps(["SE13", "SM13"]), archive.name))
        con.commit()
    finally:
        con.close()
    rows = fm.pool_index_items("SE13")
    row = next(r for r in rows if r["filename"] == archive.name)
    assert row["shared_lines"] == ["SE13", "SM13"]
    assert row["imported_at"] in ("", None) or isinstance(row["imported_at"], str)


def test_r2s_shared_delete_removes_line_no_revive_and_keeps_attested():
    """R2-S：删 SE13 后 SM13 shared_lines 不含 SE13、identity 仍 attested；
    再次 share_version(v, [SM13]) 不会重建 SE13 路径。"""
    a = _make_pkg("SE13", "v16.0.0.tgz")
    pool_sm = fm.pool_root() / "SM13"
    pool_sm.mkdir(parents=True, exist_ok=True)
    b = pool_sm / "v16.0.0.tgz"
    os.link(a, b)
    shared = ["SE13", "SM13"]
    for p in (a, b):
        (p.with_name(p.name + ".meta.json")).write_text(
            json.dumps({"shared_lines": shared, "shared_by": "tester",
                        "shared_reason": "共用"}), encoding="utf-8")
    fm._write_raw_config({"lines": {
        "SE13": {"flash_enabled": False, "version": ""},
        "SM13": {"flash_enabled": False, "version": ""}}})
    fm.delete_pool_item("SE13", a.name)
    meta_b = json.loads((pool_sm / (b.name + ".meta.json")).read_text())
    assert "SE13" not in meta_b["shared_lines"]
    items = {i["version"]: i for i in fm.pool_items("SM13")}
    assert items["v16.0.0.tgz"]["identity"] == "attested"
    assert items["v16.0.0.tgz"]["shared_lines"] == ["SM13"]
    # 再次 share 只声明 SM13：不得复活 SE13 硬链接
    res = fm.share_version("v16.0.0.tgz", ["SM13"], operator="tester")
    assert "SE13" not in res["shared_lines"]
    assert not (fm.pool_root() / "SE13" / "v16.0.0.tgz").exists()
    assert b.exists()


def test_r2t_force_degrade_keeps_new_shared_lines_and_warns(monkeypatch):
    """R2-T：原 meta 无 identity 缓存且重算仍降级 → 保留新 shared_lines（不回滚），
    写回 identity 缓存并追加 warning。"""
    a = _make_pkg("SE13", "v17.0.0.tgz")
    pool_sm = fm.pool_root() / "SM13"
    pool_sm.mkdir(parents=True, exist_ok=True)
    b = pool_sm / "v17.0.0.tgz"
    os.link(a, b)
    # 原 meta 只有 shared_lines，没有 identity 缓存
    for p in (a, b):
        (p.with_name(p.name + ".meta.json")).write_text(
            json.dumps({"shared_lines": ["SE13", "SM13"]}), encoding="utf-8")
    fm._write_raw_config({"lines": {
        "SE13": {"flash_enabled": False, "version": ""},
        "SM13": {"flash_enabled": False, "version": ""}}})
    res = fm.delete_pool_item("SE13", a.name)
    meta_b = json.loads((pool_sm / (b.name + ".meta.json")).read_text())
    assert "SE13" not in meta_b["shared_lines"]  # R2-S：不回滚
    assert meta_b.get("identity", {}).get("level") in ("ok", "attested")
    assert meta_b.get("identity_line") == "SM13"
    items = {i["version"]: i for i in fm.pool_items("SM13")}
    assert items["v17.0.0.tgz"]["identity"] == "ok" or \
        items["v17.0.0.tgz"]["identity"] == "attested"
    # 再次 share 不复活 SE13
    out = fm.share_version("v17.0.0.tgz", ["SM13"])
    assert "SE13" not in out["shared_lines"]
    assert not (fm.pool_root() / "SE13" / "v17.0.0.tgz").exists()


def test_r2t_orphan_meta_cleanup_only_target_line_same_name():
    """R2-T：孤立 meta 清理只处理目标线目录下与 version 同名的 meta。"""
    from backend.services.firmware_manager import _cleanup_orphan_meta
    pool = fm.pool_root() / "SE13"
    pool.mkdir(parents=True, exist_ok=True)
    flat = pool / "v18.0.0.tgz.meta.json"
    flat.write_text("{}", encoding="utf-8")
    # 两级嵌套（非池布局）不应被误删
    nested = pool / "other" / "deep" / "v18.0.0.tgz.meta.json"
    nested.parent.mkdir(parents=True, exist_ok=True)
    nested.write_text("{}", encoding="utf-8")
    other_line = fm.pool_root() / "SM13" / "v18.0.0.tgz.meta.json"
    other_line.parent.mkdir(parents=True, exist_ok=True)
    other_line.write_text("{}", encoding="utf-8")
    _cleanup_orphan_meta("SE13", "v18.0.0.tgz")
    assert not flat.exists()
    assert nested.exists()
    assert other_line.exists()
