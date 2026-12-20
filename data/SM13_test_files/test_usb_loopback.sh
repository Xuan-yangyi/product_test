#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# SM13 USB0 <-> USB1 物理回环 / UVC 枚举测试
#
# 不再创建/销毁 ACM gadget，也不反复 unbind/rebind UVC——那会触发
# configfs/UVC 的 use-after-free（测试中已复现 kernel panic）。
#
# 方案:
#   USB0 = 39170000.usb (device, 固定 UVC gadget sm13_uvc)
#   USB1 = 391f0000.usb (host)
#   用 USB0↔USB1 公对公线连接后，USB1 host 应枚举到 UVC 设备
#   (idVendor=1d6b, idProduct=0102, product="SM13 UVC Camera")
#
# 本脚本只确保 UVC gadget 已绑定，然后检查 USB1 host 侧的枚举结果，
# 不做任何 gadget 拆除。

USB0_ADDR=39170000.usb
USB1_ADDR=391f0000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
GADGET_DIR=/sys/kernel/config/usb_gadget/sm13_uvc
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VID=1d6b
PID=0102
PRODUCT="SM13 UVC Camera"

echo "=== SM13 USB0(UVC) -> USB1(Host) Loopback Test ==="

# USB0=device, USB1=host
[ -f "$DEBUGFS_USB/$USB0_ADDR/mode" ] || { echo "FAIL: USB0 mode interface missing"; echo FAIL; exit 1; }
echo device > "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null
[ "$(cat "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null)" = "device" ] || { echo "FAIL: USB0 not in device mode"; echo FAIL; exit 1; }
if [ -f "$DEBUGFS_USB/$USB1_ADDR/mode" ]; then
    echo host > "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null
fi

# 确保 UVC gadget 已配置并绑定（只在缺失时创建一次，不拆除）
if [ ! -d "$GADGET_DIR/functions/uvc.usb0" ] || \
   [ "$(cat "$GADGET_DIR/UDC" 2>/dev/null)" != "$USB0_ADDR" ]; then
    if [ -x "$SCRIPT_DIR/test_usb_uvc.sh" ]; then
        sh "$SCRIPT_DIR/test_usb_uvc.sh" --quiet || { echo "FAIL: UVC gadget setup failed"; echo FAIL; exit 1; }
    else
        echo "FAIL: UVC gadget not configured and test_usb_uvc.sh missing"
        echo FAIL
        exit 1
    fi
fi

[ "$(cat "$GADGET_DIR/UDC" 2>/dev/null)" = "$USB0_ADDR" ] || { echo "FAIL: UVC gadget not bound to USB0"; echo FAIL; exit 1; }

# 在 USB1 host 侧找 UVC 设备
found=
for d in /sys/bus/usb/devices/*; do
    [ -f "$d/idVendor" ] || continue
    [ "$(cat "$d/idVendor" 2>/dev/null)" = "$VID" ] || continue
    [ "$(cat "$d/idProduct" 2>/dev/null)" = "$PID" ] || continue
    prod=$(cat "$d/product" 2>/dev/null)
    if [ -z "$prod" ] || [ "$prod" = "$PRODUCT" ]; then
        found="$d"
        break
    fi
done

if [ -n "$found" ]; then
    echo "UVC device enumerated on USB1 host: $(basename "$found")"
    echo "  idVendor=$(cat "$found/idVendor") idProduct=$(cat "$found/idProduct")"
    echo "  manufacturer=$(cat "$found/manufacturer" 2>/dev/null)"
    echo "  product=$(cat "$found/product" 2>/dev/null)"
    echo "OK"
    exit 0
fi

echo "FAIL: USB1 host 未枚举到 UVC 设备"
echo "  请确认 USB0 <-> USB1 公对公线已连接，且 UVC gadget 已绑定"
lsusb 2>/dev/null | head -10
echo "FAIL"
exit 1
