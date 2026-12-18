#!/bin/bash
# 安装 cp210x 驱动（BM1688/SE9 盒子，内核 5.10.4-f79e79f5c-sophon-custom）
# 用法：sudo ./install.sh
set -e

DIR=$(cd "$(dirname "$0")" && pwd)
KO="$DIR/cp210x.ko"
EXPECT="5.10.4-f79e79f5c-sophon-custom"
KVER=$(uname -r)

[ "$(id -u)" = "0" ] || { echo "请用 root 运行：sudo $0"; exit 1; }
[ -f "$KO" ] || { echo "缺少 cp210x.ko（见 README 的编译步骤）"; exit 1; }

# 内核已经自带驱动时直接跳过
if [ -e /dev/ttyUSB0 ]; then
    echo "已存在 /dev/ttyUSB0，当前系统已有驱动，无需安装"
    exit 0
fi

if [ "$KVER" != "$EXPECT" ]; then
    echo "内核版本不匹配：当前 $KVER，模块要求 $EXPECT"
    echo "请按 README 用当前内核的源码与 config 重新编译后再装"
    exit 1
fi

DEST="/lib/modules/$KVER/kernel/drivers/usb/serial"
install -D -m 644 "$KO" "$DEST/cp210x.ko"
depmod -a "$KVER" 2>/dev/null || true
echo cp210x > /etc/modules-load.d/cp210x.conf
modprobe cp210x

sleep 1
echo "已安装并开机自动加载；当前串口："
ls -l /dev/ttyUSB* 2>/dev/null || echo "  未发现 /dev/ttyUSB*（请确认适配器已插好）"
echo "提示：SM13 测试板上 /dev/ttyUSB0 = MCU，/dev/ttyUSB1 = SOC"
