#!/bin/bash

# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi
# ============================================================================
# SM13 I2C1 / RTC_I2C 回环测试
#   I2C1 -> J1700/J1701（1x2 座子），两处均需接上，测试才算有效
#   器件：RTC @ 0x4C（地址与 SE13 底板一致）
#
# 判据（全部满足才 PASS）：
#   1. 0x4C 应答（总线连通 + 两颗座子都通）
#   2. 连续两次读寄存器块（间隔 1s）均成功
#   3. 返回值不是全 0x00 / 全 0xFF（排除浮空/短路假应答）
#
# 现状说明：实测该器件 0x00~0x7F 寄存器在多次读取间不变化，无法用「走时」做判据，
#           因此默认只判连通 + 数据有效。若后续确认走时寄存器布局，用 --expect-change
#           打开「必须变化」的严格判据。
#
# 用法：
#   bash test_i2c_rtc.sh                 # 默认 i2c-1 / 0x4C：连通 + 数据有效
#   bash test_i2c_rtc.sh --expect-change # 严格：1s 内寄存器块必须变化（走时）
#   bash test_i2c_rtc.sh --dump          # 打印 0x00~0x1F 原始寄存器块
#   bash test_i2c_rtc.sh --bus 1 --addr 0x4c --timeout 3   # 自定义总线/地址/超时
# ============================================================================

BUS=1
ADDR=0x4c
XFER_TIMEOUT=3
EXPECT_CHANGE=0
DUMP=0

# 参数只能用命令行传：脚本会 sudo 提权重入，sudo 默认清除环境变量
while [ $# -gt 0 ]; do
    case "$1" in
        --bus)  BUS="$2";  shift 2 ;;
        --addr) ADDR="$2"; shift 2 ;;
        --timeout) XFER_TIMEOUT="$2"; shift 2 ;;
        --expect-change) EXPECT_CHANGE=1; shift ;;
        --dump) DUMP=1;    shift ;;
        *) echo "未知参数: $1"; exit 2 ;;
    esac
done

PASS_FLAG="QA_PASS_I2C_RTC"
FAIL_FLAG="QA_FAIL_I2C_RTC"

info() { echo "[INFO] $*"; }
ok()   { echo "[PASS] $*"; }
bad()  { echo "[FAIL] $*"; }

norm() { echo "$1" | tr 'A-F' 'a-f' | sed 's/0x//g' | tr -s ' ' | sed 's/^ //;s/ $//'; }

# 从寄存器 reg 起读 len 字节
rtc_read() {
    local reg="$1" len="$2"
    timeout "$XFER_TIMEOUT" i2ctransfer -y -f "$BUS" "w1@$ADDR" "$reg" "r$len" 2>&1
}

is_invalid() {
    local resp="$1"
    [ -z "$resp" ] && return 0
    echo "$resp" | grep -qiE "error|failed|timeout" && return 0
    local n; n=$(norm "$resp")
    [ -z "$n" ] && return 0
    echo "$n" | grep -qE '^00( 00)*$' && return 0
    echo "$n" | grep -qE '^ff( ff)*$' && return 0
    return 1
}

echo "============================================"
echo "  SM13 I2C1 / RTC_I2C 回环测试"
echo "  总线: i2c-$BUS   器件: $ADDR   接口: J1700/J1701"
echo "  时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================"

if ! command -v i2ctransfer >/dev/null 2>&1; then
    bad "i2ctransfer 不存在（缺少 i2c-tools）"
    echo "$FAIL_FLAG"; exit 1
fi

LEN=16
FAIL=0

# --- 1. 第一次读 ---
R1=$(rtc_read 0x00 "$LEN")
if is_invalid "$R1"; then
    bad "器件 $ADDR 无有效应答: $R1"
    bad "检查 J1700/J1701 是否都接好，或板子是否需上电复位"
    echo "$FAIL_FLAG"; exit 1
fi
B1=$(norm "$R1")
ok "首读 0x00~0x$(printf '%02x' $((LEN - 1))): $B1"

# --- 2. 间隔 1s 再读一次 ---
sleep 1
R2=$(rtc_read 0x00 "$LEN")
if is_invalid "$R2"; then
    bad "第二次读失败: $R2"
    echo "$FAIL_FLAG"; exit 1
fi
B2=$(norm "$R2")
info "再读: $B2"

if [ "$B1" = "$B2" ]; then
    info "两次读数一致（该器件未观察到走时变化）"
    if [ "$EXPECT_CHANGE" = "1" ]; then
        bad "严格模式要求寄存器变化，但读数完全一致"
        FAIL=1
    fi
else
    ok "两次读数不同（检测到寄存器变化/走时）"
fi

# --- 3. 可选：打印更多寄存器 ---
if [ "$DUMP" = "1" ]; then
    R=$(rtc_read 0x00 32)
    info "0x00~0x1F: $(norm "$R")"
fi

echo "============================================"
if [ "$FAIL" -ne 0 ]; then
    echo "  结果: FAIL"
    echo "$FAIL_FLAG"; exit 1
fi
echo "  结果: PASS"
echo "$PASS_FLAG"
exit 0
