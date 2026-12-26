#!/usr/bin/env bash
# 构建软件 OTA 升级包
#
# 用法：
#   ./scripts/package_ota.sh                 # 使用仓库 VERSION
#   ./scripts/package_ota.sh 2.2.1           # 覆盖包内版本（用于联调测试）
#
# 要求：先构建 qt_console/dist/product-test-console（aarch64）；
#       可用 PT_CONSOLE_BIN 指定其它二进制，PT_KIOSK_BIN 可选。
#
# 产物：
#   dist_ota/product_test_ota_<version>_arm64v8.tar.gz
#   dist_ota/product_test_update.json
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VER="${1:-$(cat "$ROOT/VERSION" | tr -d '[:space:]')}"
# 发布服务器地址；联调/内网可用 OTA_BASE_URL 覆盖
BASE_URL="${OTA_BASE_URL:-http://123.56.73.173/product-test-ota}"
OUT="$ROOT/dist_ota"
NAME="product_test_ota_${VER}_arm64v8.tar.gz"
PKG="$OUT/$NAME"
STAGE="$(mktemp -d /tmp/pt_ota.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$OUT" "$STAGE/pkg"
cd "$ROOT"

# 原生 Qt 控制台二进制：优先使用调用方显式指定的路径，否则按 dist ->
# dist-bmcv -> build 顺序查找。OTA 必须带上它，否则后端/Web 升级后 HDMI
# 控制台仍是旧 UI。
CONSOLE_BIN="${PT_CONSOLE_BIN:-}"
if [ -z "$CONSOLE_BIN" ]; then
    for cand in "$ROOT/qt_console/dist/product-test-console" \
                "$ROOT/qt_console/dist-bmcv/product-test-console" \
                "$ROOT/qt_console/build/product-test-console"; do
        if [ -x "$cand" ]; then
            CONSOLE_BIN="$cand"
            break
        fi
    done
fi
if [ -z "$CONSOLE_BIN" ] || [ ! -x "$CONSOLE_BIN" ]; then
    echo "缺少 Qt console aarch64 二进制；请先构建 qt_console/dist/product-test-console" >&2
    echo "或用 PT_CONSOLE_BIN=/path/to/product-test-console 指定" >&2
    exit 1
fi

# kiosk 是可选桌面形态：有预编译包就带上，没有不影响原生控制台 OTA。
KIOSK_BIN="${PT_KIOSK_BIN:-}"
if [ -z "$KIOSK_BIN" ]; then
    for cand in "$ROOT/qt_kiosk/prebuilt/product-test-ui" \
                "$ROOT/qt_kiosk/dist/product-test-ui" \
                "$ROOT/qt_kiosk/build/product-test-ui"; do
        if [ -x "$cand" ]; then
            KIOSK_BIN="$cand"
            break
        fi
    done
fi

for item in VERSION install.sh backend frontend/dist docs data/audio \
            data/SM13_test_files data/SE13_test_files scripts; do
    mkdir -p "$STAGE/pkg/$(dirname "$item")"
    cp -a "$item" "$STAGE/pkg/$item"
done

# 只打包二进制和启动辅助文件，不把 qt_console/qt_kiosk 源码带进 OTA。
mkdir -p "$STAGE/pkg/qt_console/build"
cp -a "$CONSOLE_BIN" "$STAGE/pkg/qt_console/build/product-test-console"
for extra in run_console.sh cursor.json; do
    if [ -e "$ROOT/qt_console/$extra" ]; then
        cp -a "$ROOT/qt_console/$extra" "$STAGE/pkg/qt_console/$extra"
    fi
done
if [ -n "$KIOSK_BIN" ] && [ -x "$KIOSK_BIN" ]; then
    mkdir -p "$STAGE/pkg/qt_kiosk/build"
    cp -a "$KIOSK_BIN" "$STAGE/pkg/qt_kiosk/build/product-test-ui"
fi

find "$STAGE/pkg" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$STAGE/pkg" -name '*.pyc' -delete
printf '%s\n' "$VER" > "$STAGE/pkg/VERSION"

tar -czf "$PKG" -C "$STAGE/pkg" .
SHA="$(sha256sum "$PKG" | awk '{print $1}')"
SIZE="$(stat -c %s "$PKG")"
cat > "$OUT/product_test_update.json" <<EOF
{
  "version": "$VER",
  "url": "$BASE_URL/$NAME",
  "sha256": "$SHA",
  "size": $SIZE,
  "notes": "产测平台软件升级：后端/前端/Qt 原生控制台/测试脚本、TFTP 文件进度、OEM 校验、多失败语音、OTA 自升级。",
  "released_at": "$(date +%F)"
}
EOF
echo "OTA 包: $PKG"
ls -lh "$PKG"
echo "SHA256: $SHA"
echo "清单: $OUT/product_test_update.json"
