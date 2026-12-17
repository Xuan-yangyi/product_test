#!/bin/bash

# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi
# ============================================================================
# SM13 UART1 自回环测试
#   UART1(/dev/ttyS1) -> J1702（1x2 座子，TX/RX 短接成自回环）
#
# 判据（全部满足才 PASS）：
#   1. 能按 115200 8N1 打开串口
#   2. 发出的测试串被原样收回（含长度完全一致）
#   3. 3 次尝试中首次成功即 PASS
#
# 用法：
#   bash test_uart_loopback.sh              # 默认 115200
#   bash test_uart_loopback.sh --baud 921600
# ============================================================================

DEV="/dev/ttyS1"
BAUD="115200"
READ_TIMEOUT=2
RX_FILE="$(mktemp /tmp/uart_loop_rx.XXXXXX)"
trap 'rm -f "$RX_FILE"' EXIT

while [ $# -gt 0 ]; do
    case "$1" in
        --baud) BAUD="$2"; shift 2 ;;
        --dev)  DEV="$2"; shift 2 ;;
        *) echo "未知参数: $1"; exit 2 ;;
    esac
done

PASS_FLAG="QA_PASS_UART1_LOOP"
FAIL_FLAG="QA_FAIL_UART1_LOOP"

info() { echo "[INFO] $*"; }
ok()   { echo "[PASS] $*"; }
bad()  { echo "[FAIL] $*"; }

echo "============================================"
echo "  SM13 UART1 自回环测试"
echo "  设备: $DEV   波特率: $BAUD   接口: J1702"
echo "  时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================"

if [ ! -e "$DEV" ]; then
    bad "串口不存在: $DEV"
    echo "$FAIL_FLAG"; exit 1
fi

if ! stty -F "$DEV" "$BAUD" cs8 -cstopb -parenb -crtscts -echo raw 2>/dev/null; then
    bad "串口配置失败（$DEV @ $BAUD），可能被占用"
    echo "$FAIL_FLAG"; exit 1
fi
info "串口已配置为 $BAUD 8N1 raw"

# 清掉可能存在的陈旧数据，避免误判为回环成功
timeout 0.3 cat "$DEV" > /dev/null 2>&1

FAIL=0
SUCCESS=0
ATTEMPTS=3

for n in $(seq 1 $ATTEMPTS); do
    PATTERN="SM13UART1-LOOP-$(date +%s)-$n"
    : > "$RX_FILE"

    timeout "$READ_TIMEOUT" cat "$DEV" > "$RX_FILE" 2>/dev/null &
    READER=$!
    sleep 0.2
    printf '%s' "$PATTERN" > "$DEV"
    wait "$READER" 2>/dev/null

    RX=$(cat "$RX_FILE" 2>/dev/null)
    RX_LEN=$(wc -c < "$RX_FILE" 2>/dev/null | tr -d ' ')
    TX_LEN=${#PATTERN}

    info "第 $n 次: 发送 ${TX_LEN}B, 收回 ${RX_LEN}B"

    if [ "$RX" = "$PATTERN" ]; then
        ok "回环数据完全一致: $PATTERN"
        SUCCESS=1
        break
    fi

    if [ "${RX_LEN:-0}" -gt 0 ]; then
        bad "回环内容不匹配: 收到 [$RX]"
    else
        bad "未收到任何数据"
    fi
    sleep 0.3
done

echo "============================================"
if [ "$SUCCESS" != "1" ]; then
    echo "  结果: FAIL（$ATTEMPTS 次尝试均未通过）"
    echo "  排查: J1702 是否短接、UART1_TX/RX 是否被复用为 PWM 等其它功能"
    echo "$FAIL_FLAG"; exit 1
fi
echo "  结果: PASS"
echo "$PASS_FLAG"
exit 0
