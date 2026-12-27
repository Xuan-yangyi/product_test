"""固件产物身份闸门（M2，四态）：ok / attested / suspect / unknown。

PM 2026-12-26 20:45 口径：
- ok：fw_version.json 的 line 匹配 + md5 全量通过 + 含 boot_fip.scr/boot_emmc.scr
  + 未与其它产线共享 inode；
- attested：无 manifest（或无线份字段）但管理员显式 attest（reason+operator），
  且已有实测 entries/files/bytes/md5_ok；
- suspect：manifest line 不匹配 / 跨线共享 inode / md5 失败 / 缺 boot 脚本 /
  缺 md5.txt；
- unknown：读不出/解压失败/无实测。
强制点：绑版本 / 真实 apply / 接口循环同步 / state warning。
"""
import hashlib
import io
import json
import os
import tarfile

import pytest

from backend.config import Config
from backend.services import firmware_manager as fm


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    fm._ALERT_STATE.clear()
    _prepare_sm13()
    yield


def _prepare_sm13():
    """SM13 默认配置是 flash_enabled=true；测试里显式写入独立配置。"""
    cfg = {
        "version_management": {"enabled": True},
        "lines": {
            "SE13": {"flash_enabled": False, "version": "",
                     "verify_work_order_fw": True},
            "SM13": {"flash_enabled": False, "version": "",
                     "verify_work_order_fw": True},
        },
    }
    fm.config_path().write_text(json.dumps(cfg), encoding="utf-8")


def _set_flash(line: str, enabled: bool, version: str = ""):
    raw = json.loads(fm.config_path().read_text(encoding="utf-8"))
    raw.setdefault("lines", {}).setdefault(line, {}).update(
        {"flash_enabled": enabled, "version": version,
         "verify_work_order_fw": True})
    fm.config_path().write_text(json.dumps(raw), encoding="utf-8")


def _make_pkg(line: str, name: str, *, manifest_line=None, boot=True,
              md5=True, bad_md5=False, files=None, top="tftp"):
    """造包：默认带 fw_version.json + 两个 boot 脚本 + md5.txt。"""
    pool = fm.pool_root() / line
    pool.mkdir(parents=True, exist_ok=True)
    archive = pool / name
    body = dict(files or {})
    body.setdefault("kernel.bin", b"kernel")
    if boot:
        body.setdefault("boot_fip.scr", b"boot-fip")
        body.setdefault("boot_emmc.scr", b"boot-emmc")
    if manifest_line is not None:
        body["fw_version.json"] = json.dumps(
            {"line": manifest_line, "sdk": "2.4"}).encode()
    entries = {}
    with tarfile.open(archive, "w:gz") as tf:
        for rel, data in body.items():
            arc = f"{top}/{rel}" if top else rel
            ti = tarfile.TarInfo(arc)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
            entries[rel] = hashlib.md5(data).hexdigest()
        if md5:
            digest = {k: ("0" * 32 if bad_md5 else v)
                      for k, v in entries.items()}
            blob = ("\n".join(f"{d}  {k}" for k, d in digest.items()) + "\n").encode()
            arc = f"{top}/md5.txt" if top else "md5.txt"
            ti = tarfile.TarInfo(arc)
            ti.size = len(blob)
            tf.addfile(ti, io.BytesIO(blob))
    return archive


def _hardlink_to_sm13(archive):
    fw = Config.DATA_DIR / "Firmware" / "SM13"
    fw.mkdir(parents=True, exist_ok=True)
    target = fw / "tftp.tgz"
    os.link(archive, target)
    return target


# ------------------------------------------------------------------ 四态判定
def test_ok_package_after_measure():
    _make_pkg("SE13", "se13_ok.tgz", manifest_line="SE13")
    ident = fm.measure_identity("SE13", "se13_ok.tgz")
    assert ident["level"] == "ok"
    assert ident["manifest"]["line"] == "SE13"
    assert ident["measured"]["md5_ok"] is True
    assert ident["measured"]["files"] == 5       # kernel + 2 boot + fw_version + md5.txt
    assert fm.pool_items("SE13")[0]["identity"] == "ok"


def test_missing_manifest_is_unknown_until_attested():
    _make_pkg("SE13", "no_manifest.tgz", manifest_line=None)
    ident = fm.measure_identity("SE13", "no_manifest.tgz")
    assert ident["level"] == "unknown"
    assert "no_fw_version_json" in ident["reasons"]
    attested = fm.measure_identity("SE13", "no_manifest.tgz", attested=True,
                                   attested_by="pm", reason="现场确认")
    assert attested["level"] == "attested"
    assert attested["attested_by"] == "pm"


def test_manifest_line_mismatch_is_suspect():
    _make_pkg("SE13", "wrong.tgz", manifest_line="SM13")
    ident = fm.measure_identity("SE13", "wrong.tgz")
    assert ident["level"] == "suspect"
    assert any("manifest_line_mismatch" in r for r in ident["reasons"])


def test_md5_failure_and_missing_boot_are_suspect():
    _make_pkg("SE13", "badmd5.tgz", manifest_line="SE13", bad_md5=True)
    ident = fm.measure_identity("SE13", "badmd5.tgz")
    assert ident["level"] == "suspect"
    assert any("md5_failed" in r for r in ident["reasons"])
    _make_pkg("SE13", "noboot.tgz", manifest_line="SE13", boot=False)
    ident = fm.measure_identity("SE13", "noboot.tgz")
    assert ident["level"] == "suspect"
    assert any("missing_boot_scripts" in r for r in ident["reasons"])


def test_missing_md5_txt_is_suspect():
    _make_pkg("SE13", "nomd5.tgz", manifest_line="SE13", md5=False)
    ident = fm.measure_identity("SE13", "nomd5.tgz")
    assert ident["level"] == "suspect"
    assert any("no_md5_txt" in r for r in ident["reasons"])


def test_cross_line_shared_inode_is_suspect():
    archive = _make_pkg("SE13", "shared.tgz", manifest_line="SE13")
    target = _hardlink_to_sm13(archive)
    ident = fm.measure_identity("SE13", "shared.tgz")
    assert ident["level"] == "suspect"
    assert any(str(target) in r for r in ident["reasons"])
    item = fm.pool_items("SE13")[0]
    assert item["identity"] == "suspect"
    assert str(target) in item["shared_with"]


def test_same_line_root_copy_is_not_suspect():
    archive = _make_pkg("SM13", "sm13_ok.tgz", manifest_line="SM13")
    fw = Config.DATA_DIR / "Firmware" / "SM13"
    fw.mkdir(parents=True, exist_ok=True)
    os.link(archive, fw / "tftp.tgz")     # 本线根目录副本（正常）
    ident = fm.measure_identity("SM13", "sm13_ok.tgz")
    assert ident["level"] == "ok"
    assert fm.pool_items("SM13")[0]["shared_with"] == []


def test_corrupt_archive_is_unknown():
    pool = fm.pool_root() / "SE13"
    pool.mkdir(parents=True, exist_ok=True)
    (pool / "broken.tgz").write_bytes(b"not a tar.gz")
    with pytest.raises(ValueError, match="无法读取"):
        fm.dry_run_apply("SE13", "broken.tgz")


# ------------------------------------------------------------------ 绑定闸门
def test_binding_ok_version_allowed():
    _make_pkg("SE13", "se13_ok.tgz", manifest_line="SE13")
    cfg = fm.save_line_config("SE13", True, "se13_ok.tgz", True)
    assert cfg["flash_enabled"] is True


def test_binding_suspect_rejected():
    _make_pkg("SE13", "wrong.tgz", manifest_line="SM13")
    with pytest.raises(ValueError, match="身份不可用"):
        fm.save_line_config("SE13", True, "wrong.tgz", True)


def test_binding_unknown_requires_override_and_audits():
    _make_pkg("SE13", "no_manifest.tgz")
    with pytest.raises(ValueError, match="未验证|allow_unverified"):
        fm.save_line_config("SE13", True, "no_manifest.tgz", True)
    cfg = fm.save_line_config("SE13", True, "no_manifest.tgz", True,
                              allow_unverified=True, reason="现场确认",
                              operator="pm")
    assert cfg["flash_enabled"] is True
    logs = fm.logs(20)
    assert any(l["action"] == "attest_override" and l["source"] == "config"
               for l in logs)


# ------------------------------------------------------------------ 真实 apply
def _root_with_pkg(line="SM13"):
    root = fm.firmware_root(line)
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.txt").write_text("cfg", encoding="utf-8")
    (root / "oem_192_168_1_10.bin").write_bytes(b"oem")
    (root / "old.bin").write_bytes(b"old")
    archive = _make_pkg(line, f"{line.lower()}_pkg.tgz",
                        manifest_line=(line if line == "SM13" else "SE13"))
    # 根目录里的压缩包（apply 必须保留）
    (root / "tftp.tgz").write_bytes(archive.read_bytes())
    return root, archive


def test_manual_apply_requires_bound_version():
    _prepare_sm13()
    _make_pkg("SM13", "ok.tgz", manifest_line="SM13")
    _set_flash("SM13", True)
    with pytest.raises(ValueError, match="尚未绑定使用版本"):
        fm.apply_version("SM13", "ok.tgz")
    _set_flash("SM13", True, "other.tgz")
    with pytest.raises(ValueError, match="配置绑定的版本"):
        fm.apply_version("SM13", "ok.tgz")


def test_real_apply_ok_swaps_files_and_writes_applied_version():
    _prepare_sm13()
    root, archive = _root_with_pkg("SM13")
    _set_flash("SM13", True, archive.name)
    before = fm.root_state("SM13")
    res = fm.apply_version("SM13", archive.name)
    assert res["identity"]["level"] == "ok"
    after = fm.root_state("SM13")
    assert (root / "kernel.bin").is_file()
    assert (root / "boot_fip.scr").is_file()
    assert (root / "tftp.tgz").is_file()          # 根目录压缩包保留
    assert not (root / "old.bin").exists()
    assert (root / ".applied_version").is_file()
    applied = fm.read_applied("SM13")
    assert applied["version"] == archive.name
    assert applied["identity"]["level"] == "ok"
    # .applied_version 不计入文件数/package 文件数
    assert after["keep_files"] == before["keep_files"] + 1  # fw_version.json
    assert after["package_files"] == before["package_files"] + 3
    assert after["files"] == after["keep_files"] + after["package_files"]


def test_real_apply_attested_requires_override():
    _prepare_sm13()
    root, archive = _root_with_pkg("SM13")
    _make_pkg("SM13", "no_manifest.tgz", boot=True, md5=True)
    _set_flash("SM13", True, "no_manifest.tgz")
    with pytest.raises(ValueError, match="unverified_package"):
        fm.apply_version("SM13", "no_manifest.tgz")
    res = fm.apply_version("SM13", "no_manifest.tgz",
                           allow_unverified=True,
                           reason="SM13 现网包由现场人工确认，无 manifest",
                           operator="pm")
    assert res["identity"]["level"] == "attested"
    applied = fm.read_applied("SM13")
    assert applied["identity"]["level"] == "attested"
    assert applied["identity"]["attested_by"] == "pm"
    actions = [l["action"] for l in fm.logs(20)]
    assert "attest_override" in actions and "apply" in actions


def test_attested_meta_allows_apply_without_flag_and_audits():
    _prepare_sm13()
    root, archive = _root_with_pkg("SM13")
    _make_pkg("SM13", "no_manifest.tgz", boot=True, md5=True)
    _set_flash("SM13", True, "no_manifest.tgz")
    ident = fm.measure_identity("SM13", "no_manifest.tgz", attested=True,
                                attested_by="pm", reason="官方包无 manifest")
    assert ident["level"] == "attested"
    assert ident["attested"]["line"] == "SM13"
    assert ident["attested"]["by"] == "pm"
    # 已背书过：apply 不再要求请求级 allow_unverified
    res = fm.apply_version("SM13", "no_manifest.tgz")
    assert res["identity"]["level"] == "attested"
    applied = fm.read_applied("SM13")
    assert applied["identity"]["attested_by"] == "pm"
    logs = fm.logs(20)
    assert any(l["action"] == "apply_attested" and l["operator"] == "pm"
               for l in logs)


def test_attested_cannot_bypass_suspect_or_mismatch():
    _prepare_sm13()
    _make_pkg("SM13", "bad.tgz", manifest_line="SE13")
    _set_flash("SM13", True, "bad.tgz")
    for kwargs in ({"allow_unverified": True},
                   {"allow_unverified": True, "reason": "x"}):
        with pytest.raises(ValueError, match="不可用"):
            fm.apply_version("SM13", "bad.tgz", **kwargs)


def test_real_apply_rejects_suspect_and_flash_disabled():
    _prepare_sm13()
    _make_pkg("SM13", "wrong.tgz", manifest_line="SE13")
    _set_flash("SM13", True, "wrong.tgz")
    with pytest.raises(ValueError, match="不可用"):
        fm.apply_version("SM13", "wrong.tgz", allow_unverified=True)
    # SE13 关烧录：即使包 ok 也拒绝
    _make_pkg("SE13", "se13_ok.tgz", manifest_line="SE13")
    with pytest.raises(ValueError, match="未开启烧录"):
        fm.apply_version("SE13", "se13_ok.tgz")


def test_clean_keeps_package_for_flashing_line():
    _prepare_sm13()
    root, archive = _root_with_pkg("SM13")
    _set_flash("SM13", True, archive.name)
    fm.apply_version("SM13", archive.name)
    before = fm.root_state("SM13")
    res = fm.clean_version("SM13")
    after = fm.root_state("SM13")
    assert res["removed_package"] is False
    assert after["package_files"] == before["package_files"]
    assert not (root / ".applied_version").exists()


def test_clean_removes_package_for_non_flashing_line():
    root = fm.firmware_root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "oem_1.bin").write_bytes(b"oem")
    (root / "config.txt").write_text("cfg", encoding="utf-8")
    (root / "boot.scr").write_bytes(b"pkg")
    res = fm.clean_version("SE13")
    after = fm.root_state("SE13")
    assert res["removed_package"] is True
    assert after["package_files"] == 0
    assert (root / "oem_1.bin").is_file()
    assert (root / "config.txt").is_file()


def test_state_warns_when_bound_identity_not_ok():
    _make_pkg("SE13", "shared.tgz", manifest_line="SE13")
    _hardlink_to_sm13(fm.pool_root() / "SE13" / "shared.tgz")
    raw = json.loads(fm.config_path().read_text())
    raw["lines"]["SE13"].update({"flash_enabled": True, "version": "shared.tgz"})
    fm.config_path().write_text(json.dumps(raw), encoding="utf-8")
    st = fm.state("SE13")
    assert "身份异常" in st["warning"]


def test_tftp_sync_source_rejects_suspect_and_unverified_attested():
    _prepare_sm13()
    root, archive = _root_with_pkg("SM13")
    _set_flash("SM13", True, archive.name)
    # 先正常 apply 成 ok
    fm.apply_version("SM13", archive.name)
    assert fm.tftp_sync_source("SM13")[1] == "applied"
    # 手工把 applied identity 改 suspect
    applied = fm.read_applied("SM13")
    applied["identity"]["level"] = "suspect"
    (root / ".applied_version").write_text(json.dumps(applied), encoding="utf-8")
    assert fm.tftp_sync_source("SM13") == (None, "suspect")
    # attested 且未允许 → 拒绝；允许 → 通过
    applied["identity"]["level"] = "attested"
    applied["identity"]["attested_by"] = "pm"
    (root / ".applied_version").write_text(json.dumps(applied), encoding="utf-8")
    assert fm.tftp_sync_source("SM13") == (None, "attested_unverified")
    assert fm.tftp_sync_source("SM13", allow_unverified=True)[1] == "applied"


def test_official_package_without_manifest_attested_by_dry_run():
    """官方 open 仓包没有 fw_version.json：dry-run 带 allow_unverified + reason
    相当于导入动作背书，meta 必须留 declared_line/operator/chip_txt/dry_run 等事实。"""
    _make_pkg("SE13", "official.tgz", manifest_line=None,
              files={"chip.txt": b"cv84x6"})
    # 不带背书：unknown
    r = fm.dry_run_apply("SE13", "official.tgz")
    assert r["identity"] == "unknown"
    # 带背书：attested，并写 meta
    r = fm.dry_run_apply("SE13", "official.tgz", allow_unverified=True,
                         reason="官方 open 仓包，无 manifest", operator="pm")
    assert r["identity"] == "attested"
    meta = json.loads((fm.pool_root() / "SE13" / "official.tgz.meta.json").read_text())
    ind = meta["identity"]
    assert ind["level"] == "attested"
    assert ind["declared_line"] == "SE13"
    assert ind["operator"] == "pm"
    assert ind["chip_txt"] == "cv84x6"
    assert ind["reason"] == "官方 open 仓包，无 manifest"
    assert ind["dry_run"]["md5_ok"] is True
    assert meta["declared_line"] == "SE13"
    assert meta["chip_txt"] == "cv84x6"
    assert meta["dry_run"]["md5_ok"] is True
    assert meta["entries"] > 0 and meta["files"] > 0
    # pool 显示 attested
    assert fm.pool_items("SE13")[0]["identity"] == "attested"
    # 绑定需要 allow_unverified + reason
    with pytest.raises(ValueError, match="人工确认|未验证"):
        fm.save_line_config("SE13", True, "official.tgz", True)
    cfg = fm.save_line_config("SE13", True, "official.tgz", True,
                              allow_unverified=True,
                              reason="官方 open 仓包，无 manifest", operator="pm")
    assert cfg["flash_enabled"] is True


def test_global_template_is_warn_not_suspect_cross_line_is_suspect():
    """PM 21:11：cv84x6 模板共用只 warn；跨产品线池/根目录共用才 suspect。"""
    archive = _make_pkg("SM13", "tpl.tgz", manifest_line="SM13")
    nested = Config.DATA_DIR / "Firmware" / "cv84x6" / "tftp"
    nested.mkdir(parents=True, exist_ok=True)
    os.link(archive, nested / "tftp.tgz")
    ident = fm.measure_identity("SM13", "tpl.tgz")
    assert ident["level"] == "ok"
    assert ident["warnings"] and str(nested / "tftp.tgz") in ident["warnings"][0]
    # 跨线（另一产品线池条目）共享 → suspect 阻断
    other_dir = fm.pool_root() / "SE13"
    other_dir.mkdir(parents=True, exist_ok=True)
    os.link(archive, other_dir / "se13_shared.tgz")
    ident2 = fm.measure_identity("SM13", "tpl.tgz")
    assert ident2["level"] == "suspect"
    assert any("shared_inode_with" in r for r in ident2["reasons"])


# ------------------------------------------------------------------ 声明式共享
def test_declared_share_turns_attested_and_is_bindable():
    archive = _make_pkg("SM13", "shared_pkg.tgz", manifest_line=None)
    fm.measure_identity("SM13", "shared_pkg.tgz")          # 先有实测
    # 未声明时，SE13 池里同名硬链接 → suspect
    se13_dir = fm.pool_root() / "SE13"
    se13_dir.mkdir(parents=True, exist_ok=True)
    os.link(archive, se13_dir / "shared_pkg.tgz")
    assert fm.pool_items("SE13")[0]["identity"] == "suspect"

    res = fm.share_version("shared_pkg.tgz", ["SE13"], reason="与 SM13 公用固件",
                           operator="pm")
    assert set(res["shared_lines"]) == {"SE13", "SM13"}
    item = fm.pool_items("SE13")[0]
    assert item["identity"] == "attested"
    assert item["shared_lines"] == ["SE13", "SM13"]
    assert any("shared_firmware(declared)" in r for r in item["identity_detail"]["reasons"])
    # 绑定：attested 需要 allow_unverified + reason
    with pytest.raises(ValueError, match="人工确认|未验证"):
        fm.save_line_config("SE13", True, "shared_pkg.tgz", True)
    cfg = fm.save_line_config("SE13", True, "shared_pkg.tgz", True,
                              allow_unverified=True, reason="与 SM13 公用固件",
                              operator="pm")
    assert cfg["flash_enabled"] is True


def test_share_is_idempotent_and_keeps_same_inode():
    archive = _make_pkg("SM13", "shared_pkg.tgz", manifest_line=None)
    fm.measure_identity("SM13", "shared_pkg.tgz")
    fm.share_version("shared_pkg.tgz", ["SE13"], reason="r1", operator="pm")
    st1 = (fm.pool_root() / "SE13" / "shared_pkg.tgz").stat()
    r2 = fm.share_version("shared_pkg.tgz", ["SE13"], reason="r2", operator="pm2")
    st2 = (fm.pool_root() / "SE13" / "shared_pkg.tgz").stat()
    assert (st1.st_dev, st1.st_ino) == (st2.st_dev, st2.st_ino)
    assert st2.st_nlink == st1.st_nlink
    assert set(r2["shared_lines"]) == {"SE13", "SM13"}
    meta = json.loads((fm.pool_root() / "SE13" / "shared_pkg.tgz.meta.json")
                      .read_text(encoding="utf-8"))
    assert meta["shared_by"] == "pm2"
    assert meta["shared_reason"] == "r2"


def test_shared_attested_apply_still_requires_allow():
    archive = _make_pkg("SM13", "shared_pkg.tgz", manifest_line=None)
    _set_flash("SM13", True, archive.name)
    fm.measure_identity("SM13", "shared_pkg.tgz")
    fm.share_version("shared_pkg.tgz", ["SE13"], reason="与 SM13 公用固件",
                     operator="pm")
    with pytest.raises(ValueError, match="unverified_package|allow_unverified"):
        fm.apply_version("SM13", "shared_pkg.tgz")
    res = fm.apply_version("SM13", "shared_pkg.tgz", allow_unverified=True,
                           reason="与 SM13 公用固件", operator="pm")
    assert res["identity"]["level"] in ("attested", "ok")
