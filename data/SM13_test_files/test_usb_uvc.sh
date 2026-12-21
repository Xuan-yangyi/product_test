#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# SM13 USB0 UVC gadget 配置/检查脚本
#
# SM13 USB 角色:
#   USB0 = 39170000.usb -> device，作为 UVC 虚拟摄像头
#   USB1 = 391f0000.usb -> host，接 U 盘/键鼠等外设
#
# 本脚本只配置 gadget 并检查内核侧状态；PC 侧能否枚举成摄像头
# 需要把 USB0 接到 PC（UDC state 会从 not attached 变为 configured）。
# 真正的视频数据还需要用户态程序打开 /dev/videoX 并送帧。

USB0_ADDR=39170000.usb
USB1_ADDR=391f0000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
GADGET_DIR=/sys/kernel/config/usb_gadget/sm13_uvc
VIDEO_NAME=dwc3-gadget

QUIET=0
[ "$1" = "--quiet" ] && QUIET=1
log() { [ "$QUIET" -eq 1 ] || echo "$@"; }
fail() { echo "FAIL: $*"; exit 1; }

# 设置 USB0=device / USB1=host
[ -f "$DEBUGFS_USB/$USB0_ADDR/mode" ] || fail "USB0 mode interface not found"
[ "$(cat "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null)" = "device" ] || \
    echo device > "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null
[ "$(cat "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null)" = "device" ] || \
    fail "failed to switch USB0 to device"

if [ -f "$DEBUGFS_USB/$USB1_ADDR/mode" ]; then
    [ "$(cat "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null)" = "host" ] || \
        echo host > "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null
fi

# 释放当前占用 USB0 UDC 的 gadget（可能是 USB 回环测试的 ACM gadget）
for g in /sys/kernel/config/usb_gadget/*; do
    [ -d "$g" ] || continue
    [ "$g" = "$GADGET_DIR" ] && continue
    [ "$(cat "$g/UDC" 2>/dev/null)" = "$USB0_ADDR" ] && echo "" > "$g/UDC" 2>/dev/null
done

cleanup_gadget() {
    [ -d "$GADGET_DIR" ] || return 0
    echo "" > "$GADGET_DIR/UDC" 2>/dev/null
    rm -f "$GADGET_DIR/configs/c.1/uvc.usb0" 2>/dev/null
    rm -f "$GADGET_DIR/functions/uvc.usb0/control/class/fs/h" 2>/dev/null
    rm -f "$GADGET_DIR/functions/uvc.usb0/control/class/ss/h" 2>/dev/null
    rm -f "$GADGET_DIR/functions/uvc.usb0/streaming/header/h/u" 2>/dev/null
    rm -f "$GADGET_DIR/functions/uvc.usb0/streaming/class/fs/h" 2>/dev/null
    rm -f "$GADGET_DIR/functions/uvc.usb0/streaming/class/hs/h" 2>/dev/null
    rm -f "$GADGET_DIR/functions/uvc.usb0/streaming/class/ss/h" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/streaming/uncompressed/u/360p" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/streaming/uncompressed/u" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/streaming/header/h" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/streaming/class/fs" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/streaming/class/hs" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/streaming/class/ss" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0/control/header/h" 2>/dev/null
    rmdir "$GADGET_DIR/functions/uvc.usb0" 2>/dev/null
    rmdir "$GADGET_DIR/configs/c.1/strings/0x409" 2>/dev/null
    rmdir "$GADGET_DIR/configs/c.1" 2>/dev/null
    rmdir "$GADGET_DIR/strings/0x409" 2>/dev/null
    rmdir "$GADGET_DIR" 2>/dev/null
}

# 已配置过则直接重新绑定；否则从零创建
if [ -d "$GADGET_DIR/functions/uvc.usb0" ] && [ -e "$GADGET_DIR/configs/c.1/uvc.usb0" ]; then
    log "reuse existing UVC gadget: $GADGET_DIR"
else
    cleanup_gadget
    mkdir -p "$GADGET_DIR" || fail "cannot create $GADGET_DIR"
    cd "$GADGET_DIR" || fail "cannot enter $GADGET_DIR"

    echo 0x1d6b > idVendor
    echo 0x0102 > idProduct
    echo 0x0100 > bcdDevice
    echo 0x0200 > bcdUSB

    mkdir -p strings/0x409
    echo "SM13UVC0001" > strings/0x409/serialnumber
    echo "Sophgo" > strings/0x409/manufacturer
    echo "SM13 UVC Camera" > strings/0x409/product

    mkdir -p functions/uvc.usb0
    mkdir -p functions/uvc.usb0/control/header/h
    ln -s functions/uvc.usb0/control/header/h functions/uvc.usb0/control/class/fs/h
    ln -s functions/uvc.usb0/control/header/h functions/uvc.usb0/control/class/ss/h

    # 640x480 YUYV 30fps
    mkdir -p functions/uvc.usb0/streaming/uncompressed/u/360p
    F=functions/uvc.usb0/streaming/uncompressed/u/360p
    echo 640 > $F/wWidth
    echo 480 > $F/wHeight
    echo 614400 > $F/dwMaxVideoFrameBufferSize
    echo 333333 > $F/dwDefaultFrameInterval
    printf "333333\n" > $F/dwFrameInterval
    echo 147840000 > $F/dwMinBitRate
    echo 147840000 > $F/dwMaxBitRate

    mkdir -p functions/uvc.usb0/streaming/header/h
    ln -s functions/uvc.usb0/streaming/uncompressed/u functions/uvc.usb0/streaming/header/h/u
    mkdir -p functions/uvc.usb0/streaming/class/fs
    ln -s functions/uvc.usb0/streaming/header/h functions/uvc.usb0/streaming/class/fs/h
    mkdir -p functions/uvc.usb0/streaming/class/hs
    ln -s functions/uvc.usb0/streaming/header/h functions/uvc.usb0/streaming/class/hs/h
    mkdir -p functions/uvc.usb0/streaming/class/ss
    ln -s functions/uvc.usb0/streaming/header/h functions/uvc.usb0/streaming/class/ss/h

    mkdir -p configs/c.1
    echo 250 > configs/c.1/MaxPower
    ln -s functions/uvc.usb0 configs/c.1/
fi

if [ "$(cat "$GADGET_DIR/UDC" 2>/dev/null)" != "$USB0_ADDR" ]; then
    echo "$USB0_ADDR" > "$GADGET_DIR/UDC" 2>/dev/null || fail "failed to bind UVC gadget to $USB0_ADDR"
fi
sleep 1

[ -d "$GADGET_DIR/functions/uvc.usb0" ] || fail "UVC function missing"
[ "$(cat "$GADGET_DIR/UDC" 2>/dev/null)" = "$USB0_ADDR" ] || fail "UVC gadget not bound to USB0"

VIDEO_DEV=
for n in /sys/class/video4linux/video*/name; do
    [ -f "$n" ] || continue
    if [ "$(cat "$n" 2>/dev/null)" = "$VIDEO_NAME" ]; then
        VIDEO_DEV="/dev/$(basename "$(dirname "$n")")"
        break
    fi
done
[ -n "$VIDEO_DEV" ] || fail "UVC video device ($VIDEO_NAME) not created"

STATE=$(cat "/sys/class/udc/$USB0_ADDR/state" 2>/dev/null)
log "UVC gadget bound to USB0, video=$VIDEO_DEV, UDC state=$STATE"
if [ "$STATE" = "not attached" ]; then
    log "NOTE: USB0 未接 USB host；接到 PC 后 UDC state 会变为 configured，PC 侧应出现 UVC 摄像头"
fi
log "OK"
exit 0
