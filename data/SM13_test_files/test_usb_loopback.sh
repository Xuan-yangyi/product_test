#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# USB0/USB1 回环测试脚本
#
# USB0 = 39170000.usb (切换为 device)
# USB1 = 391f0000.usb (切换为 host)
#
# 流程:
#   1. 设置 USB0 为 device 模式, USB1 为 host 模式 (通过 debugfs mode)
#   2. 给 USB0 配置 ACM gadget (虚拟串口)
#   3. 物理连接 (公对公线)
#   4. USB1 host 侧识别 USB0 (lsusb / dmesg)

USB0_ADDR=39170000.usb
USB1_ADDR=391f0000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
GADGET_DIR=/sys/kernel/config/usb_gadget/sm13_loopback
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# 0. 释放当前占用 USB0 UDC 的 gadget（产品 UVC 等），测试结束后恢复
for g in /sys/kernel/config/usb_gadget/*; do
    [ -d "$g" ] || continue
    [ "$(cat "$g/UDC" 2>/dev/null)" = "$USB0_ADDR" ] && echo "" > "$g/UDC" 2>/dev/null
done

# 清理本测试的 ACM gadget，并恢复产品 UVC gadget
restore_product_gadget() {
    cd / 2>/dev/null
    cleanup_gadget
    if [ -x "$SCRIPT_DIR/test_usb_uvc.sh" ]; then
        sh "$SCRIPT_DIR/test_usb_uvc.sh" --quiet >/tmp/sm13_uvc_restore.log 2>&1 || \
            echo "WARN: 恢复 UVC gadget 失败，见 /tmp/sm13_uvc_restore.log"
    fi
}

echo "=== USB Loopback Test ==="

overall_ok=1

# 0. 清理旧的 gadget 配置（configfs 正确清理顺序）
cleanup_gadget() {
    if [ -d "$GADGET_DIR" ]; then
        echo "" > "$GADGET_DIR/UDC" 2>/dev/null
        rm -f "$GADGET_DIR/configs/c.1/acm.0" 2>/dev/null
        rmdir "$GADGET_DIR/configs/c.1/strings/0x409" 2>/dev/null
        rmdir "$GADGET_DIR/configs/c.1" 2>/dev/null
        rmdir "$GADGET_DIR/functions/acm.0" 2>/dev/null
        rmdir "$GADGET_DIR/strings/0x409" 2>/dev/null
        rmdir "$GADGET_DIR" 2>/dev/null
    fi
}

# 1. 设置 USB0 为 device
echo "--- 设置 USB0 为 device ---"
if [ -f "$DEBUGFS_USB/$USB0_ADDR/mode" ]; then
    echo device > "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null
    usb0_mode=$(cat "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null)
    echo "USB0 mode = $usb0_mode"
    if [ "$usb0_mode" != "device" ]; then
        echo "FAIL: USB0 切 device 失败"
        overall_ok=0
    fi
else
    echo "FAIL: USB0 mode 接口不存在"
    overall_ok=0
fi

# 2. 设置 USB1 为 host
echo "--- 设置 USB1 为 host ---"
if [ -f "$DEBUGFS_USB/$USB1_ADDR/mode" ]; then
    echo host > "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null
    usb1_mode=$(cat "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null)
    echo "USB1 mode = $usb1_mode"
    if [ "$usb1_mode" != "host" ]; then
        echo "FAIL: USB1 切 host 失败"
        overall_ok=0
    fi
else
    echo "FAIL: USB1 mode 接口不存在"
    overall_ok=0
fi

# 3. 配置 USB0 ACM gadget
echo "--- 配置 USB0 ACM gadget ---"
cleanup_gadget

mkdir -p "$GADGET_DIR"
cd "$GADGET_DIR" || exit 1

echo 0x1d6b > idVendor
echo 0x0104 > idProduct
echo 0x0100 > bcdDevice
echo 0x0200 > bcdUSB

mkdir -p strings/0x409
echo "1234567890" > strings/0x409/serialnumber
echo "Sophgo" > strings/0x409/manufacturer
echo "Test ACM" > strings/0x409/product

mkdir -p functions/acm.0
mkdir -p configs/c.1
echo 250 > configs/c.1/MaxPower
ln -s functions/acm.0 configs/c.1/

echo "$USB0_ADDR" > UDC 2>/dev/null
if [ $? -ne 0 ]; then
    echo "FAIL: gadget 绑定 UDC 失败"
    overall_ok=0
fi

# 4. 确认 ttyGS0 出现
sleep 1
if [ -e /dev/ttyGS0 ]; then
    echo "USB0 gadget 枚举成功: /dev/ttyGS0"
else
    echo "FAIL: /dev/ttyGS0 未出现"
    overall_ok=0
fi

# 5. 判定
echo ""
if [ "$overall_ok" -eq 1 ]; then
    echo "OK (软件配置完成，等待物理连接验证)"
    restore_product_gadget
    exit 0
else
    echo "FAIL"
    restore_product_gadget
    exit 1
fi
