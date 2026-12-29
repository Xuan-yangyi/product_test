#!/usr/bin/env bash
# Launch the console at the panel's preferred mode and derive the Qt scale
# factor so the logical layout stays 1920x1080 on any screen.
#
#   1920x1080 -> 1.000
#   小于 1080p 的面板保持 1.0：EGLFS/LLVMpipe 对 <1 的小数缩放支持不好，
#   会出现文字不渲染、图层错位。小屏由窗口布局压缩/滚动适配。
#   大于 1080p 的面板优先降到 1920x1080（避免 LLVMpipe 合成黑屏）。
#
# 面板首选模式高于 1920x1080 时降到 1920x1080：产测界面的逻辑布局本来就是
# 1080p，而 2560x1440@60 的 TMDS 时钟是 241.5MHz（1080p 只有 148.5MHz），
# LLVMpipe 整屏合成的像素量也大 78%，实测会间歇黑屏。用 PT_SCREEN_MODE=WxH
# 可强制覆盖。
set -euo pipefail
ulimit -c unlimited 2>/dev/null || true

HERE="$(cd "$(dirname "$0")" && pwd)"
BIN="${PT_CONSOLE_BIN:-$HERE/build/product-test-console}"
# 优先使用随包 runtime-libs（与板端 libsophon/ffmpeg 同版本），避免
# root 服务 PATH/LD 配置漂移导致 BMCV 静默退化。
export LD_LIBRARY_PATH="$HERE/runtime-libs:${LD_LIBRARY_PATH:-}"

modes_file=""
mode="${PT_SCREEN_MODE:-}"
# 上电时 HDMI 的 EDID 可能还没就绪：此时 modes 会先给 1024x768 兜底，
# 过一会儿才出现面板真正支持的 1920x1080。这里最多等 8 秒再取。
wait_modes_file() {
  local deadline=$((SECONDS + 8))
  while :; do
    for d in /sys/class/drm/card0-*/; do
      [ "$(cat "$d/status" 2>/dev/null || true)" = "connected" ] || continue
      case "$d" in *HDMI*) ;; *) continue ;; esac
      if [ -s "$d/modes" ]; then
        echo "$d/modes"
        return 0
      fi
    done
    [ "$SECONDS" -ge "$deadline" ] && return 1
    sleep 0.5
  done
}
if [ -z "$mode" ]; then
  if modes_file="$(wait_modes_file)"; then
    # 产测布局按 1920x1080 设计；只要面板支持就优先用它，
    # 不要被 EDID 兜底时的 1024x768 "首选模式" 带偏。
    if grep -qx "1920x1080" "$modes_file" 2>/dev/null; then
      mode="1920x1080"
    else
      mode="$(head -n1 "$modes_file" 2>/dev/null || true)"
    fi
  fi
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
  if (s < 1.0) s = 1.0;
  if (s > 3.0) s = 3.0;
  printf "%.6f", s
}')"

export QT_ENABLE_HIGHDPI_SCALING=1
export QT_AUTO_SCREEN_SCALE_FACTOR=0
export QT_SCALE_FACTOR="$scale"
echo "run_console: panel ${width}x${height}, QT_SCALE_FACTOR=$scale" >&2
exec "$BIN" "$@"
