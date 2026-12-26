#!/bin/bash
# 平台以 linaro 执行；pinmux/tty/can 需要 root，自动提权（sudo 密码 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi

# ============================================================================
# SE13 凤凰端子回环检查（当前工装）
#
#   RS232: ttyS4（GPIO2/3 -> UART4），工装短接 TX-RX，写/读回必须一致
#   CAN:   can0 -> CAN/RS485 转换器 -> RS485 A/B 回环 -> 转换器 -> can0
#          使用 loopback off，走真实外部链路；收到自己发的 <0x055> 即通过
#
# 平台仍按 QA_PASS_PHOENIX / QA_FAIL_PHOENIX 判定。
# ============================================================================

TEST_MODULE=PHOENIX
CAN_BITRATE=${CAN_BITRATE:-250000}
SERIAL_BAUD=${SERIAL_BAUD:-115200}
# 单板 UART RS485 自回环默认关闭：半双工收发器发送时关闭接收、无 local echo，
# 单板短接 A/B 实测 RX=0；需双板交叉连接，见 test_rs485.sh。
RS485_SELF_LOOP=${RS485_SELF_LOOP:-0}
PASS_CNT=0
FAIL_CNT=0
SKIP_CNT=0
FAILED_ITEMS=""
CAN_LOG="/tmp/phoenix_can_$$.log"
CAN_STARTED=0
READ_PIDS=""

log_info() { echo "[INFO]  $(date '+%H:%M:%S') $*"; }
log_pass() { echo "[PASS]  $*"; }
log_fail() { echo "[FAIL]  $*"; }
log_skip() { echo "[SKIP]  $*"; }

add_pass() { PASS_CNT=$((PASS_CNT + 1)); }
add_skip() { SKIP_CNT=$((SKIP_CNT + 1)); log_skip "$1"; }
add_fail() {
    FAIL_CNT=$((FAIL_CNT + 1))
    if [ -z "$FAILED_ITEMS" ]; then FAILED_ITEMS="$1"; else FAILED_ITEMS="$FAILED_ITEMS, $1"; fi
    log_fail "$1"
}

cleanup() {
    for pid in $READ_PIDS; do
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    done
    rm -f "$CAN_LOG" /tmp/phoenix_rx_*.bin /tmp/phoenix_tx_*.bin 2>/dev/null || true
    if [ "$CAN_STARTED" = "1" ]; then
        ip link set can0 down 2>/dev/null || true
        ip link set can0 up type can bitrate "$CAN_BITRATE" loopback off 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

# RS232 自回环：写固定 CRLF 字节，读回必须完全一致。
serial_loopback() {
    local name="$1" dev="$2" payload="$3"
    local hint="${4:-回读内容不一致}"
    local tx="/tmp/phoenix_tx_${name}.bin"
    local rx="/tmp/phoenix_rx_${name}.bin"
    local pid=""

    command -v timeout >/dev/null 2>&1 || { add_fail "$name: 缺少 timeout 命令"; return; }
    [ -c "$dev" ] || { add_fail "$name: 设备 $dev 不存在"; return; }

    log_info "=== $name 自回环 ($dev, $SERIAL_BAUD) ==="
    stty -F "$dev" "$SERIAL_BAUD" raw -echo clocal cs8 -cstopb -parenb -crtscts 2>/dev/null || {
        add_fail "$name: stty $dev 失败"
        return
    }

    # 丢弃可能残留的旧字节
    timeout 1 cat "$dev" >/dev/null 2>&1 || true

    printf '%b' "$payload" > "$tx"
    : > "$rx"

    timeout 4 cat "$dev" > "$rx" 2>/dev/null &
    pid=$!
    READ_PIDS="$READ_PIDS $pid"

    sleep 0.5
    printf '%b' "$payload" > "$dev" || {
        add_fail "$name: 写入 $dev 失败"
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        return
    }
    sleep 1.2

    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    READ_PIDS=${READ_PIDS% $pid}

    if cmp -s "$tx" "$rx"; then
        log_pass "$name: 发送/回读一致（$(wc -c < "$tx") 字节）"
        add_pass
    else
        log_info "$name: 期望 $(od -An -tx1 "$tx" | tr -s ' ')"
        log_info "$name: 实际 $(od -An -tx1 "$rx" | tr -s ' ')"
        add_fail "$name: $hint"
    fi
}

# CAN0 -> CAN/RS485 转换器 -> RS485 A/B 回环 -> CAN0
# 必须 loopback off，否则内部回环会掩盖转换器/RS485 链路问题。
can_external_loopback() {
    log_info "=== CAN(转换器+RS485) 回环 (can0, $CAN_BITRATE) ==="
    command -v candump >/dev/null 2>&1 || { add_fail "CAN: 缺少 candump"; return; }
    command -v cansend >/dev/null 2>&1 || { add_fail "CAN: 缺少 cansend"; return; }
    ip link show can0 >/dev/null 2>&1 || { add_fail "CAN: can0 不存在"; return; }

    ip link set can0 down 2>/dev/null || true
    ip link set can0 up type can bitrate "$CAN_BITRATE" loopback off 2>/dev/null || {
        add_fail "CAN: 设置 loopback off 失败"
        return
    }
    CAN_STARTED=1

    : > "$CAN_LOG"
    # 用 -s KILL + wait 让 timeout 结束 candump，保证 stdout 已经 flush；
    # 不能提前 kill，否则 CAN 帧可能还在用户态缓冲里。
    stdbuf -oL timeout -s KILL 6 candump can0 > "$CAN_LOG" 2>/dev/null &
    local pid=$!
    READ_PIDS="$READ_PIDS $pid"

    # 等 candump 打开 can0 并打印 interface 行
    local ready=0
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        [ -s "$CAN_LOG" ] && { ready=1; break; }
        sleep 0.1
    done
    [ "$ready" = "1" ] || sleep 0.4

    # 转换器/RS485 往返可能比纯内部 loopback 慢，重复发几帧提高稳定性
    local sent=0
    for _ in 1 2 3; do
        if cansend can0 -i 0x55 0x12 0x23 0x34 2>/dev/null; then
            sent=1
        fi
        sleep 0.3
    done
    if [ "$sent" = "0" ]; then
        add_fail "CAN: cansend 失败"
        wait "$pid" 2>/dev/null || true
        READ_PIDS=${READ_PIDS% $pid}
        return
    fi
    sleep 4
    wait "$pid" 2>/dev/null || true
    READ_PIDS=${READ_PIDS% $pid}

    if grep -q "<0x055>" "$CAN_LOG" 2>/dev/null; then
        local n
        n=$(grep -c "<0x055>" "$CAN_LOG" 2>/dev/null || echo 0)
        log_pass "CAN: 经转换器+RS485 回环收到 <0x055>（$n 帧）"
        add_pass
    else
        log_info "CAN: 未收到回环帧，candump 输出："
        cat "$CAN_LOG" 2>/dev/null || true
        add_fail "CAN: 未收到回环帧（检查 CAN/RS485 转换器供电、A/B 接线、250k 波特率）"
    fi

    # 立即恢复 loopback off，避免影响后续用例
    ip link set can0 down 2>/dev/null || true
    ip link set can0 up type can bitrate "$CAN_BITRATE" loopback off 2>/dev/null || true
    CAN_STARTED=0
}

date
log_info "SE13 凤凰端子回环开始：RS232 自回环 + CAN/RS485 转换器回环"

# RS232: GPIO2/3 -> UART4 -> ttyS4，工装短接 TX/RX
cvi_pinmux -w GPIO2/UART4_TX >/dev/null 2>&1
cvi_pinmux -w GPIO3/UART4_RX >/dev/null 2>&1
serial_loopback "RS232" /dev/ttyS4 'RS232_LOOP\r\n' \
    "回读内容不一致（检查工装 RS232 TX/RX 是否短接）"

# 单板 UART RS485 自回环：默认 SKIP；换支持 local echo 的收发器后再开
if [ "$RS485_SELF_LOOP" = "1" ]; then
    cvi_pinmux -w UART2_TX/UART2_TX >/dev/null 2>&1
    cvi_pinmux -w UART2_RX/UART2_RX >/dev/null 2>&1
    serial_loopback "RS485" /dev/ttyS2 'RS485_LOOP\r\n' \
        "回读内容不一致（检查 RS485 A/B 短接及收发器 echo）"
else
    add_skip "RS485: 板端 ttyS2 未覆盖（单板无 local echo，仅测到 CAN/RS485 转换器侧；需双板交叉连接，见 test_rs485.sh）"
fi

# CAN0 经外部转换器 -> RS485 回环 -> CAN0
can_external_loopback

echo "=============================================="
echo "  PASS: $PASS_CNT  FAIL: $FAIL_CNT  SKIP: $SKIP_CNT"
if [ "$FAIL_CNT" -gt 0 ]; then
    echo "  失败项: $FAILED_ITEMS"
    echo "=============================================="
    echo "QA_FAIL_PHOENIX"
    exit 1
fi
echo "=============================================="
date
echo "QA_PASS_PHOENIX"
exit 0
