"""接口循环 TFTP 根固件同步：只允许同步本 line 已 apply 的版本包。

现场缺陷（2026-12-26）：`_ensure_tftp_locked()` 无条件用全局
`firmware_service.package_dir(cfg)`（cv84x6/SM13 包）同步进
`Firmware/<line>/`，导致 SE13 任务启动时把 SM13 固件硬链接进 SE13
TFTP 根；若此时 ATFT 被清 + SD 卡有 config.txt，会把 SM13 固件刷到 SE13。

口径（VO_product2）：
- `flash_enabled=false` → 完全跳过同步；
- `flash_enabled=true` → 只用本 line 的 `.applied_version` / `.staging-*`；
- 没有本 line 版本包 → 跳过 + 日志，绝不回退全局包；
- 同步后自检：关了烧录却有烧录包 → 立即 [ALERT] + state warning。
"""
import json
import threading
from pathlib import Path

import pytest

from backend.config import Config
from backend.services import firmware_manager as fm
from backend.services.interface_loop import InterfaceLoopTask
from backend.services.production import flow_manager
from backend.services.production import tftp_server


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(Config, "ATHENA2_ROOT", tmp_path)
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(flow_manager, "CONFIG_PATH",
                        tmp_path / "cfg" / "production_config.json")
    fm._ALERT_STATE.clear()
    yield


class FakeTFTP:
    def __init__(self):
        self.running = False
        self.root = None
        self.extra = []
        self.started = False

    def status(self):
        return {"root": str(self.root) if self.root else ""}

    def set_root(self, path):
        self.root = Path(path)

    def set_extra_root(self, path):
        self.extra = [Path(path)] if path else []

    def start(self):
        self.started = True
        self.running = True
        return True


def _task(line="SE13"):
    t = object.__new__(InterfaceLoopTask)
    t.task_id = "t1"
    t.cfg = {
        "station_ip": "192.168.1.9",
        "test_type": f"{line.lower()}_interface_test",
        "product_model": line,
    }
    t._tftp_op_lock = threading.RLock()
    t._stop = threading.Event()
    t._stop_requested = False
    t._tftp_allow_ident = None
    t._tftp_listener_added = True
    t._logs = []
    t._log = lambda msg: t._logs.append(str(msg))
    return t


def _setup_tftp(monkeypatch):
    srv = FakeTFTP()
    calls = []

    def _fake_sync(root, package, use_link=True):
        calls.append((Path(root).resolve(), Path(package).resolve(), use_link))
        return 0

    monkeypatch.setattr(tftp_server, "get_tftp_server", lambda: srv)
    monkeypatch.setattr(tftp_server, "sync_tftp_root", _fake_sync)
    return srv, calls


def _write_line_config(line, flash_enabled, version):
    cfg = {
        "version_management": {"enabled": False},
        "lines": {
            "SE13": {"flash_enabled": False, "version": "",
                     "verify_work_order_fw": True},
            "SM13": {"flash_enabled": False, "version": "",
                     "verify_work_order_fw": True},
        },
    }
    cfg["lines"][line] = {"flash_enabled": flash_enabled, "version": version,
                          "verify_work_order_fw": True}
    p = fm.config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg), encoding="utf-8")


def _root(line):
    return Config.DATA_DIR / "Firmware" / line


def _global_package():
    """模拟全局 cv84x6/SM13 包：任何 line 都绝不应该再读到它。"""
    pkg = Config.DATA_DIR / "Firmware" / "cv84x6" / "tftp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "global_only.bin").write_bytes(b"SM13-GLOBAL")
    return pkg


def test_tftp_sync_source_disabled_and_no_applied():
    assert fm.tftp_sync_source("SE13") == (None, "disabled")
    _write_line_config("SM13", True, "sm13_20261221.tgz")
    assert fm.tftp_sync_source("SM13") == (None, "no_applied")


def test_se13_flash_disabled_skips_sync_and_keeps_root_clean(monkeypatch):
    _global_package()
    root = _root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "oem_192_168_1_9.bin").write_bytes(b"oem")
    (root / "config.txt").write_text("cfg", encoding="utf-8")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SE13")
    t._ensure_tftp_locked()

    assert calls == []
    assert srv.extra == []
    st = fm.root_state("SE13")
    assert st["files"] == 2
    assert st["package_files"] == 0
    assert any("未开启烧录，跳过固件同步" in m for m in t._logs)


def test_sm13_enabled_uses_own_applied_staging_not_global(monkeypatch):
    global_pkg = _global_package()
    _write_line_config("SM13", True, "sm13_20261221.tgz")
    root = _root("SM13")
    root.mkdir(parents=True, exist_ok=True)
    (root / ".applied_version").write_text(
        json.dumps({"version": "sm13_20261221.tgz", "md5_ok": True,
                    "identity": {"level": "ok"}}),
        encoding="utf-8")
    staging = root / ".staging-abc"
    staging.mkdir()
    (staging / "boot.scr").write_bytes(b"SM13-OWN")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SM13")
    t._ensure_tftp_locked()

    assert len(calls) == 1
    used_root, used_src, use_link = calls[0]
    assert used_root == root.resolve()
    assert used_src == staging.resolve()
    assert used_src != global_pkg.resolve()
    assert use_link is False          # 按 line 同步必须是拷贝，不能硬链接
    assert srv.extra == [staging.resolve()]


def test_sm13_enabled_without_applied_skips_and_no_extra_root(monkeypatch):
    _global_package()
    _write_line_config("SM13", True, "sm13_20261221.tgz")
    root = _root("SM13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "boot.scr").write_bytes(b"preexisting")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SM13")
    t._ensure_tftp_locked()

    assert calls == []          # 绝不回退全局包
    assert srv.extra == []
    assert any("无已 apply 版本包" in m for m in t._logs)


def test_sm13_applied_root_is_self_contained_no_sync(monkeypatch):
    _write_line_config("SM13", True, "sm13_20261221.tgz")
    root = _root("SM13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "boot.scr").write_bytes(b"SM13-APPLIED")
    (root / ".applied_version").write_text(
        json.dumps({"version": "sm13_20261221.tgz", "md5_ok": True,
                    "identity": {"level": "ok"}}),
        encoding="utf-8")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SM13")
    t._ensure_tftp_locked()

    assert calls == []
    assert srv.extra == []
    assert any("无需同步" in m for m in t._logs)


def test_version_mismatch_skips_sync(monkeypatch):
    _write_line_config("SM13", True, "sm13_20261222.tgz")
    root = _root("SM13")
    root.mkdir(parents=True, exist_ok=True)
    (root / ".applied_version").write_text(
        json.dumps({"version": "sm13_20261221.tgz", "md5_ok": True,
                    "identity": {"level": "ok"}}),
        encoding="utf-8")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SM13")
    t._ensure_tftp_locked()

    assert calls == []
    assert srv.extra == []
    assert any("版本不一致" in m for m in t._logs)


def test_sync_tftp_root_copy_mode_uses_independent_inode(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    src = pkg / "boot.scr"
    src.write_bytes(b"SM13-OWN")
    root = tmp_path / "root"
    root.mkdir()
    n = tftp_server.sync_tftp_root(root, pkg, use_link=False)
    assert n == 1
    dst = root / "boot.scr"
    assert dst.read_bytes() == b"SM13-OWN"
    assert dst.stat().st_ino != src.stat().st_ino


def test_attested_applied_requires_task_flag_and_warns(monkeypatch):
    _write_line_config("SM13", True, "")
    root = _root("SM13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "boot.scr").write_bytes(b"x")
    (root / ".applied_version").write_text(json.dumps({
        "version": "sm13_20261221.tgz", "md5_ok": True,
        "identity": {"level": "attested", "attested_by": "pm"}}),
        encoding="utf-8")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SM13")
    t._ensure_tftp_locked()          # 任务级未允许 → 跳过
    assert calls == []
    assert any("attested" in m and "未允许" in m for m in t._logs)

    t2 = _task("SM13")
    t2.cfg["fw_allow_unverified"] = 1
    t2._ensure_tftp_locked()
    assert any("[WARN]" in m and "attested" in m for m in t2._logs)


def test_applied_global_template_shared_logs_warn(monkeypatch):
    _write_line_config("SM13", True, "")
    root = _root("SM13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "boot.scr").write_bytes(b"x")
    (root / ".applied_version").write_text(json.dumps({
        "version": "sm13_20261221.tgz", "md5_ok": True,
        "identity": {"level": "ok",
                     "warnings": ["shared_with_global_template=/data/cv84x6/tftp/tgz"],
                     "reasons": []}}), encoding="utf-8")
    srv, calls = _setup_tftp(monkeypatch)
    t = _task("SM13")
    t._ensure_tftp_locked()
    assert any("[WARN]" in m and "全局模板" in m for m in t._logs)


def test_disabled_but_package_present_alerts_immediately(monkeypatch):
    _write_line_config("SE13", False, "")
    root = _root("SE13")
    root.mkdir(parents=True, exist_ok=True)
    (root / "boot.scr").write_bytes(b"leftover")
    srv, calls = _setup_tftp(monkeypatch)

    t = _task("SE13")
    t._ensure_tftp_locked()

    assert calls == []
    assert any("[ALERT]" in m and "未开启烧录" in m for m in t._logs)
    # state 也要把同一个问题暴露给前端
    assert fm.state("SE13")["warning"]
    assert fm.state("SE13")["root"]["package_files"] == 1
