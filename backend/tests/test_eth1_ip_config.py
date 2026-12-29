"""以太网回环 eth1 IP：SD config.txt 的 eth1ip 优先，平台配置仅兜底。

用户口径（2026-12-29）：eth1 应先读 SD 卡 config.txt 的 eth1ip，再配置网络；
平台 `--eth1-ip`（eth.lines.<LINE> / eth.eth1_ip）只在 SD 为空时兜底。
"""
import subprocess
from pathlib import Path

import pytest

from backend.engine.script_runner import ScriptRunner
from backend.services.production import flow_manager, startup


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
        subprocess.run(["bash", "-n", str(p)], check=True)


def test_network_scripts_sd_first_platform_fallback():
    """SD 的 eth1ip 非空时优先；PLATFORM_ETH1_IP 仅在 SD 为空时兜底。"""
    root = Path(__file__).resolve().parents[2]
    se = (root / "data/SE13_test_files/test_network.sh").read_text(encoding="utf-8")
    sm = (root / "data/SM13_test_files/test_network.sh").read_text(encoding="utf-8")
    assert se == sm  # 两文件必须保持内容一致
    for text in (se, sm):
        # SD 已读到 ETH1_IP → 直接用 SD，不覆盖
        assert 'if [ -n "$ETH1_IP" ]; then' in text
        assert "eth1ip 来源: SD config.txt" in text
        # 仅 SD 为空时走平台兜底
        assert 'elif [ -n "$PLATFORM_ETH1_IP" ]; then' in text
        assert "eth1ip 来源: platform" in text
        assert "eth1ip 来源: 均无" in text
        # 不允许未判断 SD 就直接覆盖（旧写法）
        assert 'ETH1_IP="$PLATFORM_ETH1_IP"' in text
        # 平台赋值必须发生在 SD 判断的 elif 分支内（顺序：SD 判断在前）
        i_sd = text.index('if [ -n "$ETH1_IP" ]; then')
        i_plat = text.index('ETH1_IP="$PLATFORM_ETH1_IP"')
        assert i_sd < i_plat
        # apply_eth1_runtime 设置 IP 失败立即 print_summary 退出，不再继续 ping
        rt = text[text.index("apply_eth1_runtime()"):text.index("restore_eth1_runtime()")]
        assert "ip addr add" in rt and "print_summary" in rt and "return 1" in rt
        assert "if ! apply_eth1_runtime; then" in text
    # 文案中立：脚本头/usage/日志不再写 SE13
    for text in (se, sm):
        assert "SE13 网络接口测试" not in text
        assert "网络接口测试" in text


def test_config_txt_eth1ip_from_eth_eth1_ip():
    cfg = {"eth": {"eth1_ip": "192.168.1.21", "lines": {}},
           "network": {}}
    body = startup._config_txt(cfg, "192.168.150.1", "192.168.150.3")
    assert "eth1ip=192.168.1.21\n" in body


def test_config_txt_eth1ip_from_eth_lines_priority():
    cfg = {"eth": {"eth1_ip": "192.168.1.15",
                   "lines": {"SE13": "192.168.1.16"}},
           "test": {"test_type": "se13_interface_test"}}
    body = startup._config_txt(cfg, "192.168.150.1", "192.168.150.3")
    assert "eth1ip=192.168.1.16\n" in body  # line 覆盖优先于 eth1_ip
    body2 = startup._config_txt(cfg, "192.168.150.1", "192.168.150.3",
                                line="SM13")
    assert "eth1ip=192.168.1.15\n" in body2  # 指定 line 无覆盖 -> eth1_ip


def test_config_txt_eth1ip_network_compat():
    cfg = {"network": {"eth1_ip": "192.168.1.30"}}
    body = startup._config_txt(cfg, "192.168.150.1", "192.168.150.3")
    assert "eth1ip=192.168.1.30\n" in body
    # 都没有 -> 空值（不 crash）
    body2 = startup._config_txt({}, "192.168.150.1", "192.168.150.3")
    assert "eth1ip=\n" in body2
