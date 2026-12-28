"""固件版本管理 M1：配置 / 池扫描 / 状态 / 审计日志。

设计 v0.4：`docs/firmware-version-management-design.md`。
"""
import hashlib
import io
import json
import tarfile
import threading
import time

import pytest

from backend.config import Config
from backend.services import firmware_manager as fm


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    fm._INDEX_BOOTSTRAPPED.clear()
    yield
    fm._INDEX_BOOTSTRAPPED.clear()


def _touch_archive(line: str, name: str, subdir: bool = False, meta: dict = None):
    """造一个身份可验证的包（fw_version.json line + boot 脚本 + md5.txt）。"""
    pool = fm.pool_root() / line
    d = pool / name.rsplit(".", 2)[0] if subdir else pool
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    body = {
        "fw_version.json": json.dumps({"line": line}).encode(),
        "boot_fip.scr": b"fip",
        "boot_emmc.scr": b"emmc",
    }
    with tarfile.open(p, "w:gz") as tf:
        for rel, data in body.items():
            ti = tarfile.TarInfo(f"tftp/{rel}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        lines = "\n".join(f"{hashlib.md5(v).hexdigest()}  {k}"
                          for k, v in body.items()) + "\n"
        blob = lines.encode()
        ti = tarfile.TarInfo("tftp/md5.txt")
        ti.size = len(blob)
        tf.addfile(ti, io.BytesIO(blob))
    if meta is not None:
        (p.with_name(p.name + ".meta.json")).write_text(
            json.dumps(meta), encoding="utf-8")
    return p


def _touch_valid_archive(line: str, name: str, manifest_line: str = None):
    """造一个能通过身份实测的合法小包（fw_version + boot 脚本 + md5.txt）。"""
    import hashlib
    import io
    import tarfile
    pool = fm.pool_root() / line
    pool.mkdir(parents=True, exist_ok=True)
    archive = pool / name
    body = {"kernel.bin": b"k", "boot_fip.scr": b"f",
            "boot_emmc.scr": b"e"}
    if manifest_line:
        body["fw_version.json"] = json.dumps({"line": manifest_line}).encode()
    with tarfile.open(archive, "w:gz") as tf:
        for rel, data in body.items():
            ti = tarfile.TarInfo(f"tftp/{rel}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        blob = "\n".join(f"{hashlib.md5(d).hexdigest()}  {rel}"
                         for rel, d in body.items()).encode() + b"\n"
        ti = tarfile.TarInfo("tftp/md5.txt")
        ti.size = len(blob)
        tf.addfile(ti, io.BytesIO(blob))
    return archive


def _touch_manifest_archive(line: str, name: str, manifest: dict):
    pool = fm.pool_root() / line
    pool.mkdir(parents=True, exist_ok=True)
    archive = pool / name
    body = {
        "fw_version.json": json.dumps(manifest, ensure_ascii=False).encode(),
        "boot_fip.scr": b"fip",
        "boot_emmc.scr": b"emmc",
        "kernel.bin": b"kernel",
    }
    with tarfile.open(archive, "w:gz") as tf:
        for rel, data in body.items():
            ti = tarfile.TarInfo(f"tftp/{rel}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        blob = "\n".join(
            f"{hashlib.md5(data).hexdigest()}  {rel}"
            for rel, data in body.items()) + "\n"
        ti = tarfile.TarInfo("tftp/md5.txt")
        ti.size = len(blob.encode())
        tf.addfile(ti, io.BytesIO(blob.encode()))
    fm.measure_identity(line, name)
    fm.index_package(line, archive)
    return archive


# ------------------------------------------------------------------ 默认与开关
def test_defaults_feature_off_and_se13_not_flashing():
    assert fm.enabled() is False
    cfg = fm.line_config("SE13")
    assert cfg["flash_enabled"] is False
    assert cfg["version"] == ""
    assert cfg["verify_work_order_fw"] is True


def test_feature_flag_roundtrip():
    fm.set_enabled(True)
    assert fm.enabled() is True
    fm.set_enabled(False)
    assert fm.enabled() is False


def test_config_roundtrip(monkeypatch):
    _touch_valid_archive("SE13", "se13_20261221.tgz", "SE13")
    cfg = fm.save_line_config("SE13", True, "se13_20261221.tgz",
                              False, updated_by="tester",
                              allow_unverified=True, reason="test")
    assert cfg["flash_enabled"] is True
    assert cfg["version"] == "se13_20261221.tgz"
    assert cfg["verify_work_order_fw"] is False
    assert cfg["updated_by"] == "tester"
    again = fm.line_config("SE13")
    assert again["flash_enabled"] is True
    assert again["version"] == "se13_20261221.tgz"


def test_enable_requires_existing_version():
    with pytest.raises(ValueError, match="必须选择固件版本"):
        fm.save_line_config("SE13", True, "", True)
    with pytest.raises(ValueError, match="固件池里没有该版本"):
        fm.save_line_config("SE13", True, "nope.tgz", True)


def test_invalid_lines_and_versions_rejected():
    for bad in ("../SE13", "SE13/..", "", "A" * 20):
        assert fm.valid_line(bad) is False
        with pytest.raises(ValueError):
            fm.line_config(bad)
    for bad in ("../../etc/passwd", ".hidden.tgz", "a/b.tgz",
                "x" * 129, ""):
        assert fm.valid_version(bad) is False
    assert fm.valid_version("se13_20261221.tgz") is True


# ------------------------------------------------------------------ 池扫描
def test_pool_scan_flat_and_nested_layout():
    _touch_archive("SE13", "se13_a.tgz", meta={"imported_at": "2026-12-26 10:00:00",
                                               "source": "remote"})
    _touch_archive("SE13", "se13_b.tgz", subdir=True)
    items = fm.pool_items("SE13")
    names = [i["version"] for i in items]
    assert names == ["se13_a.tgz", "se13_b.tgz"]
    a = next(i for i in items if i["version"] == "se13_a.tgz")
    assert a["has_meta"] is True
    assert a["source"] == "remote"
    b = next(i for i in items if i["version"] == "se13_b.tgz")
    assert b["has_meta"] is False


def test_pool_scan_skips_unsafe_names():
    _touch_archive("SE13", "se13_ok.tgz")
    pool = fm.pool_root() / "SE13"
    (pool / "bad name.tgz").write_bytes(b"x")
    names = [i["version"] for i in fm.pool_items("SE13")]
    assert names == ["se13_ok.tgz"]


def test_applied_flag_marks_current_version():
    _touch_archive("SE13", "se13_20261221.tgz")
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / fm.APPLIED_NAME).write_text(json.dumps(
        {"line": "SE13", "version": "se13_20261221.tgz", "md5_ok": True}),
        encoding="utf-8")
    items = fm.pool_items("SE13")
    assert items[0]["applied"] is True


# ------------------------------------------------------------------ 根目录状态
def test_root_state_counts_package_and_keep_files():
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    for name in ("boot.scr", "boot_emmc.scr", "md5.txt"):
        (root / name).write_bytes(b"x")
    for name in ("oem_192_168_1_9.bin", "config.txt", "fw_version.json"):
        (root / name).write_bytes(b"x")
    st = fm.root_state("SE13")
    assert st["files"] == 6
    assert st["package_files"] == 3
    assert st["keep_files"] == 3
    assert st["has_package"] is True


# ------------------------------------------------------------------ SM13 迁移
def test_sm13_migration_enables_and_binds_pool_version():
    _touch_archive("SM13", "sm13_20261221.tgz")
    cfg = fm.line_config("SM13")
    assert cfg["flash_enabled"] is True
    assert cfg["version"] == "sm13_20261221.tgz"
    assert cfg["updated_by"] == "migration"


def test_sm13_migration_without_pool_leaves_note():
    cfg = fm.line_config("SM13")
    assert cfg["flash_enabled"] is True
    assert cfg["version"] == ""
    assert "导入后需绑定" in (cfg.get("migration_note") or "")


# ------------------------------------------------------------------ 审计日志
def test_apply_log_write_and_list():
    row_id = fm.add_log("SE13", "se13_20261221.tgz", "apply", "success",
                        files=66, bytes_=1234, md5_ok=True,
                        operator="tester", source="api")
    assert row_id > 0
    rows = fm.logs(10)
    assert rows and rows[0]["action"] == "apply"
    assert rows[0]["md5_ok"] == 1
    assert rows[0]["files"] == 66


# ------------------------------------------------------------------ API
def test_api_state_pool_config_logs(client):
    _touch_valid_archive("SE13", "se13_20261221.tgz", "SE13")
    r = client.get("/api/v1/firmware/state", params={"line": "SE13"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is False
    assert body["config"]["flash_enabled"] is False
    assert body["pool_count"] == 1

    r = client.get("/api/v1/firmware/pool", params={"line": "SE13"})
    assert r.status_code == 200
    assert r.json()["items"][0]["version"] == "se13_20261221.tgz"

    r = client.put("/api/v1/firmware/config", json={
        "line": "SE13", "flash_enabled": True,
        "version": "se13_20261221.tgz", "verify_work_order_fw": True,
        "operator": "api"})
    assert r.status_code == 200, r.text
    assert r.json()["config"]["flash_enabled"] is True

    r = client.get("/api/v1/firmware/logs")
    assert r.status_code == 200
    assert "items" in r.json()


def test_api_rejects_path_traversal_version(client):
    r = client.get("/api/v1/firmware/pool/SE13/../../etc/passwd")
    assert r.status_code in (400, 404)
    r = client.get("/api/v1/firmware/state", params={"line": "../SE13"})
    assert r.status_code == 400
    r = client.put("/api/v1/firmware/config", json={
        "line": "SE13", "flash_enabled": True, "version": "../x.tgz"})
    assert r.status_code == 400


def test_api_pool_item_404_and_bad_line(client):
    # 单段路径不匹配 /pool/{line}/{version}
    assert client.get("/api/v1/firmware/pool/NOPE").status_code == 404
    # 未知产品线在池里没有条目 → 404；非法版本名（以 . 开头）→ 400
    assert client.get("/api/v1/firmware/pool/NOPE/x.tgz").status_code == 404
    assert client.get("/api/v1/firmware/pool/SE13/.hidden.tgz").status_code == 400
    r = client.get("/api/v1/firmware/pool/SE13/none.tgz")
    assert r.status_code == 404

# ------------------------------------------------------------------ 池索引 / resolve
def test_resolve_pool_package_priority():
    a = _touch_manifest_archive("SE13", "a.tgz", {
        "line": "SE13", "release_version": "R1", "build_id": "B1",
        "build_time": "2026-12-21T10:00:00+08:00",
        "sdk": "2.4", "libsophon": "0.4.16", "uboot": "u1", "kernel": "k1"})
    b = _touch_manifest_archive("SE13", "b.tgz", {
        "line": "SE13", "release_version": "R2", "build_id": "B2",
        "build_time": "2026-12-22T10:00:00+08:00",
        "sdk": "2.4", "libsophon": "0.4.16", "uboot": "u2", "kernel": "k2"})
    sha_a = hashlib.sha256(a.read_bytes()).hexdigest()
    by_sha = fm.resolve_pool_package("SE13", package_sha256=sha_a)
    assert by_sha["status"] == "ok" and by_sha["item"]["filename"] == "a.tgz"
    by_rel = fm.resolve_pool_package("SE13", release_version="R2")
    assert by_rel["status"] == "ok" and by_rel["item"]["filename"] == "b.tgz"
    by_manifest = fm.resolve_pool_package(
        "SE13", manifest={"uboot": "u1", "kernel": "k1"})
    assert by_manifest["status"] == "ok"
    assert by_manifest["item"]["filename"] == "a.tgz"


def test_resolve_pool_package_fw_version_falls_back_to_package_name():
    """C 口径：fw_version 只填一个字符串，允许是包版本/文件名。

    当前包可能没有 release_version（如 sm13_20261221.tgz），此时按包名
    精确兜底；有 release_version 时仍优先按 release_version 匹配。
    """
    _touch_manifest_archive("SE13", "sm13_20261221.tgz", {
        "line": "SE13", "sdk": "2.4", "libsophon": "0.4.16",
        "uboot": "u", "kernel": "k"})
    for given in ("sm13_20261221", "sm13_20261221.tgz"):
        res = fm.resolve_pool_package("SE13", release_version=given)
        assert res["status"] == "ok", res
        assert res["item"]["filename"] == "sm13_20261221.tgz"
    assert fm.resolve_pool_package(
        "SE13", release_version="nope")["status"] == "not_found"

    _touch_manifest_archive("SE13", "v2.tgz", {
        "line": "SE13", "release_version": "V2", "sdk": "2.4",
        "libsophon": "0.4.16", "uboot": "u", "kernel": "k"})
    res = fm.resolve_pool_package("SE13", release_version="V2")
    assert res["status"] == "ok" and res["item"]["filename"] == "v2.tgz"


def test_resolve_pool_package_ambiguous_and_not_found():
    for name in ("x.tgz", "y.tgz"):
        _touch_manifest_archive("SE13", name, {
            "line": "SE13", "release_version": "DUP",
            "uboot": "u", "kernel": "k"})
    dup = fm.resolve_pool_package("SE13", release_version="DUP")
    assert dup["status"] == "ambiguous"
    assert len(dup["candidates"]) >= 2
    miss = fm.resolve_pool_package("SE13", manifest={"uboot": "nope"})
    assert miss["status"] == "not_found"
    assert miss["candidates"]


def test_resolve_pool_package_excludes_suspect():
    bad = _touch_manifest_archive("SE13", "bad.tgz", {
        "line": "SM13", "release_version": "BAD",
        "uboot": "u", "kernel": "k"})
    sha = hashlib.sha256(bad.read_bytes()).hexdigest()
    res = fm.resolve_pool_package("SE13", package_sha256=sha)
    assert res["status"] == "not_found"
    rows = fm.pool_index_items("SE13")
    assert any(r["filename"] == "bad.tgz" and r["identity"] == "suspect"
               for r in rows)


def test_rebuild_pool_index_idempotent():
    _touch_manifest_archive("SE13", "z.tgz", {
        "line": "SE13", "release_version": "Z1",
        "uboot": "u", "kernel": "k"})
    first = fm.rebuild_pool_index("SE13")
    second = fm.rebuild_pool_index("SE13")
    assert first["indexed"] == second["indexed"] == 1
    rows = fm.pool_index_items("SE13")
    assert len(rows) == 1

def test_api_pool_resolve_200_409_404(client):
    _touch_manifest_archive("SE13", "api_a.tgz", {
        "line": "SE13", "release_version": "API_R1",
        "uboot": "u1", "kernel": "k1"})
    r = client.get("/api/v1/firmware/pool/resolve", params={
        "line": "SE13", "release_version": "API_R1"})
    assert r.status_code == 200, r.text
    assert r.json()["item"]["filename"] == "api_a.tgz"

    for name in ("dup_a.tgz", "dup_b.tgz"):
        _touch_manifest_archive("SE13", name, {
            "line": "SE13", "release_version": "API_DUP",
            "uboot": "u", "kernel": "k"})
    r = client.get("/api/v1/firmware/pool/resolve", params={
        "line": "SE13", "release_version": "API_DUP"})
    assert r.status_code == 409, r.text
    assert len(r.json()["detail"]["candidates"]) >= 2

    r = client.get("/api/v1/firmware/pool/resolve", params={
        "line": "SE13", "package_sha256": "0" * 64})
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["candidates"]

def _touch_attested_archive(line: str, name: str):
    archive = _touch_valid_archive(line, name)
    fm.measure_identity(line, name, attested=True,
                        attested_by="pm", reason="shared firmware")
    fm.index_package(line, archive)
    return archive


def test_resolve_attested_requires_explicit_flag():
    a = _touch_attested_archive("SE13", "att.tgz")
    sha = hashlib.sha256(a.read_bytes()).hexdigest()
    default = fm.resolve_pool_package("SE13", package_sha256=sha)
    assert default["status"] == "not_ready"
    got = fm.resolve_pool_package("SE13", package_sha256=sha,
                                  allow_attested=True, operator="pm",
                                  reason="shared SM13 firmware")
    assert got["status"] == "ok" and got["attested"] is True
    assert got["item"]["identity"] == "attested"
    assert got["attest_by"] == "pm"
    with pytest.raises(ValueError, match="operator 和 reason"):
        fm.resolve_pool_package("SE13", package_sha256=sha,
                                allow_attested=True)


def test_resolve_pending_package_not_ready():
    archive = _touch_valid_archive("SE13", "pending.tgz")
    meta = fm.read_meta(archive)
    meta["identity_pending"] = True
    meta["inspect_state"] = "pending"
    fm.write_meta(archive, meta)
    fm.index_package("SE13", archive, meta=meta)
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    res = fm.resolve_pool_package("SE13", package_sha256=sha)
    assert res["status"] == "not_ready"
    assert "未校验" in res["reason"]


def test_index_skips_empty_sha(monkeypatch):
    archive = _touch_valid_archive("SE13", "nohash.tgz")
    monkeypatch.setattr(fm, "_file_sha256", lambda p: "")
    res = fm.index_package("SE13", archive, meta={})
    assert res.get("skipped") is True
    assert not any(r["filename"] == "nohash.tgz"
                   for r in fm.pool_index_items("SE13"))


def test_resolve_does_not_rebuild_or_reread_big_packages(monkeypatch):
    _touch_manifest_archive("SE13", "perf.tgz", {
        "line": "SE13", "release_version": "PERF1",
        "uboot": "u", "kernel": "k"})
    calls = {"rebuild": 0, "tar": 0, "sha": 0}
    monkeypatch.setattr(fm, "rebuild_pool_index",
                        lambda *a, **kw: calls.__setitem__("rebuild", calls["rebuild"] + 1))
    monkeypatch.setattr(fm, "read_package_manifest",
                        lambda *a, **kw: calls.__setitem__("tar", calls["tar"] + 1) or {})
    monkeypatch.setattr(fm, "_file_sha256",
                        lambda *a, **kw: calls.__setitem__("sha", calls["sha"] + 1) or "")
    got = fm.resolve_pool_package("SE13", release_version="PERF1")
    assert got["status"] == "ok"
    got2 = fm.resolve_pool_package("SE13", release_version="PERF1")
    assert got2["status"] == "ok"
    fm.pool_items("SE13", with_identity=False)
    assert calls == {"rebuild": 0, "tar": 0, "sha": 0}


def test_api_pool_resolve_allow_attested(client):
    a = _touch_attested_archive("SE13", "api_att.tgz")
    sha = hashlib.sha256(a.read_bytes()).hexdigest()
    r = client.get("/api/v1/firmware/pool/resolve", params={
        "line": "SE13", "package_sha256": sha})
    assert r.status_code == 409, r.text
    r = client.get("/api/v1/firmware/pool/resolve", params={
        "line": "SE13", "package_sha256": sha,
        "allow_attested": "true", "operator": "pm", "reason": "shared"})
    assert r.status_code == 200, r.text
    assert r.json()["item"]["identity"] == "attested"

# ------------------------------------------------------------------ P1-0 lines / pending
def test_manifest_lines_shared_and_unknown():
    shared = {
        "line": "SE13", "lines": ["SM13"], "release_version": "SHARED1",
        "uboot": "u", "kernel": "k",
    }
    _touch_manifest_archive("SE13", "shared.tgz", shared)
    rows = fm.pool_index_items("SE13")
    item = next(r for r in rows if r["filename"] == "shared.tgz")
    assert item["identity"] == "ok" and item["eligible_auto"] is True
    assert fm._manifest_eligible("SE13", shared, "ok") is True
    assert fm._manifest_eligible("SM13", shared, "ok") is True
    assert fm._manifest_eligible("XX99", shared, "ok") is False

    bad = {
        "line": "SE13", "lines": ["XX99"], "release_version": "BADLINE",
        "uboot": "u", "kernel": "k",
    }
    _touch_manifest_archive("SE13", "badline.tgz", bad)
    rows = fm.pool_index_items("SE13")
    item = next(r for r in rows if r["filename"] == "badline.tgz")
    assert item["identity"] == "suspect"
    assert item["eligible_auto"] is False


def test_resume_pending_inspects_after_restart():
    archive = _touch_manifest_archive("SE13", "resume.tgz", {
        "line": "SE13", "release_version": "RESUME1",
        "uboot": "u", "kernel": "k"})
    meta = fm.read_meta(archive)
    meta["identity_pending"] = True
    meta["inspect_state"] = "pending"
    meta.pop("identity", None)
    fm.write_meta(archive, meta)
    fm.index_package("SE13", archive, meta=meta)
    assert any(r["inspect_state"] == "pending"
               for r in fm.pool_index_items("SE13")
               if r["filename"] == "resume.tgz")
    fm.resume_pending_inspects()
    for _ in range(100):
        item = next(r for r in fm.pool_index_items("SE13")
                    if r["filename"] == "resume.tgz")
        if item["inspect_state"] != "pending":
            break
        time.sleep(0.05)
    assert item["inspect_state"] == "ready"


def test_inspect_concurrency_limit(monkeypatch):
    a = _touch_valid_archive("SE13", "conc_a.tgz")
    b = _touch_valid_archive("SE13", "conc_b.tgz")
    state = {"running": 0, "max": 0}
    lock = threading.Lock()

    def slow_measure(line, name, *args, **kwargs):
        with lock:
            state["running"] += 1
            state["max"] = max(state["max"], state["running"])
        time.sleep(0.08)
        with lock:
            state["running"] -= 1
        return {"level": "ok", "reasons": []}

    monkeypatch.setattr(fm, "measure_identity", slow_measure)
    with fm._INSPECT_LOCK:
        fm._INSPECT_MAX_SEEN = 0
    ts = [threading.Thread(target=fm._auto_inspect_import, args=("SE13", x))
          for x in (a, b)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert state["max"] == 1
    assert fm._INSPECT_MAX_SEEN == 1


def test_resolve_failed_inspect_returns_not_ready():
    archive = _touch_valid_archive("SE13", "failed.tgz")
    meta = fm.read_meta(archive)
    meta["inspect_state"] = "failed"
    meta["inspect_error"] = "md5_failed"
    fm.write_meta(archive, meta)
    fm.index_package("SE13", archive, meta=meta)
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    res = fm.resolve_pool_package("SE13", package_sha256=sha)
    assert res["status"] == "not_ready"
    assert "校验失败" in res["reason"] and "md5_failed" in res["reason"]



def test_pool_marks_test_placeholder():
    pool = fm.pool_root() / "SE13"
    pool.mkdir(parents=True, exist_ok=True)
    (pool / "se13_testpkg.tgz").write_bytes(b"x" * 308)
    _touch_valid_archive("SE13", "se13_real.tgz", "SE13")
    items = {i["filename"]: i for i in fm.pool_items("SE13", with_identity=False)}
    assert items["se13_testpkg.tgz"]["is_test_placeholder"] is True
    assert "测试占位" in items["se13_testpkg.tgz"]["placeholder_reason"]
    assert items["se13_real.tgz"]["is_test_placeholder"] is False


def test_api_state_includes_active_tasks(client, monkeypatch):
    from backend.api import firmware_api
    monkeypatch.setattr(firmware_api, "_active_tasks", lambda line: ["t1(running)"])
    r = client.get("/api/v1/firmware/state", params={"line": "SE13"})
    assert r.status_code == 200, r.text
    assert r.json()["active_tasks"] == ["t1(running)"]


def test_api_pool_line_default(client):
    """池接口 line_default 直接来自 cfg/firmware_config.json，未知线为 null。"""
    (Config.CFG_DIR / "firmware_config.json").write_text(json.dumps({
        "version_management": {"enabled": True},
        "lines": {
            "SE13": {"flash_enabled": False,
                     "version": "sm13_20261221.tgz"},
            "SM13": {"flash_enabled": True,
                     "version": "sm13_20261221.tgz"},
        },
    }), encoding="utf-8")

    r = client.get("/api/v1/firmware/pool", params={"line": "SE13"})
    assert r.status_code == 200, r.text
    assert r.json()["line_default"] == {
        "flash_enabled": False, "version": "sm13_20261221.tgz"}

    r = client.get("/api/v1/firmware/pool", params={"line": "SM13"})
    assert r.status_code == 200, r.text
    assert r.json()["line_default"] == {
        "flash_enabled": True, "version": "sm13_20261221.tgz"}

    r = client.get("/api/v1/firmware/pool", params={"line": "NOPE"})
    assert r.status_code == 200, r.text
    assert r.json()["line"] == "NOPE"
    assert r.json()["items"] == []
    assert r.json()["line_default"] is None
