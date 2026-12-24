#!/bin/sh
# 平台以 linaro 执行，涉及 pinmux/can/tty 需 root，自动提权（sudo 密码 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi
date

# open 485
cvi_pinmux -w UART2_TX/UART2_TX > /dev/null
cvi_pinmux -w UART2_RX/UART2_RX > /dev/null
# 反向 485->CAN 必须固定写 CRLF 共 8 字节。不能依赖 `opost onlcr`：
# 板上 stty（BusyBox/内核组合）在 `raw` 之后即使再写 `opost onlcr`，实测仍只发 LF
# 7 字节，导致 485/232->CAN 校验失败。这里显式写 \r\n，不依赖终端输出转换。
stty -F /dev/ttyS2 115200 raw -echo clocal cs8 -cstopb -parenb -crtscts || {
    echo "configure /dev/ttyS2 failed"
    echo "QA_FAIL_PHOENIX"
    exit 1
}

# open 232
cvi_pinmux -w GPIO2/UART4_TX > /dev/null
cvi_pinmux -w GPIO3/UART4_RX > /dev/null
# 同理：232 反向写 "343434\r\n"，固定 8 字节
stty -F /dev/ttyS4 115200 raw -echo clocal cs8 -cstopb -parenb -crtscts || {
    echo "configure /dev/ttyS4 failed"
    echo "QA_FAIL_PHOENIX"
    exit 1
}

# open can
# SE13 实测：标称 300000 时线上约 250k（与转换器 250k 匹配）；SE9 原脚本用的是 250000
CAN_BITRATE=${CAN_BITRATE:-250000}
ip link set can0 down
# 前面的 test_can.sh --mode loopback 可能留下 loopback on；必须显式关闭，
# 否则 cansend 只在本芯片内部回环，232/485 转换器收不到帧。
ip link set can0 up type can bitrate $CAN_BITRATE loopback off

sleep 5

# check can send to 485/232
cat /dev/ttyS2 &
pid_485=$!
cat /dev/ttyS4 &
pid_232=$!
rx_485_0=$(cat /proc/tty/driver/serial | grep "2:" | awk -F '[: ,]' '{ print $12 }')
rx_232_0=$(cat /proc/tty/driver/serial | grep "4:" | awk -F '[: ,]' '{ print $12 }')
cansend can0 -i 0x00 0x31 0x32 0x31 0x32 0x0a 0x0d
sleep 1
kill -9 $pid_485
kill -9 $pid_232
rx_485_1=$(cat /proc/tty/driver/serial | grep "2:" | awk -F '[: ,]' '{ print $12 }')
rx_232_1=$(cat /proc/tty/driver/serial | grep "4:" | awk -F '[: ,]' '{ print $12 }')
bytes_can_485=`expr $rx_485_1 - $rx_485_0`
bytes_can_232=`expr $rx_232_1 - $rx_232_0`
if [ $bytes_can_485 -ne 6 ]; then
	        echo "check can send to 485 failed"
		        echo "QA_FAIL_PHOENIX"
			        exit 1
fi
if [ $bytes_can_232 -ne 6 ]; then
	        echo "check can send to 232 failed"
		        echo "QA_FAIL_PHOENIX"
			        exit 1
fi

# check 485/232 send to can
ip link set can0 down
ip link set can0 up type can bitrate $CAN_BITRATE loopback off
candump can0 &
sleep 1
pid_can=$!
rx_can_0=$(ifconfig can0 | grep "RX packets" | awk '{print $5}')
# 显式写 CRLF，每次固定 8 字节（见文件头的 stty 说明）
printf '121212\r\n' > /dev/ttyS2
sleep 1
rx_can_1=$(ifconfig can0 | grep "RX packets" | awk '{print $5}')
printf '343434\r\n' > /dev/ttyS4
sleep 1
kill -9 $pid_can
rx_can_2=$(ifconfig can0 | grep "RX packets" | awk '{print $5}')
bytes_485_can=`expr $rx_can_1 - $rx_can_0`
bytes_232_can=`expr $rx_can_2 - $rx_can_1`
if [ $bytes_485_can -ne 8 ]; then
	        echo "check 485 send to can failed"
		        echo "QA_FAIL_PHOENIX"
			        exit 1
fi
if [ $bytes_232_can -ne 8 ]; then
	        echo "check 232 send to can failed"
		        echo "QA_FAIL_PHOENIX"
			        exit 1
fi


date
echo "QA_PASS_PHOENIX"


