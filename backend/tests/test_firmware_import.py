"""U 盘 / SD 固件导入：设备过滤、只读挂载、路径逃逸、拷贝入池。"""
import hashlib
import json
import os
import time
from pathlib import Path

import pytest

from backend.config import Config
from backend.services import firmware_import as fi
from backend.services import firmware_manager as fm


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(Config, "CFG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(Config, "ATHENA2_ROOT", tmp_path)
    monkeypatch.setattr(fi, "MOUNT_ROOT", tmp_path / "mnt")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    fi._ACTIVE_MOUNTS.clear()
    yield
    fi._ACTIVE_MOUNTS.clear()


LSBLK = {
    "blockdevices": [
        {"name": "sda", "size": 100000000000, "type": "disk", "fstype": None,
         "label": None, "mountpoint": None, "rm": False, "children": [
             {"name": "sda1", "size": 90000000000, "type": "part",
              "fstype": "ext4", "label": "root", "mountpoint": "/", "rm": False},
             {"name": "sda2", "size": 10000000000, "type": "part",
              "fstype": "ext4", "label": "data", "mountpoint": "/data", "rm": False},
         ]},
        {"name": "sdb", "size": 32000000000, "type": "disk", "fstype": None,
         "label": None, "mountpoint": None, "rm": True, "children": [
             {"name": "sdb1", "size": 32000000000, "type": "part",
              "fstype": "exfat", "label": "FW", "mountpoint": "", "rm": True},
         ]},
        {"name": "mmcblk1", "size": 16000000000, "type": "disk", "fstype": None,
         "label": None, "mountpoint": None, "rm": False, "children": [
             {"name": "mmcblk1p1", "size": 16000000000, "type": "part",
              "fstype": "vfat", "label": "SD", "mountpoint": "", "rm": False},
         ]},
    ]
}


def _fake_run_lsblk(cmd, timeout=30):
    if cmd and cmd[0] == "lsblk":
        return 0, json.dumps(LSBLK), ""
    return 1, "", "not mocked"


def test_list_devices_excludes_system_disk(monkeypatch):
    monkeypatch.setattr(fi, "_run", _fake_run_lsblk)
    devs = {d["device"] for d in fi.list_devices()}
    assert "/dev/sdb1" in devs
    assert "/dev/mmcblk1p1" in devs          # SD 也允许
    assert "/dev/sda1" not in devs           # 系统盘（含 /、/data）禁止
    assert "/dev/sda2" not in devs


def test_mount_device_readonly_flags(monkeypatch):
    calls = []

    def fake(cmd, timeout=30):
        calls.append(cmd)
        if cmd[0] == "lsblk":
            return 0, json.dumps(LSBLK), ""
        if cmd[0] == "findmnt":
            return 1, "", ""
        if cmd[0] == "mount":
            return 0, "", ""
        return 1, "", ""

    monkeypatch.setattr(fi, "_run", fake)
    fi.mount_device("/dev/sdb1")
    mount_calls = [c for c in calls if c[0] == "mount"]
    assert mount_calls
    args = mount_calls[0]
    assert "ro,nosuid,nodev,noexec" in args
    assert args[-1].endswith("/mnt/sdb1")


def test_mount_auto_umounts_os_auto_mount(monkeypatch):
    calls = []

    def fake(cmd, timeout=30):
        calls.append(cmd)
        if cmd[0] == "lsblk":
            return 0, json.dumps(LSBLK), ""
        if cmd[0] == "findmnt":
            if "--mountpoint" in cmd:
                return 1, "", ""
            return 0, "/media/storage-hot-sda1\n", ""
        if cmd[0] in ("umount", "mount"):
            return 0, "", ""
        return 1, "", ""

    monkeypatch.setattr(fi, "_run", fake)
    res = fi.mount_device("/dev/sdb1")
    names = [c[0] for c in calls if c[0] in ("umount", "mount")]
    assert names == ["umount", "mount"]          # 先卸自动挂载，再只读挂载
    assert res["remounted_from"] == ["/media/storage-hot-sda1"]
    assert "ro,nosuid,nodev,noexec" in [c for c in calls if c[0] == "mount"][0]


def test_mount_busy_falls_back_to_remount_ro(monkeypatch):
    calls = []

    def fake(cmd, timeout=30):
        calls.append(cmd)
        if cmd[0] == "lsblk":
            return 0, json.dumps(LSBLK), ""
        if cmd[0] == "findmnt":
            if "--mountpoint" in cmd:
                return 1, "", ""
            return 0, "/media/storage-hot-sda1\n", ""
        if cmd[0] == "umount":
            return 1, "", "target is busy"
        if cmd[0] == "mount":
            return 0, "", ""
        return 1, "", ""

    monkeypatch.setattr(fi, "_run", fake)
    res = fi.mount_device("/dev/sdb1")
    assert res["already"] is True and res["readonly"] is True
    assert res["mountpoint"] == "/media/storage-hot-sda1"
    remounts = [c for c in calls if c[0] == "mount" and any("remount" in x for x in c)]
    assert remounts and "ro,nosuid,nodev,noexec" in remounts[0][2]
    fi._ACTIVE_MOUNTS.pop("/dev/sdb1", None)


def test_mount_rejects_non_removable(monkeypatch):
    monkeypatch.setattr(fi, "_run", _fake_run_lsblk)
    with pytest.raises(ValueError, match="不允许挂载"):
        fi.mount_device("/dev/sda1")


def _mount_with_file(tmp_path, name="fw.tgz", data=b"hello"):
    base = fi.MOUNT_ROOT / "sdb1"
    base.mkdir(parents=True, exist_ok=True)
    (base / name).write_bytes(data)
    return base


def test_list_files_filters_and_path_escape(monkeypatch):
    base = _mount_with_file(Path("/tmp"))
    (base / "readme.txt").write_text("x")
    (base / "evil").symlink_to("/etc/passwd")
    monkeypatch.setattr(fi, "MAX_FILE_BYTES", 10)
    items = fi.list_files("/dev/sdb1", "")
    names = {i["name"]: i for i in items}
    assert names["fw.tgz"]["selectable"] is True
    assert names["readme.txt"]["selectable"] is False
    assert "evil" not in names                # 符号链接不返回
    # 根路径的多种写法都要能列
    for root in ("", ".", "./", "/"):
        assert fi.list_files("/dev/sdb1", root)
    with pytest.raises(ValueError, match="逃逸"):
        fi.list_files("/dev/sdb1", "../../etc")


def test_import_copies_hashes_and_writes_meta(monkeypatch):
    data = b"firmware-bytes"
    _mount_with_file(Path("/tmp"), "fw.tgz", data)
    res = fi.import_files("SE13", "/dev/sdb1", ["fw.tgz"],
                          reason="U 盘导入", operator="pm")
    job = {}
    for _ in range(100):
        job = fi.job_progress(res["job_id"])
        if job["state"] in ("success", "failed"):
            break
        time.sleep(0.02)
    assert job["state"] == "success", job
    target = fm.pool_root() / "SE13" / "fw.tgz"
    assert target.read_bytes() == data
    assert job["results"][0]["sha256"] == hashlib.sha256(data).hexdigest()
    meta = json.loads((target.with_name(target.name + ".meta.json"))
                      .read_text(encoding="utf-8"))
    assert meta["sha256"] == hashlib.sha256(data).hexdigest()
    assert meta["source"] == "usb:/dev/sdb1"
    assert meta["reason"] == "U 盘导入"


def test_import_refuses_overwrite(monkeypatch):
    _mount_with_file(Path("/tmp"), "fw.tgz", b"new")
    target = fm.pool_root() / "SE13" / "fw.tgz"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"old")
    res = fi.import_files("SE13", "/dev/sdb1", ["fw.tgz"])
    job = {}
    for _ in range(100):
        job = fi.job_progress(res["job_id"])
        if job["state"] in ("success", "failed"):
            break
        time.sleep(0.02)
    assert job["state"] == "failed"
    assert "拒绝覆盖" in job["error"]
    assert target.read_bytes() == b"old"


def test_import_rejects_bad_suffix_and_symlink(monkeypatch):
    base = _mount_with_file(Path("/tmp"))
    (base / "x.txt").write_text("x")
    with pytest.raises(ValueError, match="白名单"):
        fi.import_files("SE13", "/dev/sdb1", ["x.txt"])
    (base / "link.tgz").symlink_to("/etc/passwd")
    with pytest.raises(ValueError, match="逃逸|不存在|普通文件"):
        fi.import_files("SE13", "/dev/sdb1", ["link.tgz"])


# ------------------------------------------------------------------ dfss 远程导入
def test_remote_url_validation():
    ok = "open@sophgo.com:product-test/images/SE13/tftp.tgz"
    assert fi._validate_dfss_url(ok, "SE13") == ok
    for bad in (
        "open@sophgo.com:/open/product-test/images/SE13/tftp.tgz",
        "open@sophgo.com:product-test/images/SM13/tftp.tgz",
        "http://x/tftp.tgz",
        "open@sophgo.com:product-test/images/SE13/tftp.bin",
    ):
        with pytest.raises(ValueError):
            fi._validate_dfss_url(bad, "SE13")


def _fake_dfss(tmp_path, body: str):
    p = tmp_path / "dfss-cpp-linux-arm64"
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return p


def test_remote_import_success_with_fake_dfss(tmp_path, monkeypatch):
    fake = _fake_dfss(tmp_path, 'printf "fake-firmware" > tftp.tgz\n')
    monkeypatch.setattr(fi, "_dfss_binary", lambda: fake)
    res = fi.import_remote(
        "TMP13", "open@sophgo.com:product-test/images/TMP13/tftp.tgz",
        reason="dfss 导入", operator="pm")
    job = {}
    for _ in range(200):
        job = fi.job_progress(res["job_id"])
        if job["state"] in ("success", "failed"):
            break
        time.sleep(0.02)
    assert job["state"] == "success", job
    assert job["stage"] == "done"
    target = fm.pool_root() / "TMP13" / "tftp.tgz"
    assert target.read_bytes() == b"fake-firmware"
    meta = json.loads((target.with_name(target.name + ".meta.json"))
                      .read_text(encoding="utf-8"))
    assert meta["source"] == "dfss"
    assert meta["declared_line"] == "TMP13"
    assert meta["url"].startswith("open@sophgo.com:product-test/images/TMP13/")
    assert job["results"][0]["sha256"] == hashlib.sha256(b"fake-firmware").hexdigest()


def test_remote_import_failure_reports_dfss_output(tmp_path, monkeypatch):
    fake = _fake_dfss(tmp_path, 'echo "boom-server" >&2\nexit 3\n')
    monkeypatch.setattr(fi, "_dfss_binary", lambda: fake)
    res = fi.import_remote(
        "TMP13", "open@sophgo.com:product-test/images/TMP13/tftp.tgz")
    job = {}
    for _ in range(200):
        job = fi.job_progress(res["job_id"])
        if job["state"] in ("success", "failed"):
            break
        time.sleep(0.02)
    assert job["state"] == "failed"
    assert "退出码 3" in job["error"]


def test_remote_binary_env_missing(monkeypatch):
    monkeypatch.setenv("PT_DFSS_BINARY", "/nonexistent/dfss")
    with pytest.raises(ValueError, match="不存在"):
        fi._dfss_binary()


def test_remote_import_cancel_kills_and_keeps_pool_clean(tmp_path, monkeypatch):
    fake = _fake_dfss(tmp_path, "sleep 30\n")
    monkeypatch.setattr(fi, "_dfss_binary", lambda: fake)
    res = fi.import_remote(
        "TMP13", "open@sophgo.com:product-test/images/TMP13/tftp.tgz")
    job = {}
    for _ in range(100):
        job = fi.job_progress(res["job_id"])
        if job["state"] == "running":
            break
        time.sleep(0.02)
    out = fi.cancel_job(res["job_id"])
    assert out["state"] == "cancelled"
    assert not (fm.pool_root() / "TMP13" / "tftp.tgz").exists()
