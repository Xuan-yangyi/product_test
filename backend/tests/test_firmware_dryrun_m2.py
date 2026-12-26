"""固件版本管理 M2 第一步：dry-run 解压 + 包内 md5.txt 全量校验。

铁律：dry-run 只写 /tmp，绝不动 `Firmware/<line>/`。
"""
import hashlib
import io
import json
import shutil
import tarfile

import pytest

from backend.config import Config
from backend.services import firmware_manager as fm


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(fm, "_ALERT_STATE", {})
    yield


def _make_tgz(line: str, name: str, files: dict, *, top="tftp",
              md5_txt=True, bad_md5=False):
    """造一个固件包（可带顶层目录 tftp/ 与 md5.txt）。"""
    pool = fm.pool_root() / line
    pool.mkdir(parents=True, exist_ok=True)
    archive = pool / name
    with tarfile.open(archive, "w:gz") as tf:
        entries = {}
        for rel, data in files.items():
            arc = f"{top}/{rel}" if top else rel
            ti = tarfile.TarInfo(arc)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
            entries[rel] = hashlib.md5(data).hexdigest()
        if md5_txt:
            lines = []
            for rel, digest in entries.items():
                if bad_md5:
                    digest = "0" * 32
                lines.append(f"{digest}  {rel}")
            blob = ("\n".join(lines) + "\n").encode()
            arc = f"{top}/md5.txt" if top else "md5.txt"
            ti = tarfile.TarInfo(arc)
            ti.size = len(blob)
            tf.addfile(ti, io.BytesIO(blob))
    return archive


def test_pool_items_excludes_upload_chunks_and_partials():
    pool = fm.pool_root() / "SE13"
    (pool / ".chunks").mkdir(parents=True)
    (pool / ".chunks" / "part_01.tgz").write_bytes(b"x")
    (pool / ".parts").mkdir(parents=True)
    (pool / ".parts" / "part_02.tgz").write_bytes(b"x")
    (pool / ".incoming-se13").mkdir(parents=True)
    (pool / ".incoming-se13" / "x.tgz").write_bytes(b"x")
    (pool / "half.tgz.part").write_bytes(b"x")
    (pool / "half.tmp").write_bytes(b"x")
    (pool / "real.tgz").write_bytes(b"x")
    assert [i["version"] for i in fm.pool_items("SE13")] == ["real.tgz"]


def _root_snapshot(line: str):
    root = fm.firmware_root(line)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir())


def test_dry_run_ok_verifies_md5_and_leaves_root_untouched():
    _make_tgz("SE13", "se13_t.tgz", {"boot.scr": b"abc", "fip.bin": b"def"})
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "oem_1.2.3.4.bin").write_bytes(b"keep")
    before = _root_snapshot("SE13")

    r = fm.dry_run_apply("SE13", "se13_t.tgz")

    assert r["dry_run"] is True
    assert r["top_dir"] == "tftp" and r["stripped"] is True
    assert r["files"] == 3          # 2 个包文件 + md5.txt
    assert r["has_md5_txt"] is True
    assert r["md5_checked"] == 2
    assert r["md5_ok"] is True
    assert r["error"] == ""
    assert not fm.Path(r["staging"]).exists(), "dry-run 临时目录必须删除"
    assert _root_snapshot("SE13") == before, "dry-run 不能碰 TFTP 根"


def test_dry_run_without_md5_txt_reports_warning_state():
    _make_tgz("SE13", "se13_nomd5.tgz", {"boot.scr": b"x"}, md5_txt=False)
    r = fm.dry_run_apply("SE13", "se13_nomd5.tgz")
    assert r["has_md5_txt"] is False
    assert r["md5_ok"] is False
    assert r["error"] == ""


def test_dry_run_md5_mismatch_reported():
    _make_tgz("SE13", "se13_bad.tgz", {"boot.scr": b"x"}, bad_md5=True)
    r = fm.dry_run_apply("SE13", "se13_bad.tgz")
    assert r["md5_ok"] is False
    assert r["md5_failed"]
    assert "boot.scr" in r["md5_failed"][0]


def test_dry_run_flat_package_no_strip():
    _make_tgz("SE13", "se13_flat.tgz", {"boot.scr": b"y"}, top="")
    r = fm.dry_run_apply("SE13", "se13_flat.tgz")
    assert r["stripped"] is False
    assert r["md5_ok"] is True


def test_dry_run_rejects_unknown_or_bad_version():
    _make_tgz("SE13", "se13_t.tgz", {"a": b"1"})
    with pytest.raises(ValueError, match="没有该版本"):
        fm.dry_run_apply("SE13", "nope.tgz")
    with pytest.raises(ValueError, match="版本名非法"):
        fm.dry_run_apply("SE13", "../x.tgz")


def test_dry_run_disk_insufficient(monkeypatch):
    _make_tgz("SE13", "se13_big.tgz", {"a": b"1" * 1000})
    monkeypatch.setattr(fm.shutil, "disk_usage",
                        lambda _p: type("D", (), {"free": 10})())
    with pytest.raises(ValueError, match="磁盘余量不足"):
        fm.dry_run_apply("SE13", "se13_big.tgz")


def test_state_warns_when_package_but_disabled():
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "boot.scr").write_bytes(b"x")      # package 文件
    st = fm.state("SE13")
    assert st["config"]["flash_enabled"] is False
    assert "未开启烧录" in st["warning"]
    # 开启烧录后不再告警
    _make_tgz("SE13", "se13_t.tgz", {"a": b"1"})
    # 直接写配置（本用例只测 state 告警，不测绑定闸门）
    raw = json.loads(fm.config_path().read_text())
    raw.setdefault("lines", {}).setdefault("SE13", {}).update(
        {"flash_enabled": True, "version": "se13_t.tgz"})
    fm.config_path().write_text(json.dumps(raw))
    # 可能仍有 identity!=ok 的告警，但不应再有「未开启烧录」
    assert "未开启烧录" not in fm.state("SE13")["warning"]


# ------------------------------------------------------------------ API
def test_api_apply_requires_feature_and_dry_run(client):
    _make_tgz("SE13", "se13_t.tgz", {"boot.scr": b"x"})
    r = client.post("/api/v1/firmware/apply",
                    json={"line": "SE13", "version": "se13_t.tgz", "dry_run": True})
    assert r.status_code == 409, r.text

    fm.set_enabled(True)
    r = client.post("/api/v1/firmware/apply",
                    json={"line": "SE13", "version": "se13_t.tgz", "dry_run": True})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["md5_ok"] is True

    r = client.post("/api/v1/firmware/apply",
                    json={"line": "SE13", "version": "se13_t.tgz", "dry_run": False})
    assert r.status_code == 400
    assert "未开启烧录" in r.json()["detail"]


def test_dry_run_missing_archive_is_400_not_500(monkeypatch):
    """扫描后被 mv 走（现场 20:15 就是这样）：必须 ValueError（API 400），不能 500。"""
    fake = {"version": "se13_gone.tgz", "path": "/tmp/does-not-exist-se13.tgz"}
    monkeypatch.setattr(fm, "pool_items", lambda line, with_identity=True: [fake])
    with pytest.raises(ValueError, match="池内压缩包不存在"):
        fm.dry_run_apply("SE13", "se13_gone.tgz")
