"""老化节点 SSH 命令执行 API 白名单/限流测试。"""
import pytest

from backend.api import device as device_api


class _FakeRequest:
    class _Client:
        host = "10.0.0.1"
    client = _Client()


def _prep(monkeypatch, allowed, ssh_result=("ok\n", "", 0)):
    from backend.api import cluster_api

    class FakeCM:
        _clusters = {"c1": {"sub_tests": [{"device_ip": ip} for ip in allowed]}}

    monkeypatch.setattr(cluster_api, "get_cluster_manager", lambda: FakeCM())
    monkeypatch.setattr(device_api, "_scanned_online", {})
    # 每个用例重置限流状态，避免上一个用例的最近执行时间影响本用例
    device_api._exec_last.clear()
    device_api._exec_ip_locks.clear()
    try:
        from backend.services.production import station_config
        monkeypatch.setattr(station_config, "load", lambda: {"stations": []})
    except Exception:
        pass

    calls = []

    class FakeSSH:
        def connect(self, ip, user="root", password="", timeout=10, **kw):
            calls.append(("connect", ip, user))
            return True

        def exec_cmd(self, cmd, timeout=30, **kw):
            calls.append(("exec", cmd, timeout))
            return ssh_result

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr("backend.engine.ssh_client.SSHClient", FakeSSH)
    return calls


def test_exec_runs_allowed_command(monkeypatch):
    calls = _prep(monkeypatch, ["10.0.0.5"])
    out = device_api.exec_on_device(
        "10.0.0.5", device_api.ExecRequest(command="bm_version", timeout=10),
        _FakeRequest())
    assert out["stdout"] == "ok\n"
    assert out["exit_code"] == 0
    assert ("connect", "10.0.0.5", "linaro") in calls


def test_exec_rejects_ip_not_in_allowlist(monkeypatch):
    _prep(monkeypatch, ["10.0.0.5"])
    with pytest.raises(Exception) as e:
        device_api.exec_on_device(
            "10.0.0.6", device_api.ExecRequest(command="id"), _FakeRequest())
    assert getattr(e.value, "status_code", None) == 403


def test_exec_rejects_long_command(monkeypatch):
    _prep(monkeypatch, ["10.0.0.5"])
    with pytest.raises(Exception) as e:
        device_api.exec_on_device(
            "10.0.0.5",
            device_api.ExecRequest(command="a" * (device_api.EXEC_MAX_COMMAND + 1)),
            _FakeRequest())
    assert getattr(e.value, "status_code", None) == 400


def test_exec_clamps_timeout(monkeypatch):
    calls = _prep(monkeypatch, ["10.0.0.5"])
    dev = device_api.exec_on_device(
        "10.0.0.5", device_api.ExecRequest(command="sleep 1", timeout=9999),
        _FakeRequest())
    exec_calls = [c for c in calls if c[0] == "exec"]
    assert exec_calls and exec_calls[0][2] == device_api.EXEC_MAX_TIMEOUT


def test_exec_scan_cache_allows_recently_scanned(monkeypatch):
    _prep(monkeypatch, [])
    device_api._remember_scanned(["10.0.0.77"])
    device_api.exec_on_device(
        "10.0.0.77", device_api.ExecRequest(command="hostname"), _FakeRequest())


def test_exec_per_ip_serialization(monkeypatch):
    _prep(monkeypatch, ["10.0.0.5"])
    # 模拟同 IP 已有命令在跑
    lock = device_api._exec_ip_locks.setdefault("10.0.0.5", __import__("threading").Lock())
    lock.acquire()
    try:
        with pytest.raises(Exception) as e:
            device_api.exec_on_device(
                "10.0.0.5", device_api.ExecRequest(command="id"), _FakeRequest())
        assert getattr(e.value, "status_code", None) == 429
    finally:
        lock.release()
