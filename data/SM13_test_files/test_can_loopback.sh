#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# CAN0 TX/RX 回环测试脚本（GPIO 电平读写法）
#
# CAN0_TX = PWM2 = GPIO83 -> sysfs 435
# CAN0_RX = PWM3 = GPIO78 -> sysfs 430
# 先用 cvi_pinmux 把引脚从 CAN 功能切到 GPIO，再电平读写验证物理短接
#
# GPIO sysfs 编号换算: N = 480 - base*32 + off
#   GPIO83: 83%32=2余19 -> 480-64+19 = 435
#   GPIO78: 78%32=2余14 -> 480-64+14 = 430

GPIO_TX=435
GPIO_RX=430

echo "=== CAN0 Loopback Test ==="

# 1. 切引脚 mux 到 GPIO
cvi_pinmux -w PWM2/GPIO83 >/dev/null 2>&1
cvi_pinmux -w PWM3/GPIO78 >/dev/null 2>&1
sleep 0.1
sleep 0.1

# 2. export GPIO
echo $GPIO_TX > /sys/class/gpio/export 2>/dev/null
echo $GPIO_RX > /sys/class/gpio/export 2>/dev/null
sleep 0.1
sleep 0.1

if [ ! -d /sys/class/gpio/gpio$GPIO_TX ] || [ ! -d /sys/class/gpio/gpio$GPIO_RX ]; then
    echo "FAIL: GPIO export 失败"
    echo "FAIL"
    exit 1
fi

# 3. 设方向：TX=输出，RX=输入
echo out > /sys/class/gpio/gpio$GPIO_TX/direction
echo in  > /sys/class/gpio/gpio$GPIO_RX/direction
sleep 0.1
sleep 0.1

# 4. 测物理连通
echo 1 > /sys/class/gpio/gpio$GPIO_TX/value
sleep 0.05
rx_high=$(cat /sys/class/gpio/gpio$GPIO_RX/value)

echo 0 > /sys/class/gpio/gpio$GPIO_TX/value
sleep 0.05
rx_low=$(cat /sys/class/gpio/gpio$GPIO_RX/value)

echo "TX=1 -> RX=$rx_high (期望 1)"
echo "TX=0 -> RX=$rx_low (期望 0)"

# 5. 清理
echo $GPIO_TX > /sys/class/gpio/unexport 2>/dev/null
echo $GPIO_RX > /sys/class/gpio/unexport 2>/dev/null

# 恢复 CAN 功能
cvi_pinmux -w PWM2/CAN0_TX >/dev/null 2>&1
cvi_pinmux -w PWM3/CAN0_RX >/dev/null 2>&1

# 6. 判定
if [ "$rx_high" = "1" ] && [ "$rx_low" = "0" ]; then
    echo "OK"
    exit 0
else
    echo "FAIL"
    exit 1
fi
