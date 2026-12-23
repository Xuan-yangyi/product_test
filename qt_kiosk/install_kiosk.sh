#!/usr/bin/env bash
# 在已安装 product_test 的盒子上单独启用 HDMI kiosk
#
# 用法：
#   sudo ./qt_kiosk/install_kiosk.sh                 # 使用 /data/product_test
#   sudo ./qt_kiosk/install_kiosk.sh --root /data/product_test
#   sudo ./qt_kiosk/install_kiosk.sh --offline       # 不联网，仅检查本地运行库
#
# 前提：产品目录里已有 qt_kiosk/prebuilt/product-test-ui（离线包已包含）。
set -euo pipefail

ROOT="/data/product_test"
OFFLINE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="$2"; shift 2 ;;
    --offline) OFFLINE=1; shift ;;
    -h|--help) sed -n '1,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行" >&2; exit 1; }

DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_SRC="$DIR/prebuilt/product-test-ui"
[ -x "$BIN_SRC" ] || BIN_SRC="$DIR/build/product-test-ui"
[ -x "$BIN_SRC" ] || { echo "缺少预编译 product-test-ui: $DIR/prebuilt/" >&2; exit 1; }

mkdir -p "$ROOT/qt_kiosk/build"
install -m 0755 "$BIN_SRC" "$ROOT/qt_kiosk/build/product-test-ui"
BIN="$ROOT/qt_kiosk/build/product-test-ui"

MISSING="$(ldd "$BIN" 2>/dev/null | grep 'not found' || true)"
if [ -n "$MISSING" ]; then
  echo "检测到 Qt WebEngine 运行库缺失:"
  echo "$MISSING" | sed 's/^/  /'
  if [ "$OFFLINE" -eq 0 ]; then
    echo "尝试在线安装 libqt5webenginewidgets5/libgl1-mesa-dri/fonts-noto-cjk ..."
    apt-get update -qq || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libqt5webenginewidgets5 libgl1-mesa-dri fonts-noto-cjk || true
    MISSING="$(ldd "$BIN" 2>/dev/null | grep 'not found' || true)"
  fi
fi
if [ -n "$MISSING" ]; then
  echo "仍缺少运行库，未改动 SophonHDMI。请先安装 libqt5webenginewidgets5。" >&2
  exit 1
fi

if [ -f "$DIR/99-cjk-fonts.conf" ]; then
  install -m 0644 "$DIR/99-cjk-fonts.conf" /etc/fonts/conf.d/99-cjk-fonts.conf
  fc-cache -f >/dev/null 2>&1 || true
fi
id linaro >/dev/null 2>&1 && usermod -aG input linaro || true

sed -e "s|/data/product_test|$ROOT|g" "$DIR/product-test-ui.service" \
  > /etc/systemd/system/product-test-ui.service
systemctl daemon-reload
systemctl disable --now SophonHDMI 2>/dev/null || true
systemctl enable product-test-ui
systemctl restart product-test-ui
sleep 2
if systemctl is-active --quiet product-test-ui; then
  echo "HDMI kiosk 已启动: $ROOT/qt_kiosk/build/product-test-ui"
else
  echo "kiosk 启动失败，查看日志: journalctl -u product-test-ui -n 50 --no-pager" >&2
  systemctl enable --now SophonHDMI 2>/dev/null || true
  exit 1
fi
