"""P1-9：老化包上传超时 / 解压空间不足的非破坏性压测。

用 FakeSSH 模拟 2.4GB 包传输超时和 tar 写盘 ENOSPC，不真实填盘。
期望：不无限重试、失败有明确日志、远端临时包被清理、不写部署标记。
"""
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
    def __init__(self, *, pipe_result=(None, 0), remote_md5=None,
                 tar_result=(None, 0), rm_result=(None, 0)):
        self.pipe_result = pipe_result       # (stderr, code)
        self.remote_md5 = remote_md5
        self.tar_result = tar_result
        self.rm_result = rm_result
        self.pipe_calls = 0
        self.events = []
        self.logs = []

    def pipe_file_to_cmd(self, local_file, remote_cmd, timeout=600,
                         on_progress=None):
        self.pipe_calls += 1
        self.events.append(f"PIPE:{remote_cmd}")
        stderr, code = self.pipe_result
        return "", stderr or "", code

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.events.append(cmd)
        if cmd.startswith("md5sum "):
            return f"{self.remote_md5 or ''}  /data/pkg.tgz\n", "", 0
        if cmd.startswith("rm -rf /data/"):
            stderr, code = self.rm_result
            return "", stderr or "", code
        if cmd.startswith("tar -xzf "):
            stderr, code = self.tar_result
            return "", stderr or "", code
        return "", "", 0


def _pkg(tmp_path):
    p = tmp_path / "cv84x6_soc_aging.tgz"
    p.write_bytes(b"x" * 4096)
    return str(p), _file_md5(str(p))


def test_upload_timeout_retries_bounded_and_cleans_temp(tmp_path):
    local_tgz, local_md5 = _pkg(tmp_path)
    ssh = FakeSSH(pipe_result=("scp: connection timed out", -1))

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "cv84x6_soc_aging",
        "/data/cv84x6_soc_aging.tgz", ssh.logs.append,
    )

    assert ok is False
    assert ssh.pipe_calls == AGING_UPLOAD_MAX_ATTEMPTS
    assert any("上传失败" in x for x in ssh.logs)
    assert any("5 次" in x or f"{AGING_UPLOAD_MAX_ATTEMPTS} 次" in x
               for x in ssh.logs)
    # 每次失败和最终失败都清理远端临时 tgz
    rm_events = [e for e in ssh.events
                 if e == "rm -f /data/cv84x6_soc_aging.tgz"]
    assert len(rm_events) >= AGING_UPLOAD_MAX_ATTEMPTS
    # 未校验通过，不能解压/写标记
    assert not any(e.startswith("tar -xzf ") for e in ssh.events)
    assert not any(".deploy_md5" in e for e in ssh.events)


def test_extract_no_space_fails_cleans_temp_and_no_marker(tmp_path):
    local_tgz, local_md5 = _pkg(tmp_path)
    ssh = FakeSSH(remote_md5=local_md5,
                  tar_result=("tar: write error: No space left on device", 1))

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "cv84x6_soc_aging",
        "/data/cv84x6_soc_aging.tgz", ssh.logs.append,
    )

    assert ok is False
    assert any("解压失败" in x and "No space" in x for x in ssh.logs)
    assert "rm -f /data/cv84x6_soc_aging.tgz" in ssh.events
    assert not any(".deploy_md5" in e for e in ssh.events)


def test_old_dir_cleanup_failure_aborts_before_extract(tmp_path):
    local_tgz, local_md5 = _pkg(tmp_path)
    ssh = FakeSSH(remote_md5=local_md5,
                  rm_result=("rm: cannot remove: No space left on device", 1))

    ok = upload_aging_package(
        ssh, local_tgz, local_md5, "cv84x6_soc_aging",
        "/data/cv84x6_soc_aging.tgz", ssh.logs.append,
    )

    assert ok is False
    assert any("清理旧老化目录失败" in x for x in ssh.logs)
    assert not any(e.startswith("tar -xzf ") for e in ssh.events)
    assert not any(".deploy_md5" in e for e in ssh.events)
