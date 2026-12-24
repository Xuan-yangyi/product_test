"""老化设备发现：网段解析、匹配、回退和 SSH 失败。"""
from backend.services import aging_discovery


def test_parse_subnet_from_ip_command():
    assert aging_discovery.parse_subnet(
        "2: eth0 inet 192.168.66.139/24 scope global eth0") == (
            "192.168.66", 24)
    assert aging_discovery.parse_subnet("192.168.1.") == ("192.168.1", 24)
    assert aging_discovery.parse_subnet("") is None


def test_enumerate_hosts_excludes_self():
    ips = aging_discovery.enumerate_hosts("192.168.66", "192.168.66.139")
    assert "192.168.66.139" not in ips
    assert "192.168.66.1" in ips and "192.168.66.254" in ips
    assert len(ips) == 253


def test_match_device_prefers_device_sn():
    assert aging_discovery.match_device(
        {"sn1": "DEV1", "sn0": "SN1"}, {"DEV1"}) == ("DEV1", "DEV1")
    # sn1 为空才用 sn0
    assert aging_discovery.match_device(
        {"sn1": "", "sn0": "SN1"}, {"SN1"}) == ("SN1", "SN1")
    # sn1 非空但不在工单，即使 sn0 在也不算匹配
    assert aging_discovery.match_device(
        {"sn1": "OTHER", "sn0": "SN1"}, {"SN1"}) == ("OTHER", "")


def test_interface_subnet_falls_back_to_config(mocker):
    class R:
        stdout = ""
    mocker.patch("backend.services.aging_discovery.subprocess.run",
                 return_value=R())
    mocker.patch("backend.services.aging_discovery._network_segment_fallback",
                 return_value="10.1.2.")
    net = aging_discovery.interface_subnet("eth0")
    assert net["subnet"] == "10.1.2.0/24"
    assert net["source"] == "network_config.yaml"


def test_discover_matches_and_reports_missing(mocker):
    mocker.patch.object(aging_discovery, "interface_subnet", return_value={
        "subnet": "192.168.66.0/24", "base": "192.168.66",
        "prefix": 24, "source": "eth0"})
    mocker.patch.object(aging_discovery, "enumerate_hosts",
                        return_value=["192.168.66.82", "192.168.66.83",
                                      "192.168.66.84"])
    mocker.patch("backend.services.device_manager.DeviceManager"
                 ".batch_scan_ips",
                 return_value=[{"ip": "192.168.66.82"},
                               {"ip": "192.168.66.83"},
                               {"ip": "192.168.66.84"}])
    svc = mocker.Mock()
    svc.read_device_oem.side_effect = lambda ip, timeout=5: {
        "192.168.66.82": {"sn1": "DEV1", "sn0": "SN1",
                          "mac0": "aa", "mac1": "bb"},
        "192.168.66.83": {"sn1": "OTHER", "sn0": "SN9"},
    }[ip]
    mocker.patch("backend.services.oem_service.get_oem_service",
                 return_value=svc)

    out = aging_discovery.discover(
        "TEST1234", device_sns=["DEV1", "DEV2"])

    assert out["scanned"] == 3
    assert out["alive"] == 3
    assert out["expected"] == 2
    assert [m["device_sn"] for m in out["matched"]] == ["DEV1"]
    assert out["missing"] == ["DEV2"]
    assert {u["ip"] for u in out["unmatched"]} == {
        "192.168.66.83", "192.168.66.84"}
    # 84 的 SSH 读取异常
    assert any("SSH/OEM" in u["reason"] for u in out["unmatched"])
