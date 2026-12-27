"""P1-1 firmware_prepare：no_flash / flash / lease / 审计 / API。

全部使用临时 DATA_DIR/CFG_DIR，不接板、不部署。
"""
import hashlib
import io
import json
import sqlite3
import tarfile
import time

import pytest

from backend.config import Config
from backend.services import firmware_manager as fm
from backend.services import firmware_prepare as fp


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    fm._INDEX_BOOTSTRAPPED.clear()
    fm._ALERT_STATE.clear()
    # 单测不启动真实 TFTP/循环 manager；busy 场景在用例里显式 stub。
    monkeypatch.setattr(fp, "_tftp_busy_reason", lambda line="": "")
    _write_cfg()
    yield
    fm._INDEX_BOOTSTRAPPED.clear()


def _write_cfg(auto=True, flash=False, version=""):
    raw = {
        "version_management": {"enabled": True},
        "auto_provision": {"enabled": auto},
        "lines": {
            "SE13": {"flash_enabled": flash, "version": version,
                     "verify_work_order_fw": True},
            "SM13": {"flash_enabled": flash, "version": version,
                     "verify_work_order_fw": True},
        },
    }
    fm.config_path().write_text(json.dumps(raw), encoding="utf-8")


def _make_pkg(line="SE13", name="se13_20261221.tgz", release="SE13_V2.4.0",
              bad_md5=False):
    pool = fm.pool_root() / line
    pool.mkdir(parents=True, exist_ok=True)
    archive = pool / name
    body = {
        "fw_version.json": json.dumps(
            {"line": line, "release_version": release, "sdk": "2.4",
             "libsophon": "0.4.16", "uboot": "u-boot-1",
             "kernel": "kernel-1"}).encode(),
        "boot_fip.scr": b"fip",
        "boot_emmc.scr": b"emmc",
        "kernel.bin": b"kernel",
    }
    entries = {k: hashlib.md5(v).hexdigest() for k, v in body.items()}
    with tarfile.open(archive, "w:gz") as tf:
        for rel, data in body.items():
            ti = tarfile.TarInfo(f"tftp/{rel}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        digest = {k: ("0" * 32 if bad_md5 else v) for k, v in entries.items()}
        blob = ("\n".join(f"{d}  {k}" for k, d in digest.items()) + "\n").encode()
        ti = tarfile.TarInfo("tftp/md5.txt")
        ti.size = len(blob)
        tf.addfile(ti, io.BytesIO(blob))
    return archive


def _index_ok(line="SE13", name="se13_20261221.tgz", release="SE13_V2.4.0"):
    archive = _make_pkg(line, name, release)
    ident = fm.measure_identity(line, name)
    assert ident["level"] == "ok", ident
    fm.index_package(line, archive)
    return archive


def _order(line="SE13", mode="no_flash", target=None, code="AATEKHP8"):
    fw = {"mode": mode}
    if target is not None:
        fw["target"] = target
    return {"test_code": code, "wo_no": "WO-1", "product_model": line,
            "firmware": fw}


def _set_applied_root(line="SE13", extra=None):
    root = fm.firmware_root(line)
    root.mkdir(parents=True, exist_ok=True)
    files = {"boot_fip.scr": b"fip", "boot_emmc.scr": b"emmc"}
    files.update(extra or {})
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (root / "oem_KEEP.bin").write_bytes(b"oem")
    (root / "config.txt").write_text("keep", encoding="utf-8")
    (root / ".applied_version").write_text(json.dumps({
        "line": line, "version": "old.tgz",
        "files_list": sorted(files),
    }), encoding="utf-8")
    return root


def _lease_rows(line="SE13"):
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"))
    try:
        fp._ensure_tables(con)
        return con.execute(
            "SELECT * FROM firmware_policy_leases WHERE line=?",
            (line,)).fetchall()
    finally:
        con.close()


def test_prepare_no_flash_deletes_only_applied_files():
    root = _set_applied_root()
    rec = fp.prepare(order=_order(mode="no_flash"), operator="tester")
    assert rec["status"] == "prepared_no_flash"
    assert not (root / "boot_fip.scr").exists()
    assert not (root / "boot_emmc.scr").exists()
    assert (root / "oem_KEEP.bin").exists()
    assert (root / "config.txt").exists()
    assert not (root / ".applied_version").exists()
    assert fm.root_state("SE13")["package_files"] == 0
    logs = fm.logs(20)
    assert any(x["action"] == "firmware_prepare" and x["status"] == "success"
               for x in logs)


def test_prepare_no_flash_refuses_extra_files():
    root = _set_applied_root()
    (root / "manual.bin").write_bytes(b"x")
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="no_flash"), operator="tester")
    assert e.value.code == "fw_root_not_clean", e.value.detail
    assert (root / "manual.bin").exists()
    assert (root / "boot_fip.scr").exists()


def test_prepare_flash_resolves_applies_and_audits():
    _index_ok()
    order = _order(mode="flash", target={
        "line": "SE13", "release_version": "SE13_V2.4.0"})
    rec = fp.prepare(order=order, operator="tester")
    assert rec["status"] == "prepared_flash"
    assert rec["package_version"] == "se13_20261221.tgz"
    root = fm.firmware_root("SE13")
    assert (root / "boot_fip.scr").is_file()
    assert (root / "kernel.bin").is_file()
    applied = fm.read_applied("SE13")
    assert applied["version"] == "se13_20261221.tgz"
    assert applied["files_list"]
    assert fm.root_state("SE13")["package_files"] > 0
    logs = fm.logs(20)
    assert any(x["action"] == "firmware_prepare" and x["status"] == "success"
               for x in logs)


def test_prepare_no_flash_with_target_rejected():
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="no_flash", target={
            "release_version": "SE13_V2.4.0"}))
    assert e.value.code == "fw_target_not_allowed"
    assert e.value.status_code == 400
    assert _lease_rows() == []


def test_prepare_rejects_tftp_busy(monkeypatch):
    monkeypatch.setattr(fp, "_tftp_busy_reason",
                        lambda line="": "最近 3 秒有 TFTP 传输")
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="no_flash"))
    assert e.value.code == "fw_tftp_busy"
    assert e.value.status_code == 409
    assert e.value.detail.get("idle_seconds") == 30
    assert _lease_rows() == []


def test_prepare_tftp_check_error_fails_closed(monkeypatch):
    def _boom(line=""):
        raise RuntimeError("tftp status unavailable")
    monkeypatch.setattr(fp, "_tftp_busy_reason", _boom)
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="no_flash"))
    assert e.value.code == "fw_tftp_busy"
    assert e.value.status_code == 409
    assert _lease_rows() == []


def test_prepare_release_allows_policy_switch():
    _index_ok()
    first = fp.prepare(order=_order(mode="no_flash"), operator="tester")
    assert _lease_rows()
    released = fp.release(first["prepare_id"])
    assert released["released"] == 1
    assert _lease_rows() == []
    second = fp.prepare(order=_order(mode="flash", target={
        "release_version": "SE13_V2.4.0"}), operator="tester")
    assert second["status"] == "prepared_flash"


def test_prepare_flash_sha_must_be_full_64_hex():
    _index_ok()
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="flash", target={
            "package_sha256": "abc123", "line": "SE13"}))
    assert e.value.code == "fw_sha_invalid"
    assert e.value.status_code == 400


def test_prepare_lease_blocks_different_policy():
    _index_ok()
    first = fp.prepare(order=_order(mode="no_flash"), operator="tester")
    assert first["status"] == "prepared_no_flash"
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="flash", target={
            "release_version": "SE13_V2.4.0"}), operator="tester2")
    assert e.value.code == "fw_policy_conflict"
    assert e.value.status_code == 409


def test_prepare_same_policy_can_share_lease():
    _index_ok()
    fp.prepare(order=_order(mode="no_flash"), operator="tester")
    rec = fp.prepare(order=_order(mode="no_flash"), operator="tester2")
    assert rec["status"] == "prepared_no_flash"
    assert len(_lease_rows()) >= 1


def test_prepare_rejects_when_line_task_running():
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"))
    con.execute("CREATE TABLE web_test_records (test_id TEXT, test_type TEXT, "
                "product_model TEXT, status TEXT)")
    con.execute("INSERT INTO web_test_records VALUES('t1','se13_interface_test',"
                "'SE13','running')")
    con.commit()
    con.close()
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="no_flash"))
    assert e.value.code == "fw_line_busy"
    assert e.value.status_code == 409


def test_prepare_package_not_found_releases_lease():
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="flash", target={
            "release_version": "NO_SUCH_RELEASE"}))
    assert e.value.code == "fw_package_not_found"
    assert e.value.status_code == 404
    assert _lease_rows() == []


def test_prepare_apply_failure_does_not_report_success(monkeypatch):
    archive = _make_pkg(bad_md5=True)
    fake_item = {"filename": archive.name, "version": archive.name,
                 "sha256": fm._file_sha256(archive), "bytes": archive.stat().st_size,
                 "release_version": "SE13_V2.4.0", "identity": "ok",
                 "eligible_auto": True}
    monkeypatch.setattr(fp.fm, "resolve_pool_package",
                        lambda *a, **k: {"status": "ok",
                                         "selector": "release_version",
                                         "item": fake_item})
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(mode="flash", target={
            "release_version": "SE13_V2.4.0"}))
    assert e.value.status_code == 409
    assert not (fm.read_applied("SE13").get("version"))
    assert (root / "config.txt").exists()
    assert _lease_rows() == []


def test_prepare_line_mismatch_and_mode_required():
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(order=_order(line="SE13", mode="flash", target={
            "line": "SM13", "release_version": "x"}))
    assert e.value.code == "fw_line_mismatch"
    with pytest.raises(fp.PrepareError) as e2:
        fp.prepare(order={"test_code": "X", "product_model": "SE13",
                          "firmware": {"target": {"release_version": "x"}}})
    assert e2.value.code == "fw_mode_required"


def test_prepare_default_mode_from_line_config():
    _write_cfg(flash=False)
    fp.prepare(order={"test_code": "A", "product_model": "SE13",
                      "firmware": {}})
    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"))
    try:
        pid = con.execute("SELECT prepare_id FROM firmware_prepare").fetchone()[0]
    finally:
        con.close()
    rec = fp.get(pid)
    assert rec["mode"] == "no_flash"
    assert rec["policy_source"] == "line_default"


def test_prepare_default_flash_uses_bound_version():
    _write_cfg(flash=True, version="se13_20261221.tgz")
    _index_ok()
    rec = fp.prepare(order={"test_code": "A", "product_model": "SE13",
                            "firmware": {}})
    assert rec["status"] == "prepared_flash"
    assert rec["mode"] == "flash"
    assert rec["policy_source"] == "line_default"
    assert rec["package_version"] == "se13_20261221.tgz"


def test_prepare_order_not_found(monkeypatch):
    def _boom(*a, **k):
        raise ValueError("产测码不存在")
    monkeypatch.setattr(fp.idh_service, "fetch_work_order", _boom)
    with pytest.raises(fp.PrepareError) as e:
        fp.prepare(test_code="NOPE")
    assert e.value.code == "fw_order_not_found"
    assert e.value.status_code == 404


def test_api_prepare_requires_flag_and_returns_record(client):
    _write_cfg(auto=False)
    r = client.post("/api/v1/firmware/prepare",
                    json={"test_code": "AATEKHP8"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "fw_auto_provision_disabled"

    _write_cfg(auto=True)
    _set_applied_root()
    order = _order(mode="no_flash")
    monkeypatch_order = order
    import backend.services.firmware_prepare as fpm
    orig = fpm.idh_service.fetch_work_order
    fpm.idh_service.fetch_work_order = lambda *a, **k: monkeypatch_order
    try:
        r = client.post("/api/v1/firmware/jobs",
                        json={"test_code": "AATEKHP8", "operator": "tester"})
        assert r.status_code == 200, r.text
        job_id = r.json()["job_id"]
        assert job_id
        job = {}
        for _ in range(50):
            j = client.get(f"/api/v1/firmware/jobs/{job_id}")
            assert j.status_code == 200, j.text
            job = j.json()["data"]
            if job.get("status") in ("done", "failed", "interrupted"):
                break
            time.sleep(0.02)
        assert job.get("status") == "done", job
        pid = job.get("prepare_id")
        assert pid
        g = client.get(f"/api/v1/firmware/prepare/{pid}")
        assert g.status_code == 200
        assert g.json()["data"]["prepare_id"] == pid
        rel = client.post(f"/api/v1/firmware/prepare/{pid}/release")
        assert rel.status_code == 200, rel.text
        assert rel.json()["data"]["released"] == 1
        assert _lease_rows() == []
        rel2 = client.post(f"/api/v1/firmware/prepare/{pid}/release")
        assert rel2.status_code == 200
        assert rel2.json()["data"]["released"] == 0
    finally:
        fpm.idh_service.fetch_work_order = orig
    g = client.get("/api/v1/firmware/prepare/nope")
    assert g.status_code == 404


def test_no_flash_removes_root_archive_link_but_keeps_pool():
    import os
    archive = _make_pkg()
    pool_sha = fm._file_sha256(archive)
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "oem_KEEP.bin").write_bytes(b"oem")
    (root / "config.txt").write_text("keep", encoding="utf-8")
    os.link(archive, root / "tftp.tgz")
    (root / ".applied_version").write_text(json.dumps({
        "line": "SE13", "version": "old.tgz", "files_list": [],
    }), encoding="utf-8")
    res = fm.clean_applied_files("SE13", operator="tester")
    assert res["ok"] is True, res
    assert "tftp.tgz" in res["archives_removed"]
    assert not (root / "tftp.tgz").exists()
    assert archive.is_file()
    assert fm._file_sha256(archive) == pool_sha
    assert fm.root_state("SE13")["package_files"] == 0
    assert (root / "oem_KEEP.bin").exists()
    assert (root / "config.txt").exists()


def _wait_job(job_id, timeout=5.0):
    end = time.time() + timeout
    last = {}
    while time.time() < end:
        last = fp.get_job(job_id)
        if last.get("status") in ("done", "failed", "interrupted"):
            return last
        time.sleep(0.02)
    return last


def test_job_no_flash_done_and_ready_when_clean():
    _set_applied_root()
    first = fp.start_job(order=_order(mode="no_flash"), operator="tester")
    assert first["job_id"]
    done = _wait_job(first["job_id"])
    assert done["status"] == "done", done
    assert done["stage"] == "done"
    assert done["percent"] == 100
    assert done["prepare_id"]
    fp.release(done["prepare_id"])
    # 清理后根已干净：再次拉码无需 job
    again = fp.start_job(order=_order(mode="no_flash"), operator="tester2")
    assert again.get("ready") is True
    assert again.get("skipped") is True
    assert again.get("job_id") == ""


def test_job_flash_done_and_conflict_after_success():
    archive = _index_ok()
    sha = fm._file_sha256(archive)
    job = fp.start_job(order=_order(mode="flash", target={
        "package_sha256": sha}), operator="tester")
    done = _wait_job(job["job_id"])
    assert done["status"] == "done", done
    assert done["bytes_total"] >= 0
    with pytest.raises(fp.PrepareError) as e:
        fp.start_job(order=_order(mode="no_flash"), operator="tester2")
    assert e.value.code in ("fw_policy_conflict", "fw_line_busy")
    fp.release(done["prepare_id"])


def test_job_idempotent_when_root_already_has_package():
    archive = _index_ok()
    sha = fm._file_sha256(archive)
    first = fp.start_job(order=_order(mode="flash", target={
        "package_sha256": sha}), operator="tester")
    done1 = _wait_job(first["job_id"])
    assert done1["status"] == "done"
    fp.release(done1["prepare_id"])
    # 同包再次准备应直接完成，跳过解压（同步路径验证 idempotence）
    rec = fp.prepare(order=_order(mode="flash", target={
        "package_sha256": sha}), operator="tester")
    assert rec["status"] == "prepared_flash"
    assert rec["detail"]["apply"].get("skipped") == "already_applied"


def test_recover_running_job_marks_interrupted():
    old = "2000-01-01 00:00:00"
    con = fp._db()
    try:
        fp._ensure_tables(con)
        con.execute(
            "INSERT INTO firmware_prepare_jobs(job_id,line,mode,target_json,"
            "policy_key,stage,status,percent,bytes_done,bytes_total,error_code,"
            "error_message,test_code,wo_no,prepare_id,created_at,updated_at,"
            "heartbeat_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("stale-job", "SE13", "no_flash", "{}", "pk", "checking", "running",
             0, 0, 0, "", "", "A", "", "", old, old, old))
        con.commit()
    finally:
        con.close()
    fp._JOB_RECOVERED = False
    job = fp.get_job("stale-job")
    assert job["status"] == "interrupted"
    assert job["error_code"] == "interrupted"


def test_cancel_job_before_extract():
    now = fp._now()
    con = fp._db()
    try:
        fp._ensure_tables(con)
        con.execute(
            "INSERT INTO firmware_prepare_jobs(job_id,line,mode,target_json,"
            "policy_key,stage,status,percent,bytes_done,bytes_total,error_code,"
            "error_message,test_code,wo_no,prepare_id,created_at,updated_at,"
            "heartbeat_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("cancel-job", "SE13", "flash", "{}", "pk", "checking", "running",
             0, 0, 0, "", "", "A", "", "", now, now, now))
        con.commit()
    finally:
        con.close()
    job = fp.cancel_job("cancel-job")
    assert job["status"] == "cancelled"
    assert job["error_code"] == "cancelled"
    # 已取消的 job 再取消是幂等的
    assert fp.cancel_job("cancel-job")["status"] == "cancelled"


def test_cancel_rejected_after_extracting():
    now = fp._now()
    con = fp._db()
    try:
        fp._ensure_tables(con)
        con.execute(
            "INSERT INTO firmware_prepare_jobs(job_id,line,mode,target_json,"
            "policy_key,stage,status,percent,bytes_done,bytes_total,error_code,"
            "error_message,test_code,wo_no,prepare_id,created_at,updated_at,"
            "heartbeat_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("extract-job", "SE13", "flash", "{}", "pk", "extracting", "running",
             10, 1, 10, "", "", "A", "", "", now, now, now))
        con.commit()
    finally:
        con.close()
    with pytest.raises(fp.PrepareError) as e:
        fp.cancel_job("extract-job")
    assert e.value.code == "fw_job_not_cancellable"
    con = fp._db()
    try:
        con.execute("UPDATE firmware_prepare_jobs SET stage='cleaning' "
                    "WHERE job_id='extract-job'")
        con.commit()
    finally:
        con.close()
    with pytest.raises(fp.PrepareError):
        fp.cancel_job("extract-job")


def test_api_jobs_ready_create_poll_and_cancel(client, monkeypatch):
    _write_cfg(auto=True)
    order = _order(mode="no_flash")
    import backend.services.firmware_prepare as fpm
    orig = fpm.idh_service.fetch_work_order
    fpm.idh_service.fetch_work_order = lambda *a, **k: order
    try:
        r = client.post("/api/v1/firmware/jobs",
                        json={"test_code": "AATEKHP8", "operator": "tester"})
        assert r.status_code == 200, r.text
        assert r.json()["ready"] is True
        assert r.json()["job_id"] == ""
        _set_applied_root()
        r = client.post("/api/v1/firmware/jobs",
                        json={"test_code": "AATEKHP8", "operator": "tester"})
        assert r.status_code == 200, r.text
        job_id = r.json()["job_id"]
        assert job_id and r.json()["ready"] is False
        job = {}
        for _ in range(50):
            j = client.get(f"/api/v1/firmware/jobs/{job_id}")
            assert j.status_code == 200, j.text
            job = j.json()["data"]
            if job.get("status") in ("done", "failed", "interrupted"):
                break
            time.sleep(0.02)
        assert job["status"] == "done", job
        c = client.post(f"/api/v1/firmware/jobs/{job_id}/cancel")
        assert c.status_code == 200
        assert c.json()["data"]["status"] == "done"
    finally:
        fpm.idh_service.fetch_work_order = orig


def _make_attested_archive():
    import hashlib
    import io
    import tarfile
    pool = fm.pool_root() / "SE13"
    pool.mkdir(parents=True, exist_ok=True)
    archive = pool / "attested.tgz"
    body = {"boot_fip.scr": b"fip", "boot_emmc.scr": b"emmc",
            "kernel.bin": b"k"}
    with tarfile.open(archive, "w:gz") as tf:
        for rel, data in body.items():
            ti = tarfile.TarInfo(f"tftp/{rel}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        blob = ("\n".join(f"{hashlib.md5(v).hexdigest()}  {k}"
                          for k, v in body.items()) + "\n").encode()
        ti = tarfile.TarInfo("tftp/md5.txt")
        ti.size = len(blob)
        tf.addfile(ti, io.BytesIO(blob))
    ident = fm.measure_identity("SE13", archive.name, attested=True,
                                attested_by="pm", reason="共享包")
    assert ident["level"] == "attested"
    fm.index_package("SE13", archive)
    return archive


def test_job_attested_with_backing_allows_without_reason():
    archive = _make_attested_archive()
    sha = fm._file_sha256(archive)
    job = fp.start_job(order=_order(mode="flash", target={
        "package_sha256": sha}), operator="tester")
    assert _wait_job(job["job_id"])["status"] == "done"


def test_job_attested_without_backing_rejected():
    archive = _make_attested_archive()
    meta = fm.read_meta(archive)
    ident = meta.get("identity") or {}
    ident["attested"] = {}
    ident["attested_by"] = ""
    ident["reason"] = ""
    meta["identity"] = ident
    meta["attested"] = {}
    fm.write_meta(archive, meta)
    fm.index_package("SE13", archive, meta=meta)
    sha = fm._file_sha256(archive)
    with pytest.raises(fp.PrepareError) as e:
        fp.start_job(order=_order(mode="flash", target={
            "package_sha256": sha}), operator="tester")
    assert e.value.code == "package_not_attested"


def test_auto_provision_line_allowlist():
    _write_cfg(auto=True)
    raw = json.loads(fm.config_path().read_text(encoding="utf-8"))
    raw["auto_provision"] = {"enabled": True, "lines": ["SE13"]}
    fm.config_path().write_text(json.dumps(raw), encoding="utf-8")
    assert fm.auto_provision_enabled("SE13") is True
    assert fm.auto_provision_enabled("SM13") is False
    order = {"test_code": "A", "product_model": "SM13",
             "firmware": {"mode": "no_flash"}}
    with pytest.raises(fp.PrepareError) as e:
        fp.start_job(order=order, operator="tester")
    assert e.value.code == "fw_auto_provision_disabled"


def test_api_jobs_line_allowlist_blocks_sm13(client, monkeypatch):
    _write_cfg(auto=True)
    raw = json.loads(fm.config_path().read_text(encoding="utf-8"))
    raw["auto_provision"] = {"enabled": True, "lines": ["SE13"]}
    fm.config_path().write_text(json.dumps(raw), encoding="utf-8")
    order = {"test_code": "A", "product_model": "SM13",
             "firmware": {"mode": "no_flash"}}
    import backend.services.firmware_prepare as fpm
    orig = fpm.idh_service.fetch_work_order
    fpm.idh_service.fetch_work_order = lambda *a, **k: order
    try:
        r = client.post("/api/v1/firmware/jobs",
                        json={"test_code": "A", "operator": "tester"})
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "fw_auto_provision_disabled"
        r = client.post("/api/v1/firmware/prepare",
                        json={"test_code": "A", "operator": "tester"})
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "fw_auto_provision_disabled"
    finally:
        fpm.idh_service.fetch_work_order = orig


def test_api_per_line_gate_blocks_sm13(client, monkeypatch):
    _write_cfg(auto=True)
    raw = json.loads(fm.config_path().read_text(encoding="utf-8"))
    raw["auto_provision"] = {"enabled": True, "lines": ["SE13"]}
    fm.config_path().write_text(json.dumps(raw), encoding="utf-8")
    order = {"test_code": "SMOKE", "wo_no": "WO1", "product_model": "SM13",
             "firmware": {"mode": "no_flash"}}
    import backend.services.firmware_prepare as fpm
    orig = fpm.idh_service.fetch_work_order
    fpm.idh_service.fetch_work_order = lambda *a, **k: order
    try:
        for path in ("/api/v1/firmware/prepare", "/api/v1/firmware/jobs"):
            r = client.post(path, json={"test_code": "SMOKE", "operator": "t"})
            assert r.status_code == 409, (path, r.text)
            assert r.json()["detail"]["code"] == "fw_auto_provision_disabled"
    finally:
        fpm.idh_service.fetch_work_order = orig


def test_no_flash_refuses_independent_tgz():
    root = _set_applied_root()
    (root / "manual_unknown.tgz").write_bytes(b"not a pool link")
    res = fm.clean_applied_files("SE13", operator="tester")
    assert res["ok"] is False
    assert res["code"] == "extra_files"
    assert "manual_unknown.tgz" in res["extras"]
    assert (root / "manual_unknown.tgz").exists()
    assert (root / "boot_fip.scr").exists()


def test_job_requires_firmware_policy():
    order = {"test_code": "A", "product_model": "SE13",
             "firmware": {}}
    with pytest.raises(fp.PrepareError) as e:
        fp.start_job(order=order, operator="tester")
    assert e.value.code == "firmware_policy_missing"


def test_get_job_marks_stale_heartbeat_interrupted_and_releases_lease():
    old = "2000-01-01 00:00:00"
    con = fp._db()
    try:
        fp._ensure_tables(con)
        con.execute(
            "INSERT INTO firmware_policy_leases(line,owner_id,policy_key,mode,"
            "test_code,wo_no,prepare_id,target_json,acquired_at,heartbeat_at,"
            "expires_at,ttl_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            ("SE13", "job:stale", "pk", "no_flash", "A", "", "", "{}",
             old, old, "2099-01-01 00:00:00", 600))
        con.execute(
            "INSERT INTO firmware_prepare_jobs(job_id,line,mode,target_json,"
            "policy_key,stage,status,percent,bytes_done,bytes_total,error_code,"
            "error_message,test_code,wo_no,prepare_id,files,lease_owner,"
            "created_at,updated_at,heartbeat_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("stale-hb", "SE13", "no_flash", "{}", "pk", "cleaning",
             "running", 0, 0, 0, "", "", "A", "", "", 0, "job:stale",
             old, old, old))
        con.commit()
    finally:
        con.close()
    job = fp.get_job("stale-hb")
    assert job["status"] == "interrupted"
    assert job["error_code"] == "interrupted"
    assert _lease_rows() == []


def test_recover_releases_job_lease():
    old = "2000-01-01 00:00:00"
    con = fp._db()
    try:
        fp._ensure_tables(con)
        con.execute(
            "INSERT INTO firmware_policy_leases(line,owner_id,policy_key,mode,"
            "test_code,wo_no,prepare_id,target_json,acquired_at,heartbeat_at,"
            "expires_at,ttl_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            ("SE13", "job:recover", "pk", "no_flash", "A", "", "", "{}",
             old, old, "2099-01-01 00:00:00", 600))
        con.execute(
            "INSERT INTO firmware_prepare_jobs(job_id,line,mode,target_json,"
            "policy_key,stage,status,percent,bytes_done,bytes_total,error_code,"
            "error_message,test_code,wo_no,prepare_id,files,lease_owner,"
            "created_at,updated_at,heartbeat_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("recover-job", "SE13", "no_flash", "{}", "pk", "checking",
             "running", 0, 0, 0, "", "", "A", "", "", 0, "job:recover",
             old, old, old))
        con.commit()
    finally:
        con.close()
    fp._JOB_RECOVERED = False
    fp._recover_interrupted_jobs()
    assert _lease_rows() == []
