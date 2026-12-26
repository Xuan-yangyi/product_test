"""固件版本管理 M1：配置 / 池扫描 / 状态 / 审计日志。

设计 v0.4：`docs/firmware-version-management-design.md`。
"""
import hashlib
import io
import json
import tarfile

import pytest

from backend.config import Config
from backend.services import firmware_manager as fm


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    yield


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
