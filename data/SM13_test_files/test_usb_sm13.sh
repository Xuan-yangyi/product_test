#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# SM13 USB 接口测试
#
# SM13 的 USB 角色与 SE13 不同:
#   USB0 = 39170000.usb -> device，配置为 UVC 虚拟摄像头
#   USB1 = 391f0000.usb -> host，接 U 盘/键鼠等外设
#
# 因此本脚本检查:
#   1. USB0 处于 device 模式，UVC gadget 已配置并绑定 UDC
#   2. USB1 处于 host 模式
#   3. lsusb 控制器可用
#   4. USB1 上枚举到的外设（没有外设时 SKIP，不再误判 FAIL）
#   5. 如有 U 盘则做存储检测（没有 U 盘时 SKIP）

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
USB0_ADDR=39170000.usb
USB1_ADDR=391f0000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
GADGET_DIR=/sys/kernel/config/usb_gadget/sm13_uvc
VIDEO_NAME=dwc3-gadget
TEST_MODULE=USB

PASS_CNT=0
FAIL_CNT=0
SKIP_CNT=0

add_result() {
    _name="$1"; _status="$2"; _reason="$3"
    case "$_status" in
        PASS) PASS_CNT=$((PASS_CNT + 1)); echo "  [PASS] $_name" ;;
        FAIL) FAIL_CNT=$((FAIL_CNT + 1)); echo "  [FAIL] $_name — $_reason" ;;
        SKIP) SKIP_CNT=$((SKIP_CNT + 1)); echo "  [SKIP] $_name — $_reason" ;;
    esac
}

find_uvc_video() {
    for n in /sys/class/video4linux/video*/name; do
        [ -f "$n" ] || continue
        if [ "$(cat "$n" 2>/dev/null)" = "$VIDEO_NAME" ]; then
            echo "/dev/$(basename "$(dirname "$n")")"
            return 0
        fi
    done
    return 1
}

echo "=== SM13 USB Test ==="
echo "USB0=$USB0_ADDR (device/UVC)  USB1=$USB1_ADDR (host)"
echo

# --- 1. USB0 device ---
if [ ! -f "$DEBUGFS_USB/$USB0_ADDR/mode" ]; then
    add_result "USB0 device 模式" "FAIL" "debugfs mode 接口不存在"
else
    [ "$(cat "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null)" = "device" ] || \
        echo device > "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null
    if [ "$(cat "$DEBUGFS_USB/$USB0_ADDR/mode" 2>/dev/null)" = "device" ]; then
        add_result "USB0 device 模式" "PASS" ""
    else
        add_result "USB0 device 模式" "FAIL" "无法切到 device"
    fi
fi

# --- 2. USB1 host ---
if [ ! -f "$DEBUGFS_USB/$USB1_ADDR/mode" ]; then
    add_result "USB1 host 模式" "FAIL" "debugfs mode 接口不存在"
else
    [ "$(cat "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null)" = "host" ] || \
        echo host > "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null
    if [ "$(cat "$DEBUGFS_USB/$USB1_ADDR/mode" 2>/dev/null)" = "host" ]; then
        add_result "USB1 host 模式" "PASS" ""
    else
        add_result "USB1 host 模式" "FAIL" "无法切到 host"
    fi
fi

# --- 3. UVC gadget ---
if [ ! -d "$GADGET_DIR/functions/uvc.usb0" ] || \
   [ "$(cat "$GADGET_DIR/UDC" 2>/dev/null)" != "$USB0_ADDR" ]; then
    if [ -x "$SCRIPT_DIR/test_usb_uvc.sh" ]; then
        sh "$SCRIPT_DIR/test_usb_uvc.sh" --quiet >/tmp/sm13_uvc_setup.log 2>&1
    fi
fi
if [ -d "$GADGET_DIR/functions/uvc.usb0" ] && \
   [ "$(cat "$GADGET_DIR/UDC" 2>/dev/null)" = "$USB0_ADDR" ]; then
    UVC_VIDEO=$(find_uvc_video)
    if [ -n "$UVC_VIDEO" ]; then
        add_result "USB0 UVC gadget" "PASS" "$UVC_VIDEO"
    else
        add_result "USB0 UVC gadget" "FAIL" "UVC 已绑定但未生成 $VIDEO_NAME 视频节点"
    fi
else
    add_result "USB0 UVC gadget" "FAIL" "UVC gadget 未配置或未绑定 UDC"
fi

# --- 4. 控制器 ---
if lsusb >/dev/null 2>&1; then
    add_result "USB 控制器" "PASS" ""
else
    add_result "USB 控制器" "FAIL" "lsusb 不可用"
fi

# --- 5. USB1 外设枚举 ---
DEVS=$(lsusb 2>/dev/null | grep -v "root hub")
if [ -n "$DEVS" ]; then
    N=$(echo "$DEVS" | wc -l)
    add_result "USB1 外设枚举" "PASS" "${N} 个设备"
else
    add_result "USB1 外设枚举" "SKIP" "未接 USB 外设（仅 root hub）"
fi

# --- 6. U 盘存储 ---
REMOVABLE=
for f in /sys/block/sd*/removable; do
    [ -f "$f" ] || continue
    [ "$(cat "$f" 2>/dev/null)" = "1" ] || continue
    REMOVABLE=$(echo "$f" | cut -d'/' -f4)
    break
done
if [ -n "$REMOVABLE" ]; then
    add_result "USB 存储检测" "PASS" "/dev/$REMOVABLE"
elif lsblk -o NAME,TYPE,TRAN 2>/dev/null | grep -qw usb; then
    add_result "USB 存储检测" "PASS" "lsblk 检测到 usb 设备"
else
    add_result "USB 存储检测" "SKIP" "未插 U 盘"
fi

echo
echo "----------------------------------------------"
echo "  PASS:$PASS_CNT  FAIL:$FAIL_CNT  SKIP:$SKIP_CNT"
echo "----------------------------------------------"

if [ "$FAIL_CNT" -gt 0 ]; then
    echo "QA_FAIL_USB: ${FAIL_CNT}项失败"
    exit 1
fi
echo "QA_PASS_USB"
exit 0
