"""老化包上传 MD5 校验/重传测试"""
import sys
from pathlib import Path

web_dir = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(web_dir))

from backend.services.config_service import (  # noqa: E402
    AGING_UPLOAD_MAX_ATTEMPTS,
    _file_md5,
    upload_aging_package,
)


class FakeSSH:
    """模拟 SSH：pipe 只记录调用，md5sum 按序返回预置值"""

    def __init__(self, remote_md5s):
        self.remote_md5s = list(remote_md5s)
        self.pipe_calls = 0
        self.events = []
        self.logs = []

    def pipe_file_to_cmd(self, local_file, remote_cmd, timeout=600, on_progress=None):
        self.pipe_calls += 1
        self.events.append(f"PIPE:{remote_cmd}")
        return "", "", 0

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.events.append(cmd)
        if cmd.startswith("md5sum "):
            value = self.remote_md5s.pop(0)
            return f"{value}  /data/pkg.tgz\n", "", 0
        return "", "", 0


def _local_package(tmp_path):
    pkg = tmp_path / "cv84x6_soc_aging.tgz"
    pkg.write_bytes(b"fake-aging-package" * 100)
    return str(pkg), _file_md5(str(pkg))


def test_md5_mismatch_then_success_retries_and_extracts(tmp_path):
    local_tgz, local_md5 = _local_package(tmp_path)
    ssh = FakeSSH(["0" * 32, local_md5])

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "cv84x6_soc_aging",
        "/data/cv84x6_soc_aging.tgz", ssh.logs.append,
    )

    assert ok is True
    assert ssh.pipe_calls == 2
    tar_events = [e for e in ssh.events if e.startswith("tar -xzf ")]
    assert len(tar_events) == 1
    assert "/data/cv84x6_soc_aging.tgz" in tar_events[0]
    assert "--no-same-owner" in tar_events[0]
    # 只有校验通过后才写部署标记
    marker_events = [e for e in ssh.events if ".deploy_md5" in e]
    assert len(marker_events) == 1
    assert local_md5 in marker_events[0]
    assert ssh.events.index(marker_events[0]) > ssh.events.index(tar_events[0])
    # 解压后先统一属主，避免平台侧读取 results/logs Permission denied
    chown_events = [e for e in ssh.events if e.startswith("chown -R linaro:linaro ")]
    assert len(chown_events) == 1
    assert ssh.events.index(tar_events[0]) < ssh.events.index(chown_events[0])
    # 顺序：解压 → 写标记 → chmod → 删除临时 tgz
    chmod_events = [e for e in ssh.events if e.startswith("chmod -R 755 ")]
    assert len(chmod_events) == 1
    assert ssh.events.index(marker_events[0]) < ssh.events.index(chmod_events[0])
    assert ssh.events.index(chmod_events[0]) < len(ssh.events) - 1
    assert ssh.events[-1] == "rm -f /data/cv84x6_soc_aging.tgz"
    # 解压完成后删除临时 tgz（最后一次删除在校验/解压/chmod 之后）
    assert any("MD5 不一致" in line for line in ssh.logs)


def test_five_md5_mismatches_fail_and_cleanup_temp_file(tmp_path):
    local_tgz, local_md5 = _local_package(tmp_path)
    ssh = FakeSSH(["bad1", "bad2", "bad3", "bad4", "bad5"])

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "soc_aging",
        "/data/athena2_soc_aging_v1_2_5.tgz", ssh.logs.append,
    )

    assert ok is False
    assert ssh.pipe_calls == AGING_UPLOAD_MAX_ATTEMPTS == 5
    assert not any(e.startswith("tar -xzf ") for e in ssh.events)
    assert not any(".deploy_md5" in e for e in ssh.events)
    # 每次失败都清理，且最终再次清理，不留临时 tgz
    cleanups = [e for e in ssh.events if e == "rm -f /data/athena2_soc_aging_v1_2_5.tgz"]
    assert len(cleanups) >= 5
    assert ssh.events[-1] == "rm -f /data/athena2_soc_aging_v1_2_5.tgz"


class CleanupFailSSH(FakeSSH):
    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.events.append(cmd)
        if cmd.startswith("md5sum "):
            return f"{self.remote_md5s.pop(0)}  /data/pkg.tgz\n", "", 0
        if cmd.startswith("rm -rf /data/cv84x6_soc_aging"):
            return "", "Permission denied", 1
        return "", "", 0


def test_old_dir_cleanup_failure_aborts_before_tar(tmp_path):
    local_tgz, local_md5 = _local_package(tmp_path)
    ssh = CleanupFailSSH([local_md5])

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "cv84x6_soc_aging",
        "/data/cv84x6_soc_aging.tgz", ssh.logs.append,
    )

    assert ok is False
    assert not any(e.startswith("tar -xzf ") for e in ssh.events)
    assert any("清理旧老化目录失败" in line for line in ssh.logs)
