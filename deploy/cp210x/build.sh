#!/bin/bash
# 重新编译 cp210x.ko（内核或盒子变化时用）
# 依赖：cv84x2_sdk 的 linux_5.10 源码、aarch64 交叉工具链、能免密/带密码 ssh 到盒子
set -e

BOX=${BOX:-linaro@10.80.40.68}
SRC=${SRC:-/media/sophgo/xiaohao.liu/cv84x2_sdk/linux_5.10}
CC=${CC:-/media/sophgo/xiaohao.liu/cv84x2_sdk/host-tools/gcc/gcc-linaro-6.3.1-2017.05-x86_64_aarch64-linux-gnu/bin/aarch64-linux-gnu-}
OUT=${OUT:-/tmp/kbuild}

KVER=$(ssh "$BOX" uname -r)
COMMIT=${KVER#5.10.4-}
COMMIT=${COMMIT%-sophon-custom}
echo "盒子内核: $KVER  ->  源码 commit: $COMMIT"

rm -rf "$OUT"; mkdir -p "$OUT"
git -C "$SRC" archive "$COMMIT" | tar -x -C "$OUT"
cd "$OUT"

sed -i "s/^EXTRAVERSION = .*/EXTRAVERSION = -$COMMIT/" Makefile
ssh "$BOX" 'zcat /proc/config.gz' > .config
scripts/config --module USB_SERIAL_CP210X
scripts/config --set-str LOCALVERSION "-sophon-custom"
# 该内核没有导出 __stack_chk_guard，必须关掉 stack protector
scripts/config --disable STACKPROTECTOR --disable STACKPROTECTOR_STRONG --disable STACKPROTECTOR_PER_TASK

make ARCH=arm64 CROSS_COMPILE="$CC" olddefconfig
make ARCH=arm64 CROSS_COMPILE="$CC" modules_prepare -j"$(nproc)"
make ARCH=arm64 CROSS_COMPILE="$CC" M=drivers/usb/serial modules \
     KBUILD_MODPOST_WARN=1 KCFLAGS=-fno-stack-protector -j"$(nproc)"

cp drivers/usb/serial/cp210x.ko "$(dirname "$0")/cp210x.ko"
echo "完成: $(dirname "$0")/cp210x.ko"
modinfo -F vermagic "$(dirname "$0")/cp210x.ko"
