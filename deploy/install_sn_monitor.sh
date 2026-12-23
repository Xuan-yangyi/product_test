#!/bin/bash
# 安装/升级 SN 识别监控（已并入 product_test）
set -e
ROOT=/data/product_test

echo "[1/4] 检查 python 依赖"
/usr/bin/python3 -c "import cv2, numpy" >/dev/null 2>&1 || pip3 install opencv-python-headless
python3 -c "import flask" >/dev/null 2>&1 || pip3 install flask

echo "[2/4] 创建数据目录"
mkdir -p "$ROOT/sn_monitor/data/sn_results" "$ROOT/sn_monitor/data/debug"

echo "[3/4] 安装服务单元（先禁用旧的 sn-* 单元）"
for u in sn-monitor sn-monitor-big sn-uploader sn-preview-ffmpeg; do
    systemctl disable --now "$u.service" 2>/dev/null || true
done
for u in monitor uploader preview; do
    sed -e "s|@ROOT@|$ROOT|g" -e "s|@PYTHON@|/usr/bin/python3|g" \
        "$ROOT/deploy/systemd/product-test-sn-$u.service" \
        > "/etc/systemd/system/product-test-sn-$u.service"
done
systemctl daemon-reload

echo "[4/4] 启用并启动"
systemctl enable --now product-test-sn-monitor.service
systemctl enable --now product-test-sn-uploader.service
systemctl enable --now product-test-sn-preview.service
echo "完成：journalctl -u product-test-sn-monitor -f"
