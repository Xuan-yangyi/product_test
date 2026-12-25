"""老化包上传重试（5 次）、按 Device SN 重新定位、老化节点 SN 显示。"""
import pytest

import backend.services.aging_discovery as ad
import backend.services.config_service as cs


class FakeSSH:
    def __init__(self):
        self.pipes = 0
        self.removed = 0
        self.execs = []

    def exec_cmd(self, cmd, timeout=10, **kwargs):
        self.execs.append(cmd)
        if cmd.startswith("rm -f"):
            self.removed += 1
        return ("", "", 0)

    def pipe_file_to_cmd(self, local, remote_cmd, timeout=0, on_progress=None):
        self.pipes += 1
        if on_progress:
            on_progress(50, 100)
        return ("", "", 1)  # 模拟传输失败


def test_upload_attempts_is_five():
    assert cs.AGING_UPLOAD_MAX_ATTEMPTS == 5


def test_upload_retries_five_times_and_calls_reconnect(monkeypatch):
    ssh = FakeSSH()
    new_ssh = FakeSSH()
    reconnects = []

    def reconnect(attempt):
        reconnects.append(attempt)
        return new_ssh if attempt == 2 else None

    monkeypatch.setattr(cs, "_remote_file_md5", lambda *a, **k: "different")
    logs = []
    ok = cs.upload_aging_package(
        ssh, "/tmp/x.tgz", "local-md5", "cv84x6_soc_aging",
        "/data/x.tgz", logs.append, reconnect=reconnect)

    assert ok is False
    assert reconnects == [2, 3, 4, 5]
    # 第 1 次用原连接，第 2 次换新连接后一直沿用
    assert ssh.pipes == 1
    assert new_ssh.pipes == 4
    assert any("第 2/5 次" in line for line in logs)


def test_enumerate_range_ok_and_invalid():
    ips, label = ad.enumerate_range("10.80.40.1", "10.80.40.3", "")
    assert ips == ["10.80.40.1", "10.80.40.2", "10.80.40.3"]
    assert label == "10.80.40.1-10.80.40.3"
    with pytest.raises(ValueError):
        ad.enumerate_range("10.80.40.3", "10.80.40.1")
    with pytest.raises(ValueError):
        ad.enumerate_range("10.80.40.1", "10.80.45.1")  # > 1024


def test_find_by_device_sn_returns_current_ip(monkeypatch):
    import backend.services.device_manager as dm_mod
    import backend.services.oem_service as oem_mod

    monkeypatch.setattr(ad, "_own_ip", lambda iface: "10.80.40.2")

    class FakeDM:
        def batch_scan_ips(self, ips, timeout=2, light=True):
            return [{"ip": "10.80.40.10"}, {"ip": "10.80.40.11"}]

    class FakeOem:
        def read_device_oem(self, ip, timeout=5):
            return {"sn1": "DSN-OTHER" if ip == "10.80.40.10" else "DSN-TARGET"}

    monkeypatch.setattr(dm_mod, "DeviceManager", FakeDM)
    monkeypatch.setattr(oem_mod, "get_oem_service", lambda: FakeOem())

    ip = ad.find_by_device_sn(
        "DSN-TARGET", interface="eth0",
        start_ip="10.80.40.10", end_ip="10.80.40.11")
    assert ip == "10.80.40.11"


def test_find_by_device_sn_not_found(monkeypatch):
    import backend.services.device_manager as dm_mod
    import backend.services.oem_service as oem_mod

    monkeypatch.setattr(ad, "_own_ip", lambda iface: "")
    monkeypatch.setattr(dm_mod, "DeviceManager",
                        lambda: type("DM", (), {
                            "batch_scan_ips": lambda self, ips, timeout=2, light=True: []})())
    monkeypatch.setattr(oem_mod, "get_oem_service", lambda: None)
    assert ad.find_by_device_sn(
        "DSN-X", start_ip="10.80.40.1", end_ip="10.80.40.3") == ""


def test_cluster_status_exposes_sn_and_device_sn():
    from backend.services.cluster_manager import ClusterManager

    cm = ClusterManager.__new__(ClusterManager)
    cm._clusters = {"c1": {
        "test_type": "se13_aging_test",
        "product_model": "SE13",
        "created_at": "2026-12-25T00:00:00",
        "status": "running",
        "sub_tests": [{"test_id": "t1", "device_ip": "10.80.40.10",
                       "params": {"sn": "SN1", "device_sn": "DSN1"}}],
    }}

    class FakeTM:
        def get_test(self, test_id):
            return {"status": "running", "steps": [], "progress": {},
                    "serial_number": "SN1"}

    cm._test_manager = FakeTM()
    status = cm.get_cluster_status("c1")
    node = status["nodes"][0]
    assert node["serial_number"] == "SN1"
    assert node["device_sn"] == "DSN1"
