"""老化归档：平台日志、summary/full 判定、文件索引、保留清理。"""
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from backend.config import Config
from backend.services import aging_archive
from backend.services.result_service import ResultService


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    log = tmp_path / "log"
    log.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setattr(Config, "DATA_DIR", data)
    monkeypatch.setattr(Config, "LOG_DIR", log)
    monkeypatch.setattr(Config, "ATHENA2_ROOT", tmp_path)
    monkeypatch.setattr(Config, "CFG_DIR", cfg)
    monkeypatch.setattr(aging_archive, "CONFIG_PATH", cfg / "aging_history.json")
    (cfg / "aging_history.json").write_text(json.dumps({
        "enabled": True, "archive_dir": "data/aging_archive",
        "retention_days": 90, "retention_failed_days": 365,
    }), encoding="utf-8")
    # 建表（web_test_records / aging_artifacts）
    ResultService()
    return tmp_path


def _task(status="completed"):
    return {
        "test_id": "t1",
        "status": status,
        "product_model": "SE13",
        "serial_number": "SN1",
        "device_ip": "",
        "params": {"test_code": "AX4C35AZ", "wo_no": "WO1",
                   "device_sn": "DSN1"},
    }


def test_archive_platform_logs_and_artifacts(env):
    (env / "log" / "aging_t1.log").write_text(
        "Aging: 10s Temp: 36.0°C\nAGING_PASS_TPU: run loops: 1\n"
        "AGING_PASS_ALL\nEND elapsed=60s\n", encoding="utf-8")
    (env / "log" / "syslog_t1.log").write_text("syslog\n", encoding="utf-8")

    res = aging_archive.archive_test("t1", task=_task(), device_ip="", upload_idh=False)
    assert res["enabled"] is True
    assert res["state"] == "partial"  # 没有设备端结果
    assert res["full"] is False       # PASS_ALL → summary
    assert (env / "data" / "aging_archive").is_dir()
    kinds = {a["kind"] for a in aging_archive.list_artifacts("t1")}
    assert {"aging_log", "syslog", "meta"} <= kinds


def test_fail_infers_full(env):
    (env / "log" / "aging_t2.log").write_text(
        "Aging: 10s Temp: 40.0°C\nAGING_FAIL_VPU: loop failed\n",
        encoding="utf-8")
    task = _task(status="failed")
    task["test_id"] = "t2"
    res = aging_archive.archive_test("t2", task=task, device_ip="", full=None, upload_idh=False)
    assert res["full"] is True


def test_cleanup_expired_files(env):
    (env / "log" / "aging_t3.log").write_text("AGING_PASS_ALL\n", encoding="utf-8")
    task = _task()
    task["test_id"] = "t3"
    aging_archive.archive_test("t3", task=task, device_ip="", upload_idh=False)
    rows = aging_archive.list_artifacts("t3")
    assert rows

    con = sqlite3.connect(str(Config.DATA_DIR / "results.db"))
    try:
        con.execute(
            "UPDATE aging_artifacts SET retention_until=? WHERE test_id='t3'",
            (datetime.now() - timedelta(days=1),))
        con.commit()
    finally:
        con.close()

    dry = aging_archive.cleanup_expired(dry_run=True)
    assert dry["deleted"] == len(rows)
    assert len(aging_archive.list_artifacts("t3")) == len(rows)

    done = aging_archive.cleanup_expired(dry_run=False)
    assert done["deleted"] == len(rows)
    assert aging_archive.list_artifacts("t3") == []


class _CollectSSH:
    def __init__(self):
        self.calls = []

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if cmd.startswith("ls -d /data/"):
            return "/data/cv84x6_soc_aging\n", "", 0
        if "-printf" in cmd:
            return "3 300000000\n", "", 0
        if "tar -czf" in cmd:
            return "", "", 1  # 让 tar 失败，跳过 sftp，仅验证命令与统计
        return "", "", 0

    def open_sftp(self):
        return None


def test_full_archive_excludes_large_media(tmp_path):
    ssh = _CollectSSH()
    files, err, excluded = aging_archive._collect_device(
        "t-ex", {}, ssh, "192.168.1.9", True, tmp_path)
    tar_cmd = next(c for c in ssh.calls if "tar -czf" in c)
    for pat in ("*.264", "*.265", "*.h264", "*.hevc", "*.yuv",
                "*.mp4", "*.bin"):
        assert f"--exclude='{pat}'" in tar_cmd
    assert excluded == {"count": 3, "bytes": 300000000}
    assert files == []
    assert err == ""


class _FakeSFTP:
    def __init__(self):
        self.gets = []

    def get(self, remote, local):
        self.gets.append(remote)
        with open(local, "wb") as f:
            f.write(b"archive")

    def close(self):
        pass


class _FullSSH:
    def __init__(self):
        self.calls = []
        self.sftp = _FakeSFTP()

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if cmd.startswith("ls -d /data/"):
            return "/data/cv84x6_soc_aging\n", "", 0
        if "-printf" in cmd:
            return "3 300000000\n", "", 0
        return "", "", 0

    def open_sftp(self):
        return self.sftp


def test_full_archive_excludes_media_and_records_stats(tmp_path):
    ssh = _FullSSH()
    files, err, excluded = aging_archive._collect_device(
        "t1", {}, ssh, "192.168.1.9", True, tmp_path)

    assert err == ""
    assert excluded == {"count": 3, "bytes": 300000000}
    tar_cmd = next(c for c in ssh.calls if c.startswith("tar -czf"))
    for pat in ("*.264", "*.265", "*.h264", "*.hevc", "*.yuv", "*.mp4", "*.bin"):
        assert f"--exclude='{pat}'" in tar_cmd
    assert any(kind == "device_results" for kind, _ in files)
    assert (tmp_path / "device_results.tar.gz").is_file()
