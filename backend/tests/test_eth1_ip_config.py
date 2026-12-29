"""以太网 eth1 IP：只从 SD config.txt 的 eth1ip 读取，平台不再下发 --eth1-ip。

用户最终口径（2026-12-29）：eth0/eth1 同一局域网（ipaddr/eth1ip/routeip 同 /24）；
eth1 IP 只来自 SD config.txt 的 eth1ip，缺则配置阶段 FAIL；平台 `eth.lines.<LINE>`
/ `eth.eth1_ip` 仅用于 startup 生成 SD config.txt，默认留空（不写死 192.168.1.15）。
"""
import subprocess
from pathlib import Path

import pytest

from backend.engine.script_runner import ScriptRunner
from backend.services.production import flow_manager, startup


def _cfg(ip="192.168.1.15", lines=None):
    return {"eth": {"eth1_ip": ip, "lines": lines or {}}}


def test_default_eth1_ip():
    assert flow_manager.DEFAULT_CONFIG["eth"]["eth1_ip"] == ""
    assert flow_manager.DEFAULT_CONFIG["eth"]["lines"] == {}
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
    for bad in ("192.168.1", "192.168.1.999", "abc", "192.168.1.15/24",
                "192.168.01.5", "000.0.0.0", "1.2.3.4.", ".1.2.3.4", "1..2.3"):
        with pytest.raises(ValueError, match="eth.eth1_ip 非法"):
            flow_manager.eth1_ip_for_test_type("se13_interface_test", _cfg(bad))
    # 合法边界：单段 0、常规地址
    assert flow_manager.eth1_ip_for_test_type(
        "se13_interface_test", _cfg("10.80.40.65")) == "10.80.40.65"
    assert flow_manager.eth1_ip_for_test_type(
        "se13_interface_test", _cfg("0.0.0.0")) == "0.0.0.0"


def test_runner_no_longer_appends_eth1_ip(monkeypatch):
    """runner 不再向 ETH 脚本传 --eth1-ip（第 4 条）。"""
    import backend.engine.script_runner as sr
    assert not hasattr(ScriptRunner, "_augment_cmd")
    assert "--eth1-ip" not in Path(sr.__file__).read_text(encoding="utf-8")
    monkeypatch.setattr(flow_manager, "load_config",
                        lambda: _cfg("192.168.1.15"))

    seen = {}

    class FakeSSH:
        def exec_cmd(self, cmd, **kw):
            seen["cmd"] = cmd
            return "QA_PASS_NETWORK", "", 0

    runner = ScriptRunner("se13_interface_test")
    res = runner.run_ssh(FakeSSH(), "eth_check")
    assert res["result"] == "pass"
    assert "--eth1-ip" not in seen["cmd"]
    assert "test_network.sh" in seen["cmd"]


def test_network_scripts_no_eth1_ip_arg():
    """脚本不再接受 --eth1-ip / PLATFORM_ETH1_IP，不设默认 192.168.1.15。"""
    root = Path(__file__).resolve().parents[2]
    for line in ("SE13", "SM13"):
        p = root / "data" / f"{line}_test_files" / "test_network.sh"
        text = p.read_text(encoding="utf-8")
        assert "--eth1-ip" not in text
        assert "PLATFORM_ETH1_IP" not in text
        assert "192.168.1.15" not in text
        # parse_args 无 --eth1-ip 分支，传了会走未知参数
        pa = text[text.index("parse_args()"):text.index("check_device_reachable()")]
        assert "--eth1-ip" not in pa
        assert "*) echo \"未知参数: $1\"; usage; exit 1 ;;" in pa
        subprocess.run(["bash", "-n", str(p)], check=True)


def _scripts():
    root = Path(__file__).resolve().parents[2]
    se = (root / "data/SE13_test_files/test_network.sh").read_text(encoding="utf-8")
    sm = (root / "data/SM13_test_files/test_network.sh").read_text(encoding="utf-8")
    return se, sm


def test_network_scripts_eth1_ip_only_from_sd():
    """eth1 IP 只来自 SD config.txt 的 eth1ip；缺失直接 FAIL，不猜、不用默认值。"""
    se, sm = _scripts()
    assert se == sm  # 两文件必须保持内容一致
    for text in (se, sm):
        main = text[text.index("main() {"):]
        assert 'ETH1_IP="$(cfg_value eth1ip)"' in text
        assert 'if [ -n "$ETH1_IP" ]; then' in main
        assert "eth1ip 来源: SD config.txt" in main
        assert 'add_result "网口 IP 配置" "FAIL" "配置未就绪: SD config.txt 未配置 eth1ip"' in main
        assert "PLATFORM_ETH1_IP" not in text
        assert "--eth1-ip" not in text
        # 没有 elif 平台兜底分支，也没有给 ETH1_IP 赋默认值
        assert 'ETH1_IP="$(cfg_value eth1ip)"' in text
        assert 'ETH1_IP="192.' not in text
        # 缺 eth1ip 的 FAIL 发生在 ping 之前
        assert main.index("SD config.txt 未配置 eth1ip") < main.index("test_eth_basic")
        # apply_eth1_runtime 设置 IP 失败立即 print_summary 退出，不再继续 ping
        rt = text[text.index("apply_eth1_runtime()"):text.index("restore_eth1_runtime()")]
        assert "ip addr add" in rt and "print_summary" in rt and "return 1" in rt
    # 文案中立：脚本头/usage/日志不再写 SE13
    for text in (se, sm):
        assert "SE13 网络接口测试" not in text
        assert "网络接口测试" in text


def test_network_scripts_eth0_eth1_ip_precheck_before_ping():
    """SD ipaddr/eth1ip 缺任一项直接 FAIL；先配/校验 eth0/eth1 再 ping。"""
    se, sm = _scripts()
    assert se == sm
    for text in (se, sm):
        main = text[text.index("main() {"):]
        # 1) 缺 ipaddr 直接 FAIL，不再猜地址/继续（失败项区分 配置未就绪）
        assert "未配置 SD ipaddr" in main
        assert 'add_result "网口 IP 配置" "FAIL" "配置未就绪: 未配置 SD ipaddr（eth0 目标地址）"' in main
        # 2) 缺 SD eth1ip 直接 FAIL
        assert "SD config.txt 未配置 eth1ip" in main
        assert 'add_result "网口 IP 配置" "FAIL" "配置未就绪: SD config.txt 未配置 eth1ip"' in main
        # 3) 顺序：读 SD → 校验 ipaddr/eth1ip → 配 eth0 → 配 eth1 → ping
        i_load = main.index("load_sd_config")
        i_eth0 = main.index("configure_eth0_runtime")
        i_eth1 = main.index("apply_eth1_runtime")
        i_basic = main.index("test_eth_basic")
        assert i_load < i_eth0 < i_eth1 < i_basic
        # 4) eth0 有其它地址不算失败：保留（不 flush）、日志告警实际地址列表，
        #    继续补 ipaddr/24；只有 add 失败或 wait_addr 校验不到才 FAIL
        assert "eth0 当前已有其它地址" in text
        assert "log_warn" in text and "current_addrs" in text
        assert "eth0 当前主地址 ${primary}" not in text
        assert "eth0 当前主地址 ${primary} != 期望" not in text
        eth0_fn = text[text.index("configure_eth0_runtime()"):text.index("ping_with_retry()")]
        i_warn = eth0_fn.index("log_warn")
        i_add = eth0_fn.index('run_sudo ip addr add "${ETH0_TARGET}/24" dev eth0')
        i_wait = eth0_fn.index('wait_addr eth0 "$ETH0_TARGET" 10')
        assert i_warn < i_add < i_wait
        assert "current_addrs=" in eth0_fn
        assert "ip -4 -o addr show dev eth0 scope global" in eth0_fn
        assert "ip addr flush" not in eth0_fn
        # eth0 配置失败仅两类：补 ipaddr 失败 / wait_addr 校验超时
        fails = [l.strip() for l in eth0_fn.splitlines() if "add_result" in l]
        assert any("eth0 补 ipaddr ${ETH0_TARGET}/24 失败" in l for l in fails)
        assert any("eth0 IP ${ETH0_TARGET} 设置超时(10s)" in l for l in fails)
        assert all("当前主地址" not in l for l in fails)
        # 5) eth0 只补缺的地址（记录 ETH0_ADDR_ADDED），退出只删它
        eth0_fn = text[text.index("configure_eth0_runtime()"):text.index("ping_with_retry()")]
        assert "ip_has_addr eth0" in eth0_fn
        assert "ETH0_ADDR_ADDED=1" in eth0_fn
        assert 'if [ "$ETH0_ADDR_ADDED" -eq 1 ]; then run_sudo ip addr del "${ETH0_TARGET}/24" dev eth0' in text
        assert 'if [ "$ETH0_IP_APPLIED" -eq 1 ]; then run_sudo ip addr del "${ETH0_STATIC_IP}/24"' not in text
        # 6) test_eth_basic 不再临时补 eth0 地址（只剩校验后的 ping）
        basic = text[text.index("test_eth_basic()"):text.index("test_eth_dhcp_static()")]
        assert "ETH0_ADDR_ADDED=1" not in basic
        assert "临时补地址再测" not in basic
        assert "apply_eth1_runtime" not in basic
        # 7) IPv4 格式校验函数存在并用于两块目标地址
        assert "is_valid_ipv4()" in text
        assert 'if ! is_valid_ipv4 "$ETH0_TARGET"; then' in main
        assert 'if ! is_valid_ipv4 "$ETH1_IP"; then' in main
        # 8) 失败区分 配置未就绪 vs 连通性失败
        assert "配置未就绪:" in text
        assert 'add_result "以太网连通性" "FAIL" "连通性失败: eth0 ping $target0 失败"' in text
        assert 'add_result "以太网连通性" "FAIL" "连通性失败: eth1 ping $target1 失败"' in text


def test_network_scripts_r1_restore_after_flush_add_fail(tmp_path):
    """R1：eth1 flush 后 add/up 失败，trap 仍能用 ETH1_SAVED_ADDRS 恢复原地址。"""
    se, _ = _scripts()
    start = se.index('ETH1_SAVED_ADDRS=""')
    end = se.index("# 校验 IPv4 地址格式")
    rt_start = se.index("restore_eth1_runtime() {")
    rt_end = se.index("# 校验 IPv4 地址格式")
    fn = se[start:end] + "\n" + se[rt_start:rt_end]
    log = tmp_path / "calls.log"
    bash = f"""
log={log}
ip() {{
  case "$*" in
    "link show eth1") return 0 ;;
    "-4 -o addr show dev eth1 scope global")
      echo "2: eth1    inet 10.0.0.2/24 brd 10.0.0.255 scope global eth1"
      return 0 ;;
  esac
  echo "ip $*" >> "$log"
  return 0
}}
run_sudo() {{
  echo "run_sudo $*" >> "$log"
  case "$*" in
    *"ip addr add 10.0.0.1/24 dev eth1"*) return 1 ;;
  esac
  return 0
}}
log_fail() {{ echo "FAIL:$*" >> "$log"; }}
log_info() {{ :; }}
log_pass() {{ :; }}
print_summary() {{ echo "SUMMARY" >> "$log"; exit 1; }}
add_result() {{ echo "RESULT:$*" >> "$log"; }}
wait_addr() {{ return 0; }}
{fn}
trap 'restore_eth1_runtime' EXIT
ETH1_IP=10.0.0.1
apply_eth1_runtime
"""
    r = subprocess.run(["bash", "-c", bash], capture_output=True, text=True)
    assert r.returncode == 1, r.stderr
    calls = log.read_text(encoding="utf-8")
    # flush 已执行且 ETH1_IP_APPLIED 已置位
    assert "run_sudo ip addr flush dev eth1 scope global" in calls
    # add 失败后 trap 恢复原地址 10.0.0.2
    assert "run_sudo ip addr add 10.0.0.2/24 dev eth1" in calls
    assert "RESULT:网口 IP 配置 FAIL 配置未就绪: eth1 IP 10.0.0.1 设置失败" in calls


def test_network_scripts_r1_applied_flag_set_after_flush():
    """R1 源码断言：ETH1_IP_APPLIED=1 紧跟 flush 之后、在 add/up 之前。"""
    se, sm = _scripts()
    for text in (se, sm):
        fn = text[text.index("apply_eth1_runtime()"):text.index("restore_eth1_runtime()")]
        i_flush = fn.index("ip addr flush dev eth1")
        i_applied = fn.index("ETH1_IP_APPLIED=1")
        i_add = fn.index('ip addr add "${ETH1_IP}/24" dev eth1')
        i_up = fn.index("ip link set eth1 up")
        assert i_flush < i_applied < i_add < i_up


def test_network_scripts_r2_ipv4_validator_strict():
    se, _ = _scripts()
    fn = se[se.index("is_valid_ipv4()"):se.index("same_subnet24()")]
    for ip, ok in (("192.168.150.3", 0), ("10.0.0.1", 0), ("0.0.0.0", 0),
                   ("192.168.1.999", 1), ("192.168.1", 1), ("abc", 1), ("", 1),
                   ("192.168.01.5", 1), ("000.0.0.0", 1), ("1.2.3.4.", 1),
                   (".1.2.3.4", 1), ("1..2.3", 1)):
        r = subprocess.run(["bash", "-c", fn + f'\nis_valid_ipv4 "{ip}"'],
                           capture_output=True)
        assert r.returncode == ok, (ip, r.returncode)


def test_network_scripts_r3_subnet_precheck():
    """R3：eth0/eth1 源与 ping 目标不同 /24 时在配置阶段 FAIL（fail-closed）。"""
    se, sm = _scripts()
    assert se == sm
    for text in (se, sm):
        assert "same_subnet24()" in text
        assert "resolve_eth0_target()" in text
        assert "resolve_eth1_target()" in text
        main = text[text.index("main() {"):]
        assert "ETH0_PEER=\"$(resolve_eth0_target)\"" in main
        assert "ETH1_PEER=\"$(resolve_eth1_target)\"" in main
        assert 'add_result "网口 IP 配置" "FAIL" "配置未就绪: eth1ip ${ETH1_IP} 与 ping 目标 ${ETH1_PEER} 不同网段"' in main
        assert 'add_result "网口 IP 配置" "FAIL" "配置未就绪: eth0 ipaddr ${ETH0_TARGET} 与 ping 目标 ${ETH0_PEER} 不同网段"' in main
        # 预检在 configure_eth0_runtime 之前、test_eth_basic 之前
        i_peer = main.index("ETH1_PEER=\"$(resolve_eth1_target)\"")
        i_eth0 = main.index("configure_eth0_runtime")
        i_basic = main.index("test_eth_basic")
        assert i_peer < i_eth0 < i_basic
        # test_eth_basic 用预检解析的 ETH0_PEER/ETH1_PEER
        basic = text[text.index("test_eth_basic()"):text.index("test_eth_dhcp_static()")]
        assert "ETH0_PEER" in basic and "ETH1_PEER" in basic


def test_network_scripts_r4_r5_r6_cleanup():
    se, sm = _scripts()
    for text in (se, sm):
        # R4: usage --eth0-static-ip 说明为 SD ipaddr 为空时兜底
        assert "仅 SD config.txt ipaddr 为空时使用" in text
        # R4/R6: 无 SD config.txt 不打「使用默认 ping 目标」
        assert "使用默认 ping 目标" not in text
        # R4/R6: configure_eth0_runtime 的 ip link set eth0 up 用 run_sudo
        e0 = text[text.index("configure_eth0_runtime()"):text.index("ping_with_retry()")]
        assert "run_sudo ip link set eth0 up" in e0
        assert "\n    ip link set eth0 up" not in e0
        # R5: usage/注释 eth1 默认 .224（与代码一致）
        assert "192.168.150.223" not in text
        assert "192.168.150.224" in text


def test_network_scripts_runtime_ip_only_no_netplan():
    """最终口径：runtime ip 配置，不用 netplan/networkctl；净死代码清理。"""
    se, sm = _scripts()
    assert se == sm
    for text in (se, sm):
        # 无 netplan/networkctl：整份脚本文本出现次数为 0（含注释/函数/变量/命令）
        low = text.lower()
        assert low.count("netplan") == 0
        assert low.count("networkctl") == 0
        for dead in ("netplan_reload_eth1()", "backup_netplan()", "restore_netplan()",
                     "apply_eth1_netplan()", "netplan set", "netplan generate",
                     "netplan apply", "networkctl reload", "networkctl reconfigure",
                     "NETPLAN_BACKUP", "NETPLAN_CHANGED", "ETH0_IP_APPLIED"):
            assert dead not in text, dead
        # trap 只保留 runtime 恢复（eth1 恢复 + eth0 临时地址删除）
        trap_line = next(l for l in text.splitlines() if l.strip().startswith("trap '"))
        assert "restore_eth1_runtime" in trap_line
        assert "ETH0_ADDR_ADDED" in trap_line
        assert "restore_netplan" not in trap_line
        # eth1 runtime 仍是 flush + add + up + wait
        rt = text[text.index("apply_eth1_runtime()"):text.index("restore_eth1_runtime()")]
        for op in ("ip addr flush dev eth1", "ip addr add", "ip link set eth1 up", "wait_addr eth1"):
            assert op in rt
        # eth0 runtime：补地址 + 校验，不 flush
        e0 = text[text.index("configure_eth0_runtime()"):text.index("ping_with_retry()")]
        assert "ip addr add" in e0 and "wait_addr eth0" in e0
        assert "ip addr flush" not in e0
        # 退出恢复 eth1 原地址
        assert "restore_eth1_runtime()" in text
        assert "run_sudo ip addr add \"$a\" dev eth1" in text


def test_network_scripts_eth1_sd_source_contract():
    """eth1：SD 有 ipaddr+eth1ip 时 ETH0_TARGET/ETH1_IP 都来自 SD；无平台覆盖路径。"""
    se, sm = _scripts()
    for text in (se, sm):
        main = text[text.index("main() {"):]
        assert 'ETH0_TARGET="$SD_IPADDR"' in main
        assert 'ETH1_IP="$(cfg_value eth1ip)"' in text
        assert "PLATFORM_ETH1_IP" not in main
        # 缺 eth1ip 的 else 分支直接 FAIL，不写 ETH1_IP
        i_if = main.index('if [ -n "$ETH1_IP" ]; then')
        i_else = main.index('\n    else\n', i_if)
        i_fi = main.index('\n    fi\n', i_else)
        else_branch = main[i_else:i_fi]
        assert 'ETH1_IP=' not in else_branch
        assert "SD config.txt 未配置 eth1ip" in else_branch


def test_network_scripts_ipv4_validator():
    import subprocess
    se, _ = _scripts()
    fn = se[se.index("is_valid_ipv4()"):se.index("configure_eth0_runtime()")]
    for ip, ok in (("192.168.150.3", 0), ("10.0.0.1", 0), ("192.168.1.999", 1),
                   ("192.168.1", 1), ("abc", 1), ("", 1)):
        r = subprocess.run(["bash", "-c", fn + f'\nis_valid_ipv4 "{ip}"'],
                           capture_output=True)
        assert r.returncode == ok, (ip, r.returncode)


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


def test_config_txt_default_config_writes_empty_eth1ip():
    """DEFAULT_CONFIG 下不写死默认 eth1ip（写 eth1ip= 由现场按工位填写）。"""
    body = startup._config_txt(flow_manager.DEFAULT_CONFIG,
                               "192.168.150.1", "192.168.150.3")
    assert "eth1ip=\n" in body
    assert "eth1ip=192.168.1.15" not in body
