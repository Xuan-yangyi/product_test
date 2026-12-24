#!/bin/sh
# SM13 SD 卡设备节点检测（只检查节点存在，不做读写）
# 平台通过 SSH 以 linaro 执行；需要读取 sysfs，必要时提权
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

echo "=== SM13 SD Card Node Check ==="

SD_NAME=""
for d in /sys/block/mmcblk*; do
    [ -d "$d" ] || continue
    # eMMC 的 device/type 是 MMC，SD 卡是 SD
    [ "$(cat "$d/device/type" 2>/dev/null)" = "SD" ] || continue
    name=$(basename "$d")
    if [ -b "/dev/$name" ]; then
        SD_NAME="$name"
        break
    fi
done

if [ -z "$SD_NAME" ]; then
    echo "FAIL: 未找到 SD 设备节点（/sys/block/mmcblk*/device/type=SD 且 /dev/mmcblkX 存在）"
    echo "FAIL"
    exit 1
fi

DEV="/dev/$SD_NAME"
SECTORS=$(cat "/sys/block/$SD_NAME/size" 2>/dev/null)
MODEL=$(cat "/sys/block/$SD_NAME/device/name" 2>/dev/null)
if [ -n "$SECTORS" ] && [ "$SECTORS" -gt 0 ] 2>/dev/null; then
    SIZE_MB=$((SECTORS / 2048))
else
    SIZE_MB=0
fi

echo "SD device node: $DEV"
echo "model: ${MODEL:-unknown}"
echo "size: ${SIZE_MB}MB"
echo "OK"
exit 0
