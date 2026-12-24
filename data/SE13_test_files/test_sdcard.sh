#!/bin/sh
# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' sh "$0" "$@"
    exit $?
fi

# SE13 SD 卡检测/读写测试
#
# 识别 /sys/block/mmcblk*/device/type == "SD" 的块设备（eMMC 是 "MMC"），
# 然后:
#   1. 读取容量/型号
#   2. 原始读 1MB（确认块设备可读）
#   3. 有可挂载分区时，挂载后写 4MB 随机数据 -> sync -> 丢缓存 -> 回读 md5
#   4. 没有可挂载文件系统时，仅做原始读，标记为 PASS（raw read only）
#
# 不格式化卡，不破坏已有数据；测试文件用完即删。

TEST_MODULE=SDCARD
PASS_FLAG=OK
FAIL_FLAG=FAIL
RAW_FILE=/tmp/sd_raw_probe.bin
WRITE_FILE=/tmp/sd_write_src.bin
READ_FILE=/tmp/sd_read_back.bin
MNT=/tmp/sdcard_mnt
TEST_FILE=se13_sdtest_$$.bin
MOUNTED_BY_US=0
CUR_MNT=

cleanup() {
    [ -n "$MNT" ] && [ -f "$MNT/$TEST_FILE" ] && rm -f "$MNT/$TEST_FILE" 2>/dev/null
    [ "$MOUNTED_BY_US" = "1" ] && umount "$MNT" 2>/dev/null
    rm -f "$RAW_FILE" "$WRITE_FILE" "$READ_FILE" 2>/dev/null
}
trap cleanup EXIT

fail() { echo "FAIL: $*"; cleanup; echo "$FAIL_FLAG"; exit 1; }

echo "=== SE13 SD Card Test ==="

SD=
for d in /sys/block/mmcblk*; do
    [ -d "$d" ] || continue
    [ "$(cat "$d/device/type" 2>/dev/null)" = "SD" ] || continue
    [ "$(cat "$d/size" 2>/dev/null)" -gt 0 ] 2>/dev/null || continue
    SD=$(basename "$d")
    break
done
[ -n "$SD" ] || fail "未检测到 SD 卡（/sys/block/mmcblk*/device/type=SD）"

DEV="/dev/$SD"
SECTORS=$(cat "/sys/block/$SD/size" 2>/dev/null)
MODEL=$(cat "/sys/block/$SD/device/name" 2>/dev/null)
SIZE_MB=$((SECTORS / 2048))
echo "card: $DEV model=${MODEL:-unknown} size=${SIZE_MB}MB"

# raw read
dd if="$DEV" of="$RAW_FILE" bs=1M count=1 2>/dev/null || fail "SD 卡原始读取失败"
[ -s "$RAW_FILE" ] || fail "SD 卡原始读取为空"
echo "raw read 1MB: OK"

PART=
for p in "${DEV}"p*; do
    [ -b "$p" ] && { PART="$p"; break; }
done

if [ -z "$PART" ]; then
    echo "no partition found, raw read only"
    echo "OK"
    exit 0
fi

FSTYPE=$(blkid -o value -s TYPE "$PART" 2>/dev/null)
echo "partition: $PART fstype=${FSTYPE:-unknown}"

CUR_MNT=$(findmnt -n -o TARGET "$PART" 2>/dev/null | head -1)
if [ -n "$CUR_MNT" ]; then
    MNT="$CUR_MNT"
    echo "already mounted at $MNT"
else
    mkdir -p "$MNT"
    if ! mount -t "${FSTYPE:-auto}" -o rw,umask=000 "$PART" "$MNT" 2>/dev/null; then
        echo "WARN: 无法挂载 $PART（fstype=${FSTYPE:-unknown}），仅做原始读"
        echo "OK"
        exit 0
    fi
    MOUNTED_BY_US=1
    echo "mounted at $MNT"
fi

# write 4MB
dd if=/dev/urandom of="$WRITE_FILE" bs=1M count=4 2>/dev/null || fail "生成测试数据失败"
cp "$WRITE_FILE" "$MNT/$TEST_FILE" || fail "写入 SD 卡失败（只读/满/挂载选项）"
sync
SRC_MD5=$(md5sum "$WRITE_FILE" | awk '{print $1}')

# drop cache so the readback really comes from the card
sync
echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
cp "$MNT/$TEST_FILE" "$READ_FILE" || fail "从 SD 卡回读失败"
sync
DST_MD5=$(md5sum "$READ_FILE" | awk '{print $1}')

echo "write md5:  $SRC_MD5"
echo "readback md5: $DST_MD5"
[ "$SRC_MD5" = "$DST_MD5" ] || fail "SD 卡回读数据不一致"

rm -f "$MNT/$TEST_FILE" 2>/dev/null
sync
if [ "$MOUNTED_BY_US" = "1" ]; then
    umount "$MNT" 2>/dev/null
    MOUNTED_BY_US=0
fi

echo "SD write/readback 4MB: OK"
echo "OK"
exit 0
