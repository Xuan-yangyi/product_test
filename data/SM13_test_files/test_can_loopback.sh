#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# CAN0 TX/RX 回环测试（GPIO 电平读写法）
#
# CAN0_TX = PWM2 = GPIO83 -> sysfs 435
# CAN0_RX = PWM3 = GPIO78 -> sysfs 430
#
# 先确认 PWM2/PWM3 已经切到 GPIO（回读 mux=3），再驱动 TX 并多次采样 RX。
# 失败会重试最多 3 次；不 unbind CAN 驱动。

GPIO_TX=435
GPIO_RX=430
ATTEMPTS=3

unexport_tx_rx() {
    [ -d /sys/class/gpio/gpio$GPIO_TX ] && echo "$GPIO_TX" > /sys/class/gpio/unexport 2>/dev/null
    [ -d /sys/class/gpio/gpio$GPIO_RX ] && echo "$GPIO_RX" > /sys/class/gpio/unexport 2>/dev/null
}

restore_can_pins() {
    unexport_tx_rx
    cvi_pinmux -w PWM2/CAN0_TX >/dev/null 2>&1
    cvi_pinmux -w PWM3/CAN0_RX >/dev/null 2>&1
}

mux_is_gpio() {
    m2=$(cvi_pinmux -r PWM2 2>/dev/null | tail -1)
    m3=$(cvi_pinmux -r PWM3 2>/dev/null | tail -1)
    [ "$m2" = "value: 3" ] && [ "$m3" = "value: 3" ]
}

test_once() {
    unexport_tx_rx
    sleep 0.1

    cvi_pinmux -w PWM2/GPIO83 >/dev/null 2>&1
    cvi_pinmux -w PWM3/GPIO78 >/dev/null 2>&1
    sleep 0.2
    if ! mux_is_gpio; then
        echo "  pinmux not GPIO (PWM2=$(cvi_pinmux -r PWM2 2>/dev/null | tail -1) PWM3=$(cvi_pinmux -r PWM3 2>/dev/null | tail -1))"
        return 1
    fi

    echo "$GPIO_TX" > /sys/class/gpio/export 2>/dev/null
    echo "$GPIO_RX" > /sys/class/gpio/export 2>/dev/null
    sleep 0.2
    if [ ! -d /sys/class/gpio/gpio$GPIO_TX ] || [ ! -d /sys/class/gpio/gpio$GPIO_RX ]; then
        echo "  GPIO export failed"
        return 1
    fi

    echo out > /sys/class/gpio/gpio$GPIO_TX/direction
    echo in  > /sys/class/gpio/gpio$GPIO_RX/direction
    sleep 0.2

    echo 1 > /sys/class/gpio/gpio$GPIO_TX/value
    sleep 0.2
    h1=$(cat /sys/class/gpio/gpio$GPIO_RX/value)
    h2=$(cat /sys/class/gpio/gpio$GPIO_RX/value)
    h3=$(cat /sys/class/gpio/gpio$GPIO_RX/value)

    echo 0 > /sys/class/gpio/gpio$GPIO_TX/value
    sleep 0.2
    l1=$(cat /sys/class/gpio/gpio$GPIO_RX/value)
    l2=$(cat /sys/class/gpio/gpio$GPIO_RX/value)
    l3=$(cat /sys/class/gpio/gpio$GPIO_RX/value)

    echo "  TX=1 -> RX=$h1/$h2/$h3; TX=0 -> RX=$l1/$l2/$l3"
    [ "$h1" = "1" ] && [ "$h2" = "1" ] && [ "$h3" = "1" ] && \
    [ "$l1" = "0" ] && [ "$l2" = "0" ] && [ "$l3" = "0" ]
}

echo "=== CAN0 Loopback Test ==="
echo "TX=GPIO83(435) RX=GPIO78(430)  J1300 CAN0_TX/RX 短接"
restore_can_pins
sleep 0.2

ATTEMPT=1
RESULT=1
while [ "$ATTEMPT" -le "$ATTEMPTS" ]; do
    echo "attempt $ATTEMPT:"
    if test_once; then
        RESULT=0
        break
    fi
    restore_can_pins
    sleep 0.3
    ATTEMPT=$((ATTEMPT + 1))
done

restore_can_pins

if [ "$RESULT" -eq 0 ]; then
    echo "OK"
    exit 0
fi
echo "FAIL"
exit 1
