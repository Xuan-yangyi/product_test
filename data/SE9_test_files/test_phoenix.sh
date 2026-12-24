#!/bin/bash
# SE9 (BM1688) CAN / RS232 / RS485 回环检查
# 平台以 linaro 执行；pinmux/tty/can 需要 root，自动提权（sudo 密码 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi

# ============================================================================
# 不再通过凤凰端子转接器做 232/485 <-> CAN 互打，改为三项独立回环：
#   RS485: ttyS1（UART1），工装把 485 A/B 短接/回环
#   RS232: ttyS3（UART3），工装把 TX/RX 短接
#   CAN:   can0 正常模式发送，工装回环（能回帧/ACK）后应收到自己发的帧
#
# 注意：SE9 当前内核的 cvitek_can 驱动不支持 CAN_CTRLMODE_LOOPBACK
#       （`loopback on` 时发送会 tx busy/abort），所以 CAN 不能用内部
#       loopback，必须靠外部 CAN 回环工装。RS232/RS485 发送后读回必须
#       与发送字节完全一致。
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
        kill -9 "$pid" 2>/dev/null || true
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
serial_loopback() {
    local name="$1" dev="$2" payload="$3"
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
    timeout -s KILL 1 cat "$dev" >/dev/null 2>&1 || true

    printf '%b' "$payload" > "$tx"
    : > "$rx"

    timeout -s KILL 4 cat "$dev" > "$rx" 2>/dev/null &
    pid=$!
    READ_PIDS="$READ_PIDS $pid"

    sleep 0.5
    printf '%b' "$payload" > "$dev" || {
        add_fail "$name: 写入 $dev 失败"
        kill -9 "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        return
    }
    sleep 1.2

    kill -9 "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    READ_PIDS=${READ_PIDS% $pid}

    if cmp -s "$tx" "$rx"; then
        log_pass "$name: 发送/回读一致（$(wc -c < "$tx") 字节）"
        add_pass
    else
        log_info "$name: 期望 $(od -An -tx1 "$tx" | tr -s ' ')"
        log_info "$name: 实际 $(od -An -tx1 "$rx" | tr -s ' ')"
        add_fail "$name: 回读内容不一致"
    fi
}

# CAN 外部回环：正常模式发送，工装回环/ACK 后 candump 应收到同一帧。
# 不使用 loopback on（SE9 驱动不支持，会 tx busy）。
can_loopback() {
    log_info "=== CAN 回环 (can0, $CAN_BITRATE，外部回环工装) ==="
    command -v candump >/dev/null 2>&1 || { add_fail "CAN: 缺少 candump"; return; }
    command -v cansend >/dev/null 2>&1 || { add_fail "CAN: 缺少 cansend"; return; }
    ip link show can0 >/dev/null 2>&1 || { add_fail "CAN: can0 不存在"; return; }

    ip link set can0 down 2>/dev/null || true
    ip link set can0 up type can bitrate "$CAN_BITRATE" loopback off 2>/dev/null || {
        add_fail "CAN: 设置 can0 up 失败"
        return
    }
    CAN_STARTED=1

    : > "$CAN_LOG"
    timeout -s KILL 5 candump can0 > "$CAN_LOG" 2>/dev/null &
    local pid=$!
    READ_PIDS="$READ_PIDS $pid"
    sleep 0.5
    cansend can0 -i 0x55 0x12 0x23 0x34 2>/dev/null || {
        add_fail "CAN: cansend 失败"
        kill -9 "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        READ_PIDS=${READ_PIDS% $pid}
        return
    }
    sleep 1.5

    kill -9 "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    READ_PIDS=${READ_PIDS% $pid}

    if grep -q "0x055" "$CAN_LOG" 2>/dev/null; then
        log_pass "CAN: 收到自己发送的 <0x055> 帧"
        add_pass
    else
        log_info "CAN: 未收到回环帧，candump 输出："
        cat "$CAN_LOG" 2>/dev/null || true
        add_fail "CAN: 未收到回环帧（检查 CAN H/L 回环工装/终端电阻/对端 ACK）"
    fi
    # 立即恢复 loopback off，避免影响后续用例
    ip link set can0 down 2>/dev/null || true
    ip link set can0 up type can bitrate "$CAN_BITRATE" loopback off 2>/dev/null || true
    CAN_STARTED=0
}

# 串口测试前先确认输入侧就绪，避免把旧数据当成本次回读
date
log_info "SE9 CAN/RS232/RS485 独立回环开始"

# RS485: UART1 -> ttyS1
cvi_pinmux -w UART1_TX/UART1_TX >/dev/null 2>&1
cvi_pinmux -w UART1_RX/UART1_RX >/dev/null 2>&1
serial_loopback "RS485" /dev/ttyS1 'RS485_LOOP\r\n'

# RS232: PWR_UART -> UART3 -> ttyS3
cvi_pinmux -w PWR_UART_TX/UART3_TX >/dev/null 2>&1
cvi_pinmux -w PWR_UART_RX/UART3_RX >/dev/null 2>&1
serial_loopback "RS232" /dev/ttyS3 'RS232_LOOP\r\n'

# CAN 外部回环
can_loopback

# ---------------------------------------------------------------------------
# 凤凰端子 GPIO / 继电器检查（保持原有检查项不变）
# ---------------------------------------------------------------------------
# initialize relay
cvi_pinmux -w PAD_VIVO0_D13/GPIO131 >/dev/null 2>&1
[ -d /sys/class/gpio/gpio355 ] || echo 355 > /sys/class/gpio/export 2>/dev/null
echo out > /sys/class/gpio/gpio355/direction 2>/dev/null
echo 0 > /sys/class/gpio/gpio355/value 2>/dev/null

# open IN1/OUT1
cvi_pinmux -w I2S0_SCLK/GPIO0 >/dev/null 2>&1
cvi_pinmux -w I2S0_SDI0/GPIO2 >/dev/null 2>&1
[ -d /sys/class/gpio/gpio480 ] || echo 480 > /sys/class/gpio/export 2>/dev/null
[ -d /sys/class/gpio/gpio482 ] || echo 482 > /sys/class/gpio/export 2>/dev/null
echo out > /sys/class/gpio/gpio480/direction 2>/dev/null
echo in > /sys/class/gpio/gpio482/direction 2>/dev/null

# check IN1/OUT1
echo 1 > /sys/class/gpio/gpio480/value 2>/dev/null
ret11=$(cat /sys/class/gpio/gpio482/value 2>/dev/null)
if [ "$ret11" != "1" ]; then
    add_fail "GPIO: IN1/OUT1 置 1 未回读 1 (实际 ${ret11:-空})"
fi
echo 0 > /sys/class/gpio/gpio480/value 2>/dev/null
ret10=$(cat /sys/class/gpio/gpio482/value 2>/dev/null)
if [ "$ret10" != "0" ]; then
    add_fail "GPIO: IN1/OUT1 置 0 未回读 0 (实际 ${ret10:-空})"
fi
if [ "$ret11" = "1" ] && [ "$ret10" = "0" ]; then
    log_pass "GPIO: IN1/OUT1 正常"
    add_pass
fi

# open IN2/OUT2
cvi_pinmux -w I2S0_WSI/GPIO1 >/dev/null 2>&1
cvi_pinmux -w I2S0_SDI1/GPIO3 >/dev/null 2>&1
[ -d /sys/class/gpio/gpio481 ] || echo 481 > /sys/class/gpio/export 2>/dev/null
[ -d /sys/class/gpio/gpio483 ] || echo 483 > /sys/class/gpio/export 2>/dev/null
echo out > /sys/class/gpio/gpio481/direction 2>/dev/null
echo in > /sys/class/gpio/gpio483/direction 2>/dev/null

# check IN2/OUT2
echo 1 > /sys/class/gpio/gpio481/value 2>/dev/null
ret21=$(cat /sys/class/gpio/gpio483/value 2>/dev/null)
if [ "$ret21" != "1" ]; then
    add_fail "GPIO: IN2/OUT2 置 1 未回读 1 (实际 ${ret21:-空})"
fi
echo 0 > /sys/class/gpio/gpio481/value 2>/dev/null
ret20=$(cat /sys/class/gpio/gpio483/value 2>/dev/null)
if [ "$ret20" != "0" ]; then
    add_fail "GPIO: IN2/OUT2 置 0 未回读 0 (实际 ${ret20:-空})"
fi
if [ "$ret21" = "1" ] && [ "$ret20" = "0" ]; then
    log_pass "GPIO: IN2/OUT2 正常"
    add_pass
fi

# check relay
for i in 1 2 3; do
    echo 1 > /sys/class/gpio/gpio355/value 2>/dev/null
    sleep 1
    echo 0 > /sys/class/gpio/gpio355/value 2>/dev/null
    sleep 0.5
done
log_pass "GPIO: 继电器翻转 3 次完成"
add_pass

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
