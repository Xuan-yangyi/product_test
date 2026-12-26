"""并行步骤共用 SSHClient 的并发安全回归测试。"""
import threading
import time

from backend.engine.ssh_client import SSHClient


class _FakeTransport:
    def is_active(self):
        return True


class _FakeChannel:
    def __init__(self, ready: bool = False):
        self.status_event = threading.Event()
        self.closed = False
        if ready:
            self.status_event.set()

    def settimeout(self, timeout):
        pass

    def close(self):
        self.closed = True

    def recv_exit_status(self):
        return 0


class _FakeStdout:
    def __init__(self, channel):
        self.channel = channel

    def read(self):
        return b"ok\n"


class _FakeClient:
    def __init__(self, ready: bool = False):
        self.closed = False
        self.channel = _FakeChannel(ready=ready)

    def exec_command(self, cmd, timeout=None):
        return None, _FakeStdout(self.channel), None

    def get_transport(self):
        return _FakeTransport()

    def close(self):
        self.closed = True


def test_exec_timeout_closes_only_own_channel():
    """单条命令超时只能关自己的 channel，不能关共享 transport。"""
    ssh = SSHClient()
    fake = _FakeClient(ready=False)
    ssh._client = fake

    stdout, stderr, code = ssh.exec_cmd("echo x", timeout=0.05)

    assert code == -1
    assert "超时" in stderr
    assert fake.channel.closed is True
    assert fake.closed is False


def test_concurrent_reconnect_only_connects_once(monkeypatch):
    """多个并行步骤同时断线时，只允许一个线程真正建立连接。"""
    ssh = SSHClient()
    ssh.ip = "192.0.2.1"
    ssh._user = "linaro"
    fake = _FakeClient(ready=True)
    calls = []

    def fake_connect(*args, **kwargs):
        calls.append(time.monotonic())
        time.sleep(0.05)
        with ssh._state_lock:
            ssh._client = fake
        return True

    monkeypatch.setattr(ssh, "connect", fake_connect)

    results = []
    threads = [
        threading.Thread(target=lambda: results.append(ssh._try_reconnect()))
        for _ in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2)

    assert results == [True] * 6
    assert len(calls) == 1
