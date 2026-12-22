#!/usr/bin/env bash
#
# Prepare SE9 runtime for the native Qt console.
# Run as root on the target; it installs only runtime packages and creates
# a dedicated library directory that does NOT shadow the system libdrm/EGL.
#
set -euo pipefail

KIOSK_USER="${KIOSK_USER:-linaro}"
DEST="${DEST:-/data/product_test/qt_console/runtime-libs}"

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root: sudo $0" >&2
  exit 1
fi

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  libqt5widgets5 libqt5network5 libdrm2 fonts-noto-cjk

if id "$KIOSK_USER" >/dev/null 2>&1; then
  usermod -aG input "$KIOSK_USER"
fi

# Prefer the vendor "current/latest" symlinks.
mkdir -p "$DEST"
for f in \
  /opt/sophon/libsophon-current/lib/libbmcv.so \
  /opt/sophon/libsophon-current/lib/libbmlib.so.0 \
  /opt/sophon/libsophon-current/lib/libbmrt.so \
  /opt/sophon/sophon-ffmpeg-latest/lib/libavformat.so.60 \
  /opt/sophon/sophon-ffmpeg-latest/lib/libavcodec.so.60 \
  /opt/sophon/sophon-ffmpeg-latest/lib/libavutil.so.58 \
  /opt/sophon/sophon-ffmpeg-latest/lib/libswscale.so.7 \
  /opt/sophon/sophon-ffmpeg-latest/lib/libswresample.so.4; do
  if [ -e "$f" ]; then
    ln -sf "$f" "$DEST/$(basename "$f")"
  else
    echo "warning: missing $f" >&2
  fi
done

# Reuse the kiosk CJK font preference if it is present.
if [ -f /data/product_test/qt_kiosk/99-cjk-fonts.conf ]; then
  install -m 0644 /data/product_test/qt_kiosk/99-cjk-fonts.conf \
    /etc/fonts/conf.d/99-cjk-fonts.conf
  fc-cache -f
fi

echo
echo "runtime prepared"
echo "  libs: $DEST"
echo "  user: $KIOSK_USER (input group; re-login/restart service)"
