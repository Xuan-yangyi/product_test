"""PTM 内置客户端：审批隧道后仅写 frpc STCP 配置并启动/停止 frpc。"""
from backend.services import ptm_client


class _FakeProc:
    def __init__(self, *args, **kwargs):
        self.pid = 12345
        self.terminated = False
        self.killed = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.killed = True


def _cfg(tmp_path):
    return {
        "frpc_bin": str(tmp_path / "frpc"),
        "frpc_config": str(tmp_path / "frpc.toml"),
    }


def test_approved_tunnel_writes_stcp_config_and_starts(tmp_path, mocker):
    frpc = tmp_path / "frpc"
    frpc.write_bytes(b"bin")
    procs = []

    def fake_popen(*a, **k):
        p = _FakeProc()
        procs.append(p)
        return p

    mocker.patch.object(ptm_client.subprocess, "Popen", side_effect=fake_popen)
    ptm_client._stop_frpc()

    tunnel = {
        "status": "approved", "server_addr": "123.56.73.173", "server_port": 443,
        "auth_token": "tok", "proxy_name": "ptm_dev_ssh",
        "secret_key": "sec", "local_port": 22,
    }
    ptm_client._sync_tunnel(tunnel, _cfg(tmp_path))

    text = (tmp_path / "frpc.toml").read_text()
    assert 'serverAddr = "123.56.73.173"' in text
    assert "serverPort = 443" in text
    assert 'type = "stcp"' in text
    assert 'secretKey = "sec"' in text
    assert "localPort = 22" in text
    assert len(procs) == 1
    assert ptm_client._frpc_alive()

    # 相同配置不重复启动
    ptm_client._sync_tunnel(tunnel, _cfg(tmp_path))
    assert len(procs) == 1

    # 撤销后停止进程
    ptm_client._sync_tunnel({"status": "revoked"}, _cfg(tmp_path))
    assert procs[0].terminated is True
    assert not ptm_client._frpc_alive()


def test_missing_frpc_binary_does_not_crash(tmp_path):
    ptm_client._stop_frpc()
    ptm_client._sync_tunnel(
        {"status": "approved", "server_addr": "a", "server_port": 1,
         "auth_token": "t", "proxy_name": "p", "secret_key": "s"},
        _cfg(tmp_path))
    assert not ptm_client._frpc_alive()
