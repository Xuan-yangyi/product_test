"""2.2.18：失败 full 归档排除大体积媒体码流，并记录排除统计。"""
from pathlib import Path

from backend.services import aging_archive


class FakeSFTP:
    def get(self, remote, local):
        Path(local).write_bytes(b"x")

    def close(self):
        pass


class FakeSSH:
    def __init__(self):
        self.calls = []

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if cmd.startswith("ls -d /data/cv84x6_soc_aging"):
            return "/data/cv84x6_soc_aging\n", "", 0
        if "-printf" in cmd and "-size +10M" in cmd:
            return "3 300000000\n", "", 0
        return "", "", 0

    def open_sftp(self):
        return FakeSFTP()


def test_full_archive_excludes_media_and_records_stats(tmp_path):
    ssh = FakeSSH()
    files, err, excluded = aging_archive._collect_device(
        "t-ex", {}, ssh, "192.168.1.9", True, tmp_path)

    assert err == ""
    assert excluded == {"count": 3, "bytes": 300000000}
    tar_cmd = next(c for c in ssh.calls if c.startswith("tar -czf"))
    assert "--exclude-from=" in tar_cmd
    for pat in ("*.264", "*.265", "*.h264", "*.hevc", "*.yuv", "*.mp4", "*.bin"):
        assert f"--exclude='{pat}'" in tar_cmd
    # >10MB 文件清单也要生成并被 tar 使用
    assert any("-size +10M -print" in c for c in ssh.calls)
    assert any(kind == "device_results" for kind, _ in files)
    assert any(kind == "device_aging_log" for kind, _ in files)
