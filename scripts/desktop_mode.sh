#!/usr/bin/env bash
#
# 切换/查看桌面形态：web（浏览器） / kiosk（Qt WebEngine + Vue） / native（纯 Qt）
# 详见 docs/desktop-modes.md
#
#   sudo scripts/desktop_mode.sh status
#   sudo scripts/desktop_mode.sh web
#   sudo scripts/desktop_mode.sh kiosk
#   sudo scripts/desktop_mode.sh native
#
set -euo pipefail

BACKEND=product-test
MEDIAMTX=product-test-mediamtx
KIOSK=product-test-ui
NATIVE=product-test-console
VENDOR=SophonHDMI

usage() {
  cat <<EOF
用法: sudo $0 {status|web|kiosk|native}

  status   显示后端/显示服务和当前 HDMI 归属
  web      确保后端+mediamtx 运行，打印浏览器访问地址（不占 HDMI）
  kiosk    HDMI 切到 Qt WebEngine kiosk（Qt 壳 + Vue）
  native   HDMI 切到纯 Qt 控制台

kiosk/native 互斥；两者都会停用 SophonHDMI.service。
EOF
}

unit_present() { systemctl cat "$1.service" >/dev/null 2>&1; }
active_of() { systemctl is-active "$1.service" 2>/dev/null || true; }
enabled_of() { systemctl is-enabled "$1.service" 2>/dev/null || true; }

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "请使用 sudo 运行: sudo $0 $MODE" >&2
    exit 1
  fi
}

web_urls() {
  if command -v ip >/dev/null 2>&1; then
    ip -4 -o addr show scope global 2>/dev/null |
      awk '$2 !~ /^docker/ {split($4, a, "/"); print "http://" a[1] ":8099/"}'
  else
    hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' |
      sed 's|^|http://|; s|$|:8099/|'
  fi
}

start_backend() {
  if ! unit_present "$BACKEND"; then
    echo "未安装 $BACKEND.service，请先执行 install.sh" >&2
    exit 1
  fi
  systemctl start "$BACKEND.service"
  if unit_present "$MEDIAMTX"; then
    systemctl start "$MEDIAMTX.service" || true
  fi
}

print_hdmi_owner() {
  if [ "$(active_of "$KIOSK")" = "active" ]; then
    echo "HDMI: kiosk（Qt WebEngine + Vue）"
  elif [ "$(active_of "$NATIVE")" = "active" ]; then
    echo "HDMI: native（纯 Qt 控制台）"
  elif [ "$(active_of "$VENDOR")" = "active" ]; then
    echo "HDMI: 厂商 SophonHDMI"
  else
    echo "HDMI: 无本地显示客户端"
  fi
}

status() {
  printf "%-26s %-10s %s\n" "UNIT" "ACTIVE" "ENABLED"
  for unit in "$BACKEND" "$MEDIAMTX" "$KIOSK" "$NATIVE" "$VENDOR"; do
    printf "%-26s %-10s %s\n" "$unit" "$(active_of "$unit")" \
      "$(enabled_of "$unit")"
  done
  echo
  echo "Web:  $(web_urls | head -3 | tr '\n' ' ')"
  print_hdmi_owner
}

web() {
  require_root
  start_backend
  echo "Web 模式已就绪（不占用 HDMI）："
  web_urls
}

kiosk() {
  require_root
  if ! unit_present "$KIOSK"; then
    echo "未安装 $KIOSK.service。" >&2
    echo "请执行 install.sh --with-kiosk，或按 qt_kiosk/README.md 安装。" >&2
    exit 1
  fi
  systemctl disable --now "$NATIVE.service" >/dev/null 2>&1 || true
  systemctl disable --now "$VENDOR.service" >/dev/null 2>&1 || true
  start_backend
  systemctl enable "$KIOSK.service" >/dev/null
  systemctl restart "$KIOSK.service"
  echo "HDMI 已切换到 kiosk（Qt WebEngine + Vue）。"
  echo "日志: /data/product_test/log/product-test-ui.log"
}

native() {
  require_root
  if ! unit_present "$NATIVE"; then
    echo "未安装 $NATIVE.service。" >&2
    echo "请按 qt_console/README.md 安装 unit 并部署二进制。" >&2
    exit 1
  fi
  systemctl disable --now "$KIOSK.service" >/dev/null 2>&1 || true
  systemctl disable --now "$VENDOR.service" >/dev/null 2>&1 || true
  start_backend
  systemctl enable "$NATIVE.service" >/dev/null
  systemctl restart "$NATIVE.service"
  echo "HDMI 已切换到 native（纯 Qt 控制台）。"
  echo "日志: /data/product_test/log/product-test-console.log"
}

MODE="${1:-status}"
case "$MODE" in
  status) status ;;
  web) web ;;
  kiosk) kiosk ;;
  native) native ;;
  -h|--help|help) usage ;;
  *) usage; exit 2 ;;
esac
