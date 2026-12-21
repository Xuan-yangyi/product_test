#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi
# ============================================================================
# SM13 RTC_IIC <-> IIC1 GPIO 电气回环测试
#
# 硬件连接（产线调试插座，图片 image-20261219-101729.png）：
#   RTC_IIC_SCL 与 IIC1_SCL 直连  -> 一对回环
#   RTC_IIC_SDA 与 IIC1_SDA 直连  -> 一对回环
#
# 测法：不改 DTS，用 cvi_pinmux 把两端引脚都切到 GPIO，一端输出、另一端输入，
#       电平高低读写验证物理连通（纯电气属性）。
#
# 引脚与 GPIO sysfs 编号（CV84X6 实测）：
#   IIC1_SDA    = GPIO61   -> sysfs 477  (portb base=448)
#   IIC1_SCL    = GPIO62   -> sysfs 478
#   RTC_IIC_SDA = PWR_GPIO14 -> sysfs 238 (5021000.gpio base=224)
#   RTC_IIC_SCL = PWR_GPIO15 -> sysfs 239
# ============================================================================

echo "=== SM13 RTC_IIC <-> IIC1 GPIO Loopback Test ==="

overall_ok=1

# 测一对：out 端输出，in 端输入，电平往返
test_pair() {
    local name=$1 out_gpio=$2 in_gpio=$3

    echo "--- $name (out=sysfs$out_gpio -> in=sysfs$in_gpio) ---"

    # export（已导出则忽略错误）
    echo $out_gpio > /sys/class/gpio/export 2>/dev/null
    echo $in_gpio  > /sys/class/gpio/export 2>/dev/null

    if [ ! -d /sys/class/gpio/gpio$out_gpio ] || [ ! -d /sys/class/gpio/gpio$in_gpio ]; then
        echo "FAIL: GPIO export 失败 (out=$out_gpio, in=$in_gpio)"
        return 1
    fi

    echo out > /sys/class/gpio/gpio$out_gpio/direction
    echo in  > /sys/class/gpio/gpio$in_gpio/direction

    echo 1 > /sys/class/gpio/gpio$out_gpio/value
    local in_high=$(cat /sys/class/gpio/gpio$in_gpio/value)

    echo 0 > /sys/class/gpio/gpio$out_gpio/value
    local in_low=$(cat /sys/class/gpio/gpio$in_gpio/value)

    echo "  TX=1 -> RX=$in_high (期望 1)"
    echo "  TX=0 -> RX=$in_low  (期望 0)"

    # 清理
    echo $out_gpio > /sys/class/gpio/unexport 2>/dev/null
    echo $in_gpio  > /sys/class/gpio/unexport 2>/dev/null

    if [ "$in_high" = "1" ] && [ "$in_low" = "0" ]; then
        return 0
    else
        return 1
    fi
}

# --- 切引脚到 GPIO ---
# IIC1 端
cvi_pinmux -w IIC1_SDA/GPIO61 >/dev/null 2>&1
cvi_pinmux -w IIC1_SCL/GPIO62 >/dev/null 2>&1
# RTC_IIC 端
cvi_pinmux -w PWR_IIC_SDA/PWR_GPIO14 >/dev/null 2>&1
cvi_pinmux -w PWR_IIC_SCL/PWR_GPIO15 >/dev/null 2>&1

# --- 测两对回环 ---
# 对 1：SCL（IIC1_SCL 输出 -> RTC_IIC_SCL 输入）
if ! test_pair "SCL: IIC1_SCL -> RTC_IIC_SCL" 478 239; then
    overall_ok=0
fi

# 对 2：SDA（IIC1_SDA 输出 -> RTC_IIC_SDA 输入）
if ! test_pair "SDA: IIC1_SDA -> RTC_IIC_SDA" 477 238; then
    overall_ok=0
fi

# --- 恢复 I2C 功能 ---
cvi_pinmux -w IIC1_SDA/IIC1_SDA >/dev/null 2>&1
cvi_pinmux -w IIC1_SCL/IIC1_SCL >/dev/null 2>&1
cvi_pinmux -w PWR_IIC_SDA/PWR_IIC_SDA >/dev/null 2>&1
cvi_pinmux -w PWR_IIC_SCL/PWR_IIC_SCL >/dev/null 2>&1

echo ""
if [ "$overall_ok" -eq 1 ]; then
    echo "OK"
    exit 0
else
    echo "FAIL"
    exit 1
fi
