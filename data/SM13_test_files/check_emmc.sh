#!/bin/bash

# 平台通过 SSH 以 linaro 身份执行；需要 root 的脚本自动提权（sudo 密码固定 linaro）
if [ "$(id -u)" -ne 0 ]; then
    printf 'linaro\n' | sudo -S -p '' bash "$0" "$@"
    exit $?
fi
# SM13 eMMC 分区检查（初版沿用 SE13 的 p5 判定，阈值 6GB）
# 实测 SM13 底板：p5=7.9G(root-rw)、p6=46.1G(/data)
date

size5=$(df -h 2>/dev/null | grep "/dev/mmcblk0p5" | awk '{print $2}')
if [ -n "$size5" ]; then
    size5_num=${size5%G}
    if [ "$(echo "$size5_num < 6" | bc 2>/dev/null || echo 1)" = "1" ]; then
        echo "/dev/mmcblk0p5 partition size error (size=$size5)"
        echo "QA_FAIL_EMMC"; exit 1
    fi
else
    # 分区不存在不能算通过，否则分区表异常会被静默放过
    echo "/dev/mmcblk0p5 not found (unexpected partition table)"
    echo "QA_FAIL_EMMC"; exit 1
fi

date; echo "QA_PASS_EMMC"