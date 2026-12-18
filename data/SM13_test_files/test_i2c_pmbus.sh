#!/bin/bash

# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi
# ============================================================================
# SM13 I2C0 / PMBus 回环测试
#   I2C0 -> J1703/J1704（1x2 座子），两处均需接上，测试才算有效
#   器件：JWH63782 PMIC @ 0x20；驱动 cv84x2-dvfs 启动时已识别（dmesg）
#
# 判据（全部满足才 PASS）：
#   1. 0x20 应答（总线连通 + 两颗座子都通）
#   2. MFR_ID(0x99) 连续 3 次读数一致（线路稳定、无竞争）
#   3. MFR_ID / MFR_MODEL 不是全 0x00 / 全 0xFF（排除浮空/短路假应答）
#
# 注意：该 PMIC 不支持 SMBus 读，i2cget/i2cdump 会把它读死（bus ready 超时），
#       只能用 i2ctransfer，且每次传输都必须带 timeout 兜底。
#
# 用法：
#   bash test_i2c_pmbus.sh                 # 默认 i2c-0 / 0x20
#   bash test_i2c_pmbus.sh --dump          # 额外打印 MFR_MODEL / STATUS_WORD 等原始字节
#   bash test_i2c_pmbus.sh --bus 0 --addr 0x20 --timeout 3   # 自定义总线/地址/超时
# ============================================================================

BUS=0
ADDR=0x20
XFER_TIMEOUT=3
DUMP=0

# 参数只能用命令行传：脚本会 sudo 提权重入，sudo 默认清除环境变量
while [ $# -gt 0 ]; do
    case "$1" in
        --bus)  BUS="$2";  shift 2 ;;
        --addr) ADDR="$2"; shift 2 ;;
        --dump) DUMP=1;    shift ;;
        --timeout) XFER_TIMEOUT="$2"; shift 2 ;;
        *) echo "未知参数: $1"; exit 2 ;;
    esac
done

PASS_FLAG="QA_PASS_I2C_PMBUS"
FAIL_FLAG="QA_FAIL_I2C_PMBUS"

info() { echo "[INFO] $*"; }
ok()   { echo "[PASS] $*"; }
bad()  { echo "[FAIL] $*"; }

# 16 进制字节串统一小写、单空格分隔，便于比较
norm() { echo "$1" | tr 'A-F' 'a-f' | sed 's/0x//g' | tr -s ' ' | sed 's/^ //;s/ $//'; }

# 读 PMBus 命令：pmbus_read <cmd> <len> -> stdout 为 i2ctransfer 的原始输出
pmbus_read() {
    local cmd="$1" len="$2"
    timeout "$XFER_TIMEOUT" i2ctransfer -y -f "$BUS" "w1@$ADDR" "$cmd" "r$len" 2>&1
}

# 判定是否为「无效响应」：错误信息、空、全 00、全 ff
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
echo "  SM13 I2C0 / PMBus 回环测试"
echo "  总线: i2c-$BUS   器件: $ADDR   接口: J1703/J1704"
echo "  时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================"

if ! command -v i2ctransfer >/dev/null 2>&1; then
    bad "i2ctransfer 不存在（缺少 i2c-tools）"
    echo "$FAIL_FLAG"; exit 1
fi

FAIL=0

# --- 1. MFR_ID(0x99) 连续读 3 次，检查应答与稳定性 ---
info "读 MFR_ID (cmd 0x99) 3 次..."
FIRST=""
STABLE=1
for i in 1 2 3; do
    R=$(pmbus_read 0x99 3)
    if is_invalid "$R"; then
        bad "第 $i 次读 MFR_ID 失败: $R"
        FAIL=1
        break
    fi
    N=$(norm "$R")
    info "  第 $i 次: $N"
    if [ -z "$FIRST" ]; then
        FIRST="$N"
    elif [ "$N" != "$FIRST" ]; then
        bad "MFR_ID 三次读数不一致（$FIRST vs $N），总线可能受干扰"
        STABLE=0
        FAIL=1
    fi
done

if [ -z "$FIRST" ]; then
    bad "PMBus 器件 $ADDR 无应答 —— 检查 J1703/J1704 是否都接好，或板子是否需上电复位"
    echo "$FAIL_FLAG"; exit 1
fi
[ "$STABLE" = "1" ] && ok "MFR_ID 稳定: $FIRST"

# --- 2. MFR_MODEL(0x9A)：进一步确认是真器件而不是浮空假应答 ---
R=$(pmbus_read 0x9a 8)
if is_invalid "$R"; then
    bad "读 MFR_MODEL 失败: $R"
    FAIL=1
else
    MODEL=$(norm "$R")
    ok "MFR_MODEL: $MODEL"
fi

# --- 3. 可选：状态字与型号原始字节 ---
if [ "$DUMP" = "1" ]; then
    for spec in "0x9b 3 REVISION" "0x79 2 STATUS_WORD" "0x20 1 VOUT_MODE" "0x8b 2 READ_VOUT"; do
        set -- $spec
        R=$(pmbus_read "$1" "$2")
        info "$3: $(norm "$R")"
    done
fi

# --- 4. 与驱动自检交叉验证（驱动能识别即说明 PMBus 链路端到端可用）---
INFO_FILE=$(ls /sys/bus/platform/drivers/cv84x2-dvfs-pmbus/*/info 2>/dev/null | head -1)
if [ -n "$INFO_FILE" ]; then
    if grep -q "pmic=" "$INFO_FILE" 2>/dev/null; then
        ok "驱动自检: $(grep -m1 'pmic=' "$INFO_FILE" | sed 's/^ *//')"
    fi
fi

echo "============================================"
if [ "$FAIL" -ne 0 ]; then
    echo "  结果: FAIL"
    echo "$FAIL_FLAG"; exit 1
fi
echo "  结果: PASS"
echo "$PASS_FLAG"
exit 0
