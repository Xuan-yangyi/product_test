#!/bin/bash

# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi
# SE13 eMMC 分区检查
# 依据 data/SE13_test_files/README.md：p5(root-rw) >= 6GB，p6(data) >= 15GB。
# 缺分区、容量读不到、容量不足都必须 FAIL，不能 WARN 后继续 PASS。
date

fail() {
    echo "FAIL: $*"
    echo "QA_FAIL_EMMC"
    exit 1
}

check_part() {
    label="$1"
    part="$2"
    min_mb="$3"
    dev="/dev/$part"
    sys="/sys/class/block/$part"

    [ -b "$dev" ] || fail "$dev 不存在（$label）"
    sectors=$(cat "$sys/size" 2>/dev/null)
    case "$sectors" in
        ''|*[!0-9]*) fail "无法读取 $part 容量（$sys/size）" ;;
    esac
    size_mb=$((sectors / 2048))
    echo "$part($label): ${size_mb}MB，要求 >= ${min_mb}MB"
    [ "$size_mb" -ge "$min_mb" ] || \
        fail "$part($label) 容量不足：${size_mb}MB < ${min_mb}MB"
}

check_part "root-rw" "mmcblk0p5" 6144
check_part "data" "mmcblk0p6" 15360

date
echo "QA_PASS_EMMC"
