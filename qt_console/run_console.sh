#!/usr/bin/env bash
# Launch the console at the panel's preferred mode and derive the Qt scale
# factor so the logical layout stays 1920x1080 on any screen.
#
#   1920x1080 -> 1.000   2560x1440 -> 1.333   3840x2160 -> 2.000
#   smaller panels keep 1.0 and use the layout's 1280x720 minimum.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BIN="${PT_CONSOLE_BIN:-$HERE/build/product-test-console}"

mode="${PT_SCREEN_MODE:-}"
if [ -z "$mode" ]; then
  for d in /sys/class/drm/card0-*/; do
    [ "$(cat "$d/status" 2>/dev/null || true)" = "connected" ] || continue
    case "$d" in *HDMI*) ;; *) continue ;; esac
    mode="$(head -n1 "$d/modes" 2>/dev/null || true)"
    [ -n "$mode" ] && break
  done
fi

width="${mode%x*}"
height="${mode#*x}"
case "$width" in ''|*[!0-9]*) width=1920 ;; esac
case "$height" in ''|*[!0-9]*) height=1080 ;; esac

scale="$(awk -v w="$width" -v h="$height" 'BEGIN {
  s = w / 1920.0; t = h / 1080.0;
  if (t < s) s = t;
  if (s < 1.0) s = 1.0;
  if (s > 3.0) s = 3.0;
  printf "%.6f", s
}')"

export QT_ENABLE_HIGHDPI_SCALING=1
export QT_AUTO_SCREEN_SCALE_FACTOR=0
export QT_SCALE_FACTOR="$scale"
echo "run_console: panel ${width}x${height}, QT_SCALE_FACTOR=$scale" >&2
exec "$BIN" "$@"
