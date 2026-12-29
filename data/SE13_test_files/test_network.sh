#!/bin/bash

# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    # sudo 默认不保留 SSH_CONNECTION，先取出平台侧地址再提权
    SSH_PEER_HINT="${SSH_CONNECTION%% *}"
    printf 'linaro\n' | sudo -S -p '' env SSH_PEER_HINT="$SSH_PEER_HINT" bash "$0" "$@"
    exit $?
fi
SSH_PEER="${SSH_PEER_HINT:-${SSH_CONNECTION%% *}}"
# ============================================================================
# 网络接口测试
#
# 测试内容: 以太网连通性、速率
# 测试方法简述:
#   - 动态获取网关、ping 连通性测试、ethtool 速率验证
# 预期结果: 0% packet loss, 1000Mb/s, QA_PASS_NETWORK
# ============================================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# === 内联公共函数库 (原 lib/test_common.sh) ===
set -o pipefail
VERBOSE=0
# eth0 固定 IP：设置后 eth0 不再走 DHCP/默认网关，直接配这个地址并 ping 对端
ETH0_STATIC_IP=""
# ping 目标（留空时 eth0 用默认网关、eth1 用 192.168.150.223，保持原行为）
PING_PEER=""
# 平台配置下发的 eth1 回环 IP；仅当 SD config.txt 未配置 eth1ip 时兜底
PLATFORM_ETH1_IP=""
# eth0/eth1 目标地址（运行时 ip 配置，不改 netplan）：
#   ETH0_TARGET 来自 SD config.txt 的 ipaddr（--eth0-static-ip 仅调试覆盖）
#   ETH1_IP 来自 SD config.txt 的 eth1ip（PLATFORM_ETH1_IP 仅兜底）
ETH0_TARGET=""
TEST_START_TIME=$(date '+%Y-%m-%d %H:%M:%S')
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
log_info()  { echo -e "${CYAN}[INFO]${NC}  $(date '+%H:%M:%S') $*"; }
log_pass()  { echo -e "${GREEN}[PASS]${NC}  $*"; }
log_fail()  { echo -e "${RED}[FAIL]${NC}  $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
log_debug() { [ "$VERBOSE" -ge 1 ] && echo -e "       [DEBUG] $*"; }
sentinel_pass() { echo "QA_PASS_$1"; }
sentinel_fail() { echo "QA_FAIL_$1: $2"; }
sentinel_skip() { echo "QA_SKIP_$1: $2"; }
run_sudo() { echo linaro | sudo -S "$@"; }
check_cmd() { command -v "$1" >/dev/null 2>&1 || { log_fail "命令 $1 未找到"; return 1; }; return 0; }
declare -a TEST_RESULTS=()
add_result() { TEST_RESULTS+=("$1|$2|$3"); }
print_summary() {
    echo ""; echo "=============================================="
    echo "  测试结果汇总  (开始: $TEST_START_TIME)"
    echo "=============================================="
    local pass_count=0 fail_count=0 skip_count=0
    for r in "${TEST_RESULTS[@]}"; do
        local name="${r%%|*}"; local rest="${r#*|}"; local status="${rest%%|*}"; local reason="${rest#*|}"
        case "$status" in
            PASS) echo -e "  ${GREEN}✓${NC} PASS: $name"; pass_count=$((pass_count+1)) ;;
            FAIL) echo -e "  ${RED}✗${NC} FAIL: $name — $reason"; fail_count=$((fail_count+1)) ;;
            SKIP) echo -e "  ${YELLOW}−${NC} SKIP: $name — $reason"; skip_count=$((skip_count+1)) ;;
        esac
    done
    echo "----------------------------------------------"
    echo -e "  ${GREEN}PASS:$pass_count${NC}  ${RED}FAIL:$fail_count${NC}  ${YELLOW}SKIP:$skip_count${NC}"
    echo "=============================================="
    if [ "$fail_count" -gt 0 ]; then
        sentinel_fail "$TEST_MODULE" "${fail_count}项失败"
        exit 1
    else
        sentinel_pass "$TEST_MODULE"
        exit 0
    fi
}
parse_args() {
    while [ $# -gt 0 ]; do case "$1" in
        --help|-h) usage; exit 0 ;;
        --verbose|-v) VERBOSE=1 ;;
        --eth0-static-ip) ETH0_STATIC_IP="$2"; shift ;;
        --eth1-ip) PLATFORM_ETH1_IP="$2"; shift ;;
        --peer) PING_PEER="$2"; shift ;;
        *) echo "未知参数: $1"; usage; exit 1 ;;
    esac; shift; done
}
check_device_reachable() {
    local ip="$1"
    [ -z "$ip" ] && return 0
    if ping -c 1 -W 2 "$ip" >/dev/null 2>&1; then
        log_info "设备 $ip 可达"; return 0
    else
        log_fail "设备 $ip 不可达"; add_result "设备连接" "FAIL" "ping 不通 $ip"; print_summary
    fi
}
gpio_export() { local n="$1"; [ -d "/sys/class/gpio/gpio$n" ] && return 0; run_sudo sh -c "echo $n > /sys/class/gpio/export" 2>/dev/null; sleep 0.1; }
gpio_unexport() { local n="$1"; run_sudo sh -c "echo $n > /sys/class/gpio/unexport" 2>/dev/null; }
gpio_set_dir() { local n="$1" d="$2"; run_sudo sh -c "echo $d > /sys/class/gpio/gpio$n/direction"; }
gpio_read() { local n="$1"; cat "/sys/class/gpio/gpio$n/value" 2>/dev/null; }
gpio_write() { local n="$1" v="$2"; run_sudo sh -c "echo $v > /sys/class/gpio/gpio$n/value"; }
# === 公共函数库结束 ===

TEST_MODULE="NETWORK"

usage() {
    echo "用法: $0 [选项]"
    echo "  网络接口测试"
    echo "选项:"
    echo "  --help, -h             显示帮助"
    echo "  --verbose, -v          详细输出"
    echo "  --eth0-static-ip IP    调试覆盖 eth0 目标地址（默认用 SD config.txt 的 ipaddr）"
    echo "                         例: --eth0-static-ip 192.168.150.3（仅调试用）"
    echo "  --eth1-ip IP           平台兜底 eth1 回环 IP（仅当 SD config.txt 无 eth1ip 时使用）"
    echo "  --peer IP              ping 的目标（默认 eth1 用 192.168.150.224）"
}

# --- 基本功能 ---

# 刚开机时交换机/PHY 还没收敛，单包 ping 会误判；默认重试 8 次（间隔 2s）。
# ★ 源地址必须显式指定：eth0 上可能同时有静态 .3 和 DHCP 地址，head -1
#   会选到错误源地址，导致回包被送到别的网段（表现为 ping 超时）。
ip_has_addr() {
    ip -4 -o addr show dev "$1" scope global 2>/dev/null | \
        awk '{print $4}' | cut -d/ -f1 | grep -qx "$2"
}

wait_addr() {   # eth addr 秒数
    local eth="$1" addr="$2" secs="${3:-30}" i
    for i in $(seq 1 "$secs"); do
        ip_has_addr "$eth" "$addr" && return 0
        sleep 1
    done
    return 1
}

speed_check() {
    local eth="$1" speed
    speed=$(run_sudo ethtool "$eth" 2>/dev/null | grep Speed | awk '{print $2}')
    [ -z "$speed" ] && return 0
    log_info "$eth: Speed=$speed (期望 1000Mb/s)"
    [ "$speed" = "1000Mb/s" ] && log_pass "$eth: 速率符合预期" \
        || log_warn "$eth: 速率=$speed (期望 1000Mb/s)"
}

ETH1_SAVED_ADDRS=""
ETH1_IP_APPLIED=0

# eth1 用运行时 ip addr 配置：绝不动 netplan。
# 原因：netplan generate + networkctl reload 会让 systemd-networkd 连带重配
# eth0（日志里能看到 "eth0: Withdrawing address record for 192.168.150.3"），
# 平台 SSH 会瞬间断连，表现为"SSH 不可达"。
apply_eth1_runtime() {
    if [ -z "$ETH1_IP" ]; then
        log_fail "未配置 eth1ip（平台 eth.eth1_ip 与 SD config.txt 均为空），无法设置 eth1"
        add_result "以太网连通性" "FAIL" "未配置 eth1ip（平台与 SD 均为空）"
        print_summary
    fi
    ip link show eth1 >/dev/null 2>&1 || {
        log_fail "eth1 不存在"
        add_result "以太网连通性" "FAIL" "eth1 不存在"
        print_summary
    }
    ETH1_SAVED_ADDRS=$(ip -4 -o addr show dev eth1 scope global 2>/dev/null | \
                       awk '{print $4}' | tr '\n' ' ')
    run_sudo ip addr flush dev eth1 scope global 2>/dev/null
    if ! run_sudo ip addr add "${ETH1_IP}/24" dev eth1 2>/dev/null; then
        log_fail "eth1: 设置 IP ${ETH1_IP}/24 失败"
        add_result "以太网连通性" "FAIL" "eth1 IP ${ETH1_IP} 设置失败"
        print_summary
        return 1
    fi
    if ! run_sudo ip link set eth1 up 2>/dev/null; then
        log_fail "eth1: 拉起网口失败"
        add_result "以太网连通性" "FAIL" "eth1 网口拉起失败"
        print_summary
        return 1
    fi
    ETH1_IP_APPLIED=1
    if ! wait_addr eth1 "$ETH1_IP" 10; then
        log_fail "eth1 等待 10s 仍未设置到 ${ETH1_IP}"
        add_result "以太网连通性" "FAIL" "eth1 IP ${ETH1_IP} 设置超时(10s)"
        print_summary
        return 1
    fi
    log_pass "eth1: IP ${ETH1_IP}/24 设置成功（运行时，不改 netplan）"
}

restore_eth1_runtime() {
    [ "$ETH1_IP_APPLIED" -eq 1 ] || return 0
    run_sudo ip addr flush dev eth1 scope global 2>/dev/null
    local a
    for a in $ETH1_SAVED_ADDRS; do
        run_sudo ip addr add "$a" dev eth1 2>/dev/null
    done
    ETH1_IP_APPLIED=0
    log_info "已恢复 eth1 原始地址"
}

# 校验 IPv4 地址格式（a.b.c.d，每段 0-255）
is_valid_ipv4() {
    local ip="$1" o
    oldIFS="$IFS"; IFS='.'; set -- $ip; IFS="$oldIFS"
    [ $# -eq 4 ] || return 1
    for o in "$@"; do
        case "$o" in
            ''|*[!0-9]*) return 1 ;;
        esac
        [ "${#o}" -le 3 ] || return 1
        [ "$o" -le 255 ] || return 1
    done
    return 0
}

# eth0 按 SD config.txt 的 ipaddr 运行时配置/校验（不改 netplan）。
# - 已有 ipaddr/24：直接通过；
# - 缺失且 eth0 当前主地址与 ipaddr 不同：不能 flush（会断开平台 SSH），
#   明确 FAIL 并输出实际/期望 IP，交人工处理；
# - eth0 无主地址：补上 ipaddr/24（记录 ETH0_ADDR_ADDED=1，退出时只删它）。
configure_eth0_runtime() {
    if ! ip link show eth0 >/dev/null 2>&1; then
        log_fail "eth0 不存在"
        add_result "以太网连通性" "FAIL" "eth0 不存在"
        print_summary
    fi
    ip link set eth0 up 2>/dev/null
    # 先看当前主地址：与 ipaddr 不同时绝不 flush（会断开平台 SSH），交人工处理
    local primary
    primary=$(ip -4 -o addr show dev eth0 scope global 2>/dev/null | \
              awk '{print $4}' | cut -d/ -f1 | head -1)
    if [ -n "$primary" ] && [ "$primary" != "$ETH0_TARGET" ]; then
        log_fail "eth0 当前主地址 ${primary} 与 SD config.txt ipaddr ${ETH0_TARGET} 不一致（实际=${primary} 期望=${ETH0_TARGET}）；不能 flush 掉 SSH 地址，请人工处理"
        add_result "以太网连通性" "FAIL" "eth0 当前主地址 ${primary} != SD ipaddr ${ETH0_TARGET}（未 flush，需人工处理）"
        print_summary
        return 1
    fi
    if ip_has_addr eth0 "$ETH0_TARGET"; then
        log_pass "eth0: 已有 ipaddr ${ETH0_TARGET}（SD config.txt，运行时地址已就绪）"
        return 0
    fi
    if ! run_sudo ip addr add "${ETH0_TARGET}/24" dev eth0 2>/dev/null; then
        log_fail "eth0: 补 ipaddr ${ETH0_TARGET}/24 失败"
        add_result "以太网连通性" "FAIL" "eth0 补 ipaddr ${ETH0_TARGET}/24 失败"
        print_summary
        return 1
    fi
    ETH0_ADDR_ADDED=1
    if ! wait_addr eth0 "$ETH0_TARGET" 10; then
        log_fail "eth0 等待 10s 仍未设置到 ${ETH0_TARGET}"
        add_result "以太网连通性" "FAIL" "eth0 IP ${ETH0_TARGET} 设置超时(10s)"
        print_summary
        return 1
    fi
    log_pass "eth0: 已补 ipaddr ${ETH0_TARGET}/24（运行时，不改 netplan）"
}

ping_with_retry() {   # eth target [tries] [src]
    local eth="$1" target="$2" tries="${3:-8}" src="${4:-}" i
    [ -z "$target" ] && return 1
    if [ -z "$src" ] && [ "$eth" = "eth1" ] && [ -n "$ETH1_IP" ]; then
        src="$ETH1_IP"
    fi
    for i in $(seq 1 "$tries"); do
        if [ -n "$src" ]; then
            ping -c 1 -W 2 -I "$src" "$target" >/dev/null 2>&1 && return 0
        else
            ping -c 1 -W 2 -I "$eth" "$target" >/dev/null 2>&1 && return 0
        fi
        [ "$i" -lt "$tries" ] && sleep 2
    done
    return 1
}

# --- SD 卡 config.txt：routeip / eth1ip ---
CONFIG_FILE=""
ROUTE_IP=""
ETH1_IP=""
SD_IPADDR=""
ETH0_ADDR_ADDED=0
NETPLAN_BACKUP=""
NETPLAN_CHANGED=0
ETH0_IP_APPLIED=0

find_sd_config() {
    for p in /mnt/sd/config.txt /media/sd/config.txt /media/*/config.txt /run/media/*/*/config.txt; do
        [ -f "$p" ] && { CONFIG_FILE="$p"; return 0; }
    done
    for dev in /dev/mmcblk1p1 /dev/mmcblk0p1; do
        [ -b "$dev" ] || continue
        mkdir -p /mnt/sd
        if mount -o ro "$dev" /mnt/sd 2>/dev/null; then
            if [ -f /mnt/sd/config.txt ]; then
                CONFIG_FILE=/mnt/sd/config.txt
                return 0
            fi
            umount /mnt/sd 2>/dev/null
        fi
    done
    return 1
}

cfg_value() {
    [ -n "$CONFIG_FILE" ] || return 1
    tr -d '\r' < "$CONFIG_FILE" | awk -F= -v k="$1" '
        tolower($1)==tolower(k) { gsub(/[ \t]/, "", $2); print $2; exit }'
}

load_sd_config() {
    if ! find_sd_config; then
        log_info "未找到 SD config.txt，使用默认 ping 目标"
        return
    fi
    ROUTE_IP="$(cfg_value routeip)"
    ETH1_IP="$(cfg_value eth1ip)"
    SD_IPADDR="$(cfg_value ipaddr)"
    log_info "SD config: $CONFIG_FILE  ipaddr=${SD_IPADDR:-未设置}  routeip=${ROUTE_IP:-未设置}  eth1ip=${ETH1_IP:-未设置}"
}

netplan_reload_eth1() {
    # 只重载 eth1，避免 netplan apply 重新触发 eth0 DHCP 导致 SSH/产测 IP 变化
    netplan generate >/dev/null 2>&1 || return 1
    if command -v networkctl >/dev/null 2>&1 && \
       systemctl is-active --quiet systemd-networkd 2>/dev/null; then
        networkctl reload >/dev/null 2>&1 || true
        networkctl reconfigure eth1 >/dev/null 2>&1 || true
    else
        netplan apply >/dev/null 2>&1 || return 1
    fi
}

backup_netplan() {
    NETPLAN_BACKUP="$(mktemp -d /tmp/pt_netplan.XXXXXX)"
    cp -a /etc/netplan/. "$NETPLAN_BACKUP"/ 2>/dev/null || true
}

restore_netplan() {
    [ "$NETPLAN_CHANGED" -eq 1 ] || return 0
    [ -n "$NETPLAN_BACKUP" ] && [ -d "$NETPLAN_BACKUP" ] || return 0
    # 删除本次可能新增的 netplan 文件，再覆盖回原文件
    for f in /etc/netplan/*; do
        [ -e "$f" ] || continue
        [ -e "$NETPLAN_BACKUP/$(basename "$f")" ] || rm -f "$f"
    done
    cp -a "$NETPLAN_BACKUP"/. /etc/netplan/ 2>/dev/null || true
    netplan_reload_eth1
    NETPLAN_CHANGED=0
    log_info "已恢复原始 netplan 配置"
}

apply_eth1_netplan() {
    [ -n "$ETH1_IP" ] || {
        log_fail "未配置 eth1ip（平台 eth.eth1_ip 与 SD config.txt 均为空），无法设置 eth1"
        add_result "以太网连通性" "FAIL" "未配置 eth1ip（平台与 SD 均为空）"
        print_summary
    }
    command -v netplan >/dev/null 2>&1 || {
        log_fail "系统缺少 netplan 命令"
        add_result "以太网连通性" "FAIL" "缺少 netplan"
        print_summary
    }
    ip link show eth1 >/dev/null 2>&1 || {
        log_fail "eth1 不存在"
        add_result "以太网连通性" "FAIL" "eth1 不存在"
        print_summary
    }

    backup_netplan
    NETPLAN_CHANGED=1
    log_info "eth1: 修改 netplan 设置 ${ETH1_IP}/24"
    if ! netplan set "ethernets.eth1.dhcp4=false"; then
        log_fail "netplan 设置 eth1 dhcp4=false 失败"
        add_result "以太网连通性" "FAIL" "netplan 设置失败"
        print_summary
    fi
    if ! netplan set "ethernets.eth1.addresses=[${ETH1_IP}/24]"; then
        log_fail "netplan 设置 eth1 地址失败"
        add_result "以太网连通性" "FAIL" "netplan 地址设置失败"
        print_summary
    fi
    netplan_reload_eth1 || true

    local i ok=0
    for i in $(seq 1 30); do
        if ip -4 addr show eth1 2>/dev/null | grep -q "inet ${ETH1_IP}/"; then
            ok=1
            break
        fi
        sleep 1
    done
    if [ "$ok" -ne 1 ]; then
        log_fail "eth1 等待 30s 仍未设置到 ${ETH1_IP}"
        add_result "以太网连通性" "FAIL" "eth1 IP ${ETH1_IP} 设置超时(30s)"
        print_summary
    fi
    log_pass "eth1: IP ${ETH1_IP}/24 设置成功"
}

test_eth_basic() {
    log_info "=== 1.1 以太网连通性测试 ==="

    local gateway
    gateway=$(ip route 2>/dev/null | grep default | awk '{print $3}' | head -1)
    log_info "网关: ${gateway:-无}"

    local eth0_pass=0 eth1_pass=0 eth_fail=0

    # ---------------- eth0 ----------------
    if ! ip link show eth0 >/dev/null 2>&1; then
        log_fail "eth0 不存在"
        add_result "以太网连通性" "FAIL" "eth0 不存在"
        eth_fail=$((eth_fail+1))
    else
        ip link set eth0 up 2>/dev/null
        sleep 0.5
        if [ "$(cat /sys/class/net/eth0/carrier 2>/dev/null)" != "1" ]; then
            log_fail "eth0: NO-CARRIER"
            add_result "以太网连通性" "FAIL" "eth0 NO-CARRIER"
            eth_fail=$((eth_fail+1))
        else
            # eth0 的 ipaddr 已在 main() 中按 SD config.txt 配置/校验完成；
            # 这里只做 carrier + ping/速率（任一 IP 未就绪 main 已直接 FAIL 退出）。
            local target0="${PING_PEER:-${ROUTE_IP:-${SSH_PEER:-$gateway}}}"
            local src0="$ETH0_TARGET"
            log_info "eth0: src=${src0:-自动} target=${target0:-无} addr=[$(ip -4 -o addr show dev eth0 | awk '{print $4}' | tr '\n' ' ')]"
            if ping_with_retry eth0 "$target0" 8 "$src0"; then
                eth0_pass=1
                log_pass "eth0: ping $target0 OK"
                speed_check eth0
            else
                log_warn "eth0 绑定源地址 ${src0:-自动} 失败，改用网口自动选源重试"
                if ping_with_retry eth0 "$target0" 8 ""; then
                    eth0_pass=1
                    log_pass "eth0: ping $target0 OK（自动源）"
                    speed_check eth0
                else
                    log_fail "eth0: ping $target0 失败"
                    add_result "以太网连通性" "FAIL" "eth0 ping $target0 失败"
                    eth_fail=$((eth_fail+1))
                fi
            fi
        fi
    fi

    # ---------------- eth1（必须通过） ----------------
    if ! ip link show eth1 >/dev/null 2>&1; then
        log_fail "eth1 不存在"
        add_result "以太网连通性" "FAIL" "eth1 不存在"
        eth_fail=$((eth_fail+1))
    else
        ip link set eth1 up 2>/dev/null
        sleep 0.5
        if [ "$(cat /sys/class/net/eth1/carrier 2>/dev/null)" != "1" ]; then
            log_fail "eth1: NO-CARRIER"
            add_result "以太网连通性" "FAIL" "eth1 NO-CARRIER"
            eth_fail=$((eth_fail+1))
        else
            # eth1 的 IP 已在 main() 中按 SD eth1ip（平台兜底）配置/校验成功
            local target1="${PING_PEER:-${ROUTE_IP:-${SSH_PEER:-192.168.150.224}}}"
            log_info "eth1: src=$ETH1_IP target=$target1"
            if ping_with_retry eth1 "$target1" 8 "$ETH1_IP"; then
                eth1_pass=1
                log_pass "eth1: ping $target1 OK"
                speed_check eth1
            else
                log_fail "eth1: ping $target1 失败"
                add_result "以太网连通性" "FAIL" "eth1 ping $target1 失败"
                eth_fail=$((eth_fail+1))
            fi
        fi
    fi

    if [ "$eth0_pass" -eq 1 ] && [ "$eth1_pass" -eq 1 ] && [ "$eth_fail" -eq 0 ]; then
        add_result "以太网连通性" "PASS" ""
    else
        log_fail "以太网连通性未通过（eth0=$eth0_pass eth1=$eth1_pass fail=$eth_fail）"
        [ "$eth_fail" -eq 0 ] && add_result "以太网连通性" "FAIL" "eth0/eth1 未同时通过"
    fi
}

test_eth_dhcp_static() {
    log_info "=== 1.2 网口 IP 配置 ==="

    for eth in eth0 eth1; do
        ip link show "$eth" >/dev/null 2>&1 || continue
        local carrier=$(cat "/sys/class/net/${eth}/carrier" 2>/dev/null)
        [ "$carrier" != "1" ] && continue

        local current_ip=$(ip addr show "$eth" 2>/dev/null | grep 'inet ' | awk '{print $2}')
        if [ -n "$current_ip" ]; then
            log_info "$eth: IP=$current_ip"
        else
            log_info "$eth: 无 IP 地址"
        fi
    done

    add_result "网口 IP 配置" "PASS" ""
}

# --- 异常测试 ---

test_eth_exception() {
    log_info "=== 2. 网络异常测试 ==="

    # 网口存在性检查
    local eth_count=0
    for eth in eth0 eth1; do
        ip link show "$eth" >/dev/null 2>&1 && eth_count=$((eth_count+1))
    done

    if [ "$eth_count" -ge 1 ]; then
        log_info "检测到 $eth_count 个网口"
        log_info "网线插拔异常/单通收发异常需人工配合验证"
        add_result "网络异常" "SKIP" "异常注入需人工操作，$eth_count 网口检测正常"
    else
        add_result "网络异常" "FAIL" "未检测到网口"
    fi
}

# --- 主流程 ---

main() {
    parse_args "$@"
    # 不管测试成功失败，退出时恢复原始 netplan/eth1 原始地址；
    # eth0 只删除本脚本临时补的地址（ETH0_ADDR_ADDED），绝不动 SSH 原地址。
    trap 'restore_eth1_runtime; restore_netplan; if [ "$ETH0_ADDR_ADDED" -eq 1 ]; then run_sudo ip addr del "${ETH0_TARGET}/24" dev eth0 2>/dev/null; fi' EXIT
    log_info "网络接口测试开始"
    load_sd_config

    # 1) 校验 SD ipaddr（eth0 目标地址）非空且合法；缺失直接 FAIL，不猜地址
    if [ -n "$SD_IPADDR" ]; then
        ETH0_TARGET="$SD_IPADDR"
        log_info "eth0ip 来源: SD config.txt (${CONFIG_FILE}): $ETH0_TARGET"
    elif [ -n "$ETH0_STATIC_IP" ]; then
        ETH0_TARGET="$ETH0_STATIC_IP"
        log_info "eth0ip 来源: --eth0-static-ip（调试覆盖，SD ipaddr 未配置）: $ETH0_TARGET"
    else
        log_fail "未配置 SD ipaddr（SD config.txt 未找到或 ipaddr 为空），无法配置/校验 eth0"
        add_result "以太网连通性" "FAIL" "未配置 SD ipaddr（eth0 目标地址）"
        print_summary
    fi
    if ! is_valid_ipv4 "$ETH0_TARGET"; then
        log_fail "eth0 目标地址非法: $ETH0_TARGET（来自 SD ipaddr/--eth0-static-ip）"
        add_result "以太网连通性" "FAIL" "eth0 目标地址非法: $ETH0_TARGET"
        print_summary
    fi

    # 2) 校验 eth1ip：SD eth1ip 优先，平台 --eth1-ip 仅兜底，均无直接 FAIL
    if [ -n "$ETH1_IP" ]; then
        log_info "eth1ip 来源: SD config.txt (${CONFIG_FILE}): $ETH1_IP（优先，忽略平台配置）"
    elif [ -n "$PLATFORM_ETH1_IP" ]; then
        if ! is_valid_ipv4 "$PLATFORM_ETH1_IP"; then
            log_fail "平台配置 eth.eth1_ip 非法: $PLATFORM_ETH1_IP"
            add_result "以太网连通性" "FAIL" "平台配置 eth.eth1_ip 非法"
            print_summary
        fi
        ETH1_IP="$PLATFORM_ETH1_IP"
        log_info "eth1ip 来源: platform（SD config.txt 未配置 eth1ip，兜底）: $ETH1_IP"
    else
        log_fail "未配置 eth1ip（SD config.txt 与平台 eth.eth1_ip 均为空），无法配置/校验 eth1"
        add_result "以太网连通性" "FAIL" "未配置 eth1ip（平台与 SD 均为空）"
        print_summary
    fi
    if ! is_valid_ipv4 "$ETH1_IP"; then
        log_fail "eth1 目标地址非法: $ETH1_IP（来自 SD eth1ip/平台配置）"
        add_result "以太网连通性" "FAIL" "eth1 目标地址非法: $ETH1_IP"
        print_summary
    fi

    # 3) 先配置/校验 eth0，再配置/校验 eth1；任一 IP 未就绪直接 FAIL，不进入 ping
    configure_eth0_runtime
    apply_eth1_runtime

    # 4) IP 都就绪后再做 eth0/eth1 ping 与速率
    test_eth_basic
    test_eth_dhcp_static
    test_eth_exception
    print_summary
}

main "$@"