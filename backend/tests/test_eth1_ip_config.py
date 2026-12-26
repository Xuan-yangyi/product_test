"""以太网回环 eth1 IP：平台配置优先，缺省才回退 SD config.txt。

现场背景：eth_check 原来只从 SD 卡 config.txt 读 eth1ip，导致 SE13 不敢删
config.txt；config.txt 留在卡上，板子一旦丢 ATFT 重启就进 TFTP 流程卡死。
现在平台配置 `eth.eth1_ip`（可按产品线覆盖，默认 192.168.1.15）优先。
"""
import subprocess
from pathlib import Path

import pytest

from backend.engine.script_runner import ScriptRunner
from backend.services.production import flow_manager


def _cfg(ip="192.168.1.15", lines=None):
    return {"eth": {"eth1_ip": ip, "lines": lines or {}}}


def test_default_eth1_ip():
    assert flow_manager.eth1_ip_for_test_type(
        "se13_interface_test", _cfg()) == "192.168.1.15"
    assert flow_manager.eth1_ip_for_test_type(
        "sm13_interface_test", _cfg()) == "192.168.1.15"


def test_line_override_wins():
    cfg = _cfg("192.168.1.15", {"SE13": "192.168.1.16"})
    assert flow_manager.eth1_ip_for_test_type("se13_interface_test", cfg) == "192.168.1.16"
    assert flow_manager.eth1_ip_for_test_type("sm13_interface_test", cfg) == "192.168.1.15"


def test_missing_config_falls_back_to_sd():
    assert flow_manager.eth1_ip_for_test_type("se13_interface_test", {}) == ""
    assert flow_manager.eth1_ip_for_test_type(
        "se13_interface_test", {"eth": {"eth1_ip": "  "}}) == ""
    assert flow_manager.eth1_ip_for_test_type(
        "se13_interface_test", _cfg("", {"SE13": ""})) == ""


def test_invalid_config_raises_clear_error():
    for bad in ("192.168.1", "192.168.1.999", "abc", "192.168.1.15/24"):
        with pytest.raises(ValueError, match="eth.eth1_ip 非法"):
            flow_manager.eth1_ip_for_test_type("se13_interface_test", _cfg(bad))


def test_runner_appends_eth1_ip_only_for_eth(monkeypatch):
    monkeypatch.setattr(flow_manager, "load_config",
                        lambda: _cfg("192.168.1.15"))
    runner = ScriptRunner("se13_interface_test")
    eth_cmd = runner._augment_cmd("ETH", "./test_network.sh")
    assert eth_cmd == "./test_network.sh --eth1-ip 192.168.1.15"
    assert runner._augment_cmd("USB", "./test_usb.sh") == "./test_usb.sh"


def test_runner_omits_arg_when_config_missing(monkeypatch):
    monkeypatch.setattr(flow_manager, "load_config", lambda: {})
    runner = ScriptRunner("se13_interface_test")
    assert runner._augment_cmd("ETH", "./test_network.sh") == "./test_network.sh"


def test_runner_fails_clearly_on_invalid_config(monkeypatch):
    monkeypatch.setattr(flow_manager, "load_config",
                        lambda: _cfg("not-an-ip"))

    class SSHBoom:
        def exec_cmd(self, *a, **kw):
            raise AssertionError("配置非法时不能执行脚本")

    runner = ScriptRunner("se13_interface_test")
    res = runner.run_ssh(SSHBoom(), "eth_check")
    assert res["result"] == "fail"
    assert "eth.eth1_ip 非法" in res["output"]


def test_network_scripts_accept_eth1_ip_arg():
    root = Path(__file__).resolve().parents[2]
    for line in ("SE13", "SM13"):
        p = root / "data" / f"{line}_test_files" / "test_network.sh"
        text = p.read_text(encoding="utf-8")
        assert "--eth1-ip" in text
        assert "PLATFORM_ETH1_IP" in text
        # 平台值必须覆盖 SD 读出来的 ETH1_IP
        assert 'ETH1_IP="$PLATFORM_ETH1_IP"' in text
        subprocess.run(["bash", "-n", str(p)], check=True)
