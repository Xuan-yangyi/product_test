#!/usr/bin/env bash
# 构建软件 OTA 升级包
#
# 用法：
#   ./scripts/package_ota.sh                 # 使用仓库 VERSION
#   ./scripts/package_ota.sh 2.2.1           # 覆盖包内版本（用于联调测试）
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
for item in VERSION install.sh backend frontend/dist docs data/audio \
            data/SM13_test_files data/SE13_test_files scripts; do
    mkdir -p "$STAGE/pkg/$(dirname "$item")"
    cp -a "$item" "$STAGE/pkg/$item"
done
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
  "notes": "产测平台软件升级：工单任务、TFTP 文件进度、OEM 校验、eth0/eth1 检测、多失败语音、OTA 自升级。",
  "released_at": "$(date +%F)"
}
EOF
echo "OTA 包: $PKG"
ls -lh "$PKG"
echo "SHA256: $SHA"
echo "清单: $OUT/product_test_update.json"
