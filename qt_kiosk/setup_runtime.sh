#!/usr/bin/env bash
#
# Prepare an SE9 (Ubuntu 22.04) runtime for the Qt WebEngine kiosk.
#
# This installs only runtime packages, CJK fonts, and input permissions.
# It does NOT install compilers or Qt development packages; build the binary
# on the build server with build_aarch64.sh.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
KIOSK_USER="${KIOSK_USER:-linaro}"

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root: sudo $0" >&2
  exit 1
fi

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  libqt5webenginewidgets5 \
  libgl1-mesa-dri \
  fonts-noto-cjk

install -m 0644 "$SCRIPT_DIR/99-cjk-fonts.conf" /etc/fonts/conf.d/99-cjk-fonts.conf
fc-cache -f

if id "$KIOSK_USER" >/dev/null 2>&1; then
  usermod -aG input "$KIOSK_USER"
else
  echo "warning: user $KIOSK_USER does not exist; add it to the input group manually" >&2
fi

echo
echo "runtime prepared for $KIOSK_USER"
echo "  fonts: $(fc-match sans-serif:lang=zh)"
echo "  input: $(ls /dev/input/event* 2>/dev/null || echo 'no event device')"
echo
echo "Restart the kiosk service after re-login/group change:"
echo "  sudo systemctl restart product-test-ui.service"
