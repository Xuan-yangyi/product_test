"""E-10：monitor 需要能判断 DUT 上老化进程是否还活着。"""
from backend.services.config_service import aging_process_alive


class FakeSSH:
    def __init__(self, out):
        self.out = out
        self.cmd = ""

    def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
        self.cmd = cmd
        if isinstance(self.out, Exception):
            raise self.out
        return self.out, "", 0


def test_process_alive_when_pgrep_returns_zero():
    assert aging_process_alive(FakeSSH("0\n")) is True


def test_process_dead_when_pgrep_returns_one():
    assert aging_process_alive(FakeSSH("1\n")) is False


def test_query_error_returns_none_not_false():
    assert aging_process_alive(FakeSSH(RuntimeError("ssh down"))) is None
    assert aging_process_alive(FakeSSH("")) is None


def test_pgrep_pattern_does_not_match_its_own_shell():
    """shell 的 cmdline 含命令原文，pgrep -f 必须用 [c] 破坏自匹配。"""
    ssh = FakeSSH("0\n")
    assert aging_process_alive(ssh) is True
    assert "'[c]v84x6_soc_aging --aging_time'" in ssh.cmd
    assert "pgrep -f 'cv84x6" not in ssh.cmd
