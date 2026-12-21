#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# SM13 USB 检查（两个口都 host + U 盘自动挂载）
#
# USB0 = 39170000.usb -> host
# USB1 = 391f0000.usb -> host
#
# 判据:
#   1. 两个 controller 都能切到 host
#   2. USB0、USB1 各自枚举到一个 USB storage 设备
#   3. 对应分区被 udev automount.sh 自动挂载到 /media/storage-*
#
# 自动挂载由 /etc/udev/rules.d/98-hd-mount.rules -> /sbin/automount.sh 完成。

USB0_ADDR=39170000.usb
USB1_ADDR=391f0000.usb
DEBUGFS_USB=/sys/kernel/debug/usb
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

set_host_mode() {
    _addr="$1"
    if [ ! -f "$DEBUGFS_USB/$_addr/mode" ]; then
        add_result "$_addr host 模式" "FAIL" "debugfs mode 接口不存在"
        return 1
    fi
    [ "$(cat "$DEBUGFS_USB/$_addr/mode" 2>/dev/null)" = "host" ] || \
        echo host > "$DEBUGFS_USB/$_addr/mode" 2>/dev/null
    if [ "$(cat "$DEBUGFS_USB/$_addr/mode" 2>/dev/null)" = "host" ]; then
        add_result "$_addr host 模式" "PASS" ""
        return 0
    fi
    add_result "$_addr host 模式" "FAIL" "无法切到 host"
    return 1
}

# 找某个 controller 下已自动挂载的 USB 分区
# 输出: "<sdX> <mountpoint>"；找到一个就返回 0
find_mounted_usb_disk() {
    _ctrl="$1"
    for _d in /sys/block/sd*; do
        [ -d "$_d" ] || continue
        _dev=$(basename "$_d")
        [ "$(lsblk -dno TRAN "/dev/$_dev" 2>/dev/null)" = "usb" ] || continue
        _path=$(readlink -f "$_d/device" 2>/dev/null)
        case "$_path" in
            *"$_ctrl"*) ;;
            *) continue ;;
        esac
        for _p in /dev/${_dev}*; do
            [ -b "$_p" ] || continue
            _mnt=$(findmnt -n -o TARGET -S "$_p" 2>/dev/null | head -1)
            case "$_mnt" in
                /media/storage-*) echo "$_dev $_mnt"; return 0 ;;
            esac
        done
    done
    return 1
}

# 找某个 controller 下是否检测到 USB 盘（不一定已挂载）
find_usb_disk() {
    _ctrl="$1"
    for _d in /sys/block/sd*; do
        [ -d "$_d" ] || continue
        _dev=$(basename "$_d")
        [ "$(lsblk -dno TRAN "/dev/$_dev" 2>/dev/null)" = "usb" ] || continue
        _path=$(readlink -f "$_d/device" 2>/dev/null)
        case "$_path" in
            *"$_ctrl"*) echo "$_dev"; return 0 ;;
        esac
    done
    return 1
}

echo "=== SM13 USB Test (both host + U-disk auto-mount) ==="
echo "USB0=$USB0_ADDR (host)  USB1=$USB1_ADDR (host)"
echo

# 1. 两个口都切 host
MODE0_OK=0; MODE1_OK=0
set_host_mode "$USB0_ADDR" && MODE0_OK=1
set_host_mode "$USB1_ADDR" && MODE1_OK=1
sleep 1

# 2. 等待两个 controller 各自出现已自动挂载的 USB 盘
RES0=
RES1=
WAIT=0
while [ "$WAIT" -lt 60 ]; do
    [ -z "$RES0" ] && RES0=$(find_mounted_usb_disk "$USB0_ADDR")
    [ -z "$RES1" ] && RES1=$(find_mounted_usb_disk "$USB1_ADDR")
    [ -n "$RES0" ] && [ -n "$RES1" ] && break
    sleep 0.5
    WAIT=$((WAIT + 1))
done

# 3. 判定每个口
check_port() {
    _addr="$1"; _res="$2"; _label="$3"
    if [ -n "$_res" ]; then
        set -- $_res
        add_result "$_label U盘自动挂载" "PASS" "/dev/$1 -> $2"
        return 0
    fi
    _dev=$(find_usb_disk "$_addr")
    if [ -n "$_dev" ]; then
        add_result "$_label U盘自动挂载" "FAIL" "检测到 /dev/$_dev 但未自动挂载到 /media/storage-*"
    else
        add_result "$_label U盘自动挂载" "FAIL" "未检测到 USB 存储设备"
    fi
    return 1
}

PORT0_OK=0; PORT1_OK=0
check_port "$USB0_ADDR" "$RES0" "USB0" && PORT0_OK=1
check_port "$USB1_ADDR" "$RES1" "USB1" && PORT1_OK=1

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
