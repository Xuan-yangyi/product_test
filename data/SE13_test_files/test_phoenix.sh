#!/bin/bash
# 平台以 linaro 执行；pinmux/tty/can 需要 root，自动提权（sudo 密码 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi

# ============================================================================
# SE13 CAN / RS232 / RS485 独立回环检查
#
# 不再经过凤凰端子 232/485<->CAN 转接器，改为三项独立自回环：
#   RS232: ttyS4（GPIO2/3 -> UART4），工装短接 TX-RX
#   RS485: ttyS2（UART2），工装短接 485 A/B
#   CAN:   can0 内部 loopback，无需外部接线
#
# 平台仍按 QA_PASS_PHOENIX / QA_FAIL_PHOENIX 判定。
# ============================================================================

TEST_MODULE=PHOENIX
CAN_BITRATE=${CAN_BITRATE:-250000}
SERIAL_BAUD=${SERIAL_BAUD:-115200}
PASS_CNT=0
FAIL_CNT=0
FAILED_ITEMS=""
CAN_LOG="/tmp/phoenix_can_$$.log"
CAN_STARTED=0
READ_PIDS=""

log_info() { echo "[INFO]  $(date '+%H:%M:%S') $*"; }
log_pass() { echo "[PASS]  $*"; }
log_fail() { echo "[FAIL]  $*"; }

add_pass() { PASS_CNT=$((PASS_CNT + 1)); }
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

# 串口自回环：写固定字节，读回必须完全一致。
# 读线程用 timeout cat，避免阻塞；每次先 drain 掉旧数据。
serial_rx_count() {
    grep '^2:' /proc/tty/driver/serial 2>/dev/null | \
        awk -F '[: ,]' '{ print $12; exit }'
}

serial_loopback() {
    local name="$1" dev="$2" payload="$3"
    local tx="/tmp/phoenix_tx_${name}.bin"
    local rx="/tmp/phoenix_rx_${name}.bin"
    local pid=""
    local rx_before=""
    [ "$name" = "RS485" ] && rx_before=$(serial_rx_count)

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
        if [ "$name" = "RS485" ]; then
            local rx_after delta
            rx_after=$(serial_rx_count)
            delta="?"
            if [ -n "$rx_before" ] && [ -n "$rx_after" ]; then
                delta=$((rx_after - rx_before))
            fi
            log_info "RS485: /proc/tty/driver/serial ttyS2 RX before=$rx_before after=$rx_after delta=$delta"
            log_info "RS485: 若 delta=0，请确认工装已短接 RS485 A/B，且 485 收发器供电/方向控制正常"
        fi
        add_fail "$name: 回读内容不一致"
    fi
}

can_loopback() {
    log_info "=== CAN 内部 loopback (can0, $CAN_BITRATE) ==="
    command -v candump >/dev/null 2>&1 || { add_fail "CAN: 缺少 candump"; return; }
    command -v cansend >/dev/null 2>&1 || { add_fail "CAN: 缺少 cansend"; return; }
    ip link show can0 >/dev/null 2>&1 || { add_fail "CAN: can0 不存在"; return; }

    ip link set can0 down 2>/dev/null || true
    ip link set can0 up type can bitrate "$CAN_BITRATE" loopback on 2>/dev/null || {
        add_fail "CAN: 设置 loopback on 失败"
        return
    }
    CAN_STARTED=1

    : > "$CAN_LOG"
    # Let timeout kill candump and wait for it to exit, so its final output is
    # flushed.  Killing the timeout wrapper early can leave candump running
    # and make the log empty even though the loopback frame was received.
    stdbuf -oL timeout -s KILL 4 candump can0 > "$CAN_LOG" 2>/dev/null &
    local pid=$!
    READ_PIDS="$READ_PIDS $pid"
    # Wait until candump has opened can0 and printed its interface line.
    local ready=0
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        [ -s "$CAN_LOG" ] && { ready=1; break; }
        sleep 0.1
    done
    [ "$ready" = "1" ] || sleep 0.4

    # Send a few times: loopback is occasionally lost if the first frame is
    # queued before candump finishes binding.  Any frame is enough.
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
    sleep 2.5
    wait "$pid" 2>/dev/null || true
    READ_PIDS=${READ_PIDS% $pid}

    if grep -q "<0x055>" "$CAN_LOG" 2>/dev/null; then
        log_pass "CAN: 收到自己发送的 <0x055> 帧"
        add_pass
    else
        log_info "CAN: 未收到回环帧，candump 输出："
        cat "$CAN_LOG" 2>/dev/null || true
        add_fail "CAN: 未收到 loopback 帧"
    fi
    # 立即恢复 loopback off，避免影响后续用例
    ip link set can0 down 2>/dev/null || true
    ip link set can0 up type can bitrate "$CAN_BITRATE" loopback off 2>/dev/null || true
    CAN_STARTED=0
}

# 串口测试需要输入侧先就绪，避免把旧数据当成本次回读
date
log_info "SE13 CAN/RS232/RS485 独立回环开始"

# RS485: UART2 -> ttyS2
cvi_pinmux -w UART2_TX/UART2_TX >/dev/null 2>&1
cvi_pinmux -w UART2_RX/UART2_RX >/dev/null 2>&1
serial_loopback "RS485" /dev/ttyS2 'RS485_LOOP\r\n'

# RS232: GPIO2/3 -> UART4 -> ttyS4
cvi_pinmux -w GPIO2/UART4_TX >/dev/null 2>&1
cvi_pinmux -w GPIO3/UART4_RX >/dev/null 2>&1
serial_loopback "RS232" /dev/ttyS4 'RS232_LOOP\r\n'

# CAN 内部 loopback
can_loopback

echo "=============================================="
echo "  PASS: $PASS_CNT  FAIL: $FAIL_CNT"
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
