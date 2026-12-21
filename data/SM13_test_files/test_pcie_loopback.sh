#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# PCIE0/PCIE1 回环测试脚本
# 读 ATF 写入 RTC SRAM 0x05207FFC 的回环结果字
#
# 结果字格式(little-endian):
#   [7:0]   magic 0xA5 (结果有效)
#   [11:8]  per-controller pass: bit8=ctrl0 .. bit11=ctrl3
#   [15:12] per-PHY verdict: bit12=PHY_0, bit13=PHY_1 (1=PASS)
#
# PCIE0/PCIE1 对应 PHY_0/PHY_1，即 bit12/bit13

RTC_SRAM_ADDR=0x05207FFC
MAGIC_MASK=165
PHY0_BIT=12
PHY1_BIT=13

echo "=== PCIE Loopback Test ==="

# 读结果字
result=$(busybox devmem $RTC_SRAM_ADDR 32 2>/dev/null)
if [ -z "$result" ]; then
    echo "FAIL: 无法读取 RTC SRAM $RTC_SRAM_ADDR"
    echo "FAIL"
    exit 1
fi

echo "result word = $result"

# 检查 magic
magic=$((result & 0xFF))
if [ "$magic" -ne $MAGIC_MASK ]; then
    echo "FAIL: magic 不符 (0x$(printf '%x' $magic), 期望 0xA5) - 回环测试未执行或无效"
    echo "FAIL"
    exit 1
fi

# 检查 PHY0 (PCIE0) = bit12
phy0=$(( (result >> PHY0_BIT) & 1 ))
# 检查 PHY1 (PCIE1) = bit13
phy1=$(( (result >> PHY1_BIT) & 1 ))

echo "PCIE0 (PHY0, bit12) = $phy0"
echo "PCIE1 (PHY1, bit13) = $phy1"

if [ "$phy0" -eq 1 ] && [ "$phy1" -eq 1 ]; then
    echo "OK"
    exit 0
else
    echo "FAIL"
    exit 1
fi
