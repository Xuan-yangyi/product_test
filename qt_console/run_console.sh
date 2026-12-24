#!/usr/bin/env bash
# Launch the console at the panel's preferred mode and derive the Qt scale
# factor so the logical layout stays 1920x1080 on any screen.
#
#   1920x1080 -> 1.000   1366x768 -> 0.711   1280x720 -> 0.667
#   1024x600  -> 0.500（下限），逻辑布局仍是 1920x1080，整体等比缩小。
#   大于 1080p 的面板优先降到 1920x1080（避免 LLVMpipe 合成黑屏），
#   所以 scale 通常不超过 1.0。
#
# 面板首选模式高于 1920x1080 时降到 1920x1080：产测界面的逻辑布局本来就是
# 1080p，而 2560x1440@60 的 TMDS 时钟是 241.5MHz（1080p 只有 148.5MHz），
# LLVMpipe 整屏合成的像素量也大 78%，实测会间歇黑屏。用 PT_SCREEN_MODE=WxH
# 可强制覆盖。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BIN="${PT_CONSOLE_BIN:-$HERE/build/product-test-console}"

modes_file=""
mode="${PT_SCREEN_MODE:-}"
if [ -z "$mode" ]; then
  for d in /sys/class/drm/card0-*/; do
    [ "$(cat "$d/status" 2>/dev/null || true)" = "connected" ] || continue
    case "$d" in *HDMI*) ;; *) continue ;; esac
    modes_file="$d/modes"
    mode="$(head -n1 "$modes_file" 2>/dev/null || true)"
    [ -n "$mode" ] && break
  done
fi

# 首选模式超过 1080p 时，优先用面板 EDID 里的原生 1920x1080
if [ -z "${PT_SCREEN_MODE:-}" ] && [ -n "$modes_file" ] && [ -n "$mode" ]; then
  w="${mode%x*}"
  h="${mode#*x}"
  case "$w" in ''|*[!0-9]*) w=0 ;; esac
  case "$h" in ''|*[!0-9]*) h=0 ;; esac
  if { [ "$w" -gt 1920 ] || [ "$h" -gt 1080 ]; } && grep -qx "1920x1080" "$modes_file"; then
    mode="1920x1080"
  fi
fi

width="${mode%x*}"
height="${mode#*x}"
case "$width" in ''|*[!0-9]*) width=1920 ;; esac
case "$height" in ''|*[!0-9]*) height=1080 ;; esac
mode="${width}x${height}"

# EGLFS 默认直接用显示器首选模式；这里复制一份 KMS 配置并把输出模式钉到
# 算好的 mode，避免"scale 按 1080p 算、实际却跑 1440p"的错配。
kms_src="${QT_QPA_EGLFS_KMS_CONFIG:-$HERE/cursor.json}"
if [ -f "$kms_src" ] && command -v python3 >/dev/null 2>&1; then
  kms_gen="/tmp/pt-console-kms.json"
  if python3 - "$kms_src" "$kms_gen" "$mode" <<'PY'
import json, sys
src, dst, mode = sys.argv[1:4]
with open(src) as f:
    cfg = json.load(f)
for out in cfg.get("outputs", []):
    out["mode"] = mode
with open(dst, "w") as f:
    json.dump(cfg, f)
PY
  then
    export QT_QPA_EGLFS_KMS_CONFIG="$kms_gen"
  fi
fi

scale="$(awk -v w="$width" -v h="$height" 'BEGIN {
  s = w / 1920.0; t = h / 1080.0;
  if (t < s) s = t;
  if (s < 0.5) s = 0.5;
  if (s > 3.0) s = 3.0;
  printf "%.6f", s
}')"

export QT_ENABLE_HIGHDPI_SCALING=1
export QT_AUTO_SCREEN_SCALE_FACTOR=0
export QT_SCALE_FACTOR="$scale"
echo "run_console: panel ${width}x${height}, QT_SCALE_FACTOR=$scale" >&2
exec "$BIN" "$@"
