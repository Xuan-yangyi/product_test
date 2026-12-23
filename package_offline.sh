#!/usr/bin/env bash
# 构建离线一键安装包
#
# 用法：
#   ./package_offline.sh                # 默认 arm64v8（SE9/aarch64）
#   ./package_offline.sh amd64          # x86_64
#   PYVER=310 ./package_offline.sh      # 指定 Python ABI（默认 cp310）
#
# 产物：
#   product_test_offline_<commit>_<arch>.tar.gz
# 解压后执行：
#   sudo ./install.sh --offline
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
ARCH="${1:-arm64v8}"
PYVER="${PYVER:-310}"
case "$ARCH" in
    arm64v8) PLATFORM=manylinux2014_aarch64 ;;
    amd64)   PLATFORM=manylinux2014_x86_64 ;;
    *) echo "不支持的架构: $ARCH（arm64v8/amd64）" >&2; exit 2 ;;
esac

VERSION="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d)"
WHEELS="$ROOT/deploy/wheels"
MTX_VER=v1.8.0
MTX="$ROOT/deploy/mediamtx_${MTX_VER}_linux_${ARCH}.tar.gz"
NAME="product_test_offline_${VERSION}_${ARCH}.tar.gz"
OUT="$ROOT/$NAME"

echo "[package] 版本=$VERSION 架构=$ARCH Python=cp$PYVER"

# 1. Python wheels（目标架构）
mkdir -p "$WHEELS"
if ! compgen -G "$WHEELS/*.whl" >/dev/null; then
    echo "[package] 下载 Python wheels -> $WHEELS"
    python3 -m pip download -d "$WHEELS" \
        --only-binary=:all: \
        --platform "$PLATFORM" \
        --python-version "$PYVER" \
        --implementation cp \
        --abi "cp${PYVER}" \
        -r "$ROOT/backend/requirements.txt"
else
    echo "[package] 复用已有 wheels: $(ls "$WHEELS"/*.whl | wc -l) 个"
fi

# 2. MediaMTX 本地包
if [ ! -f "$MTX" ]; then
    echo "[package] 下载 MediaMTX ${MTX_VER} ${ARCH}"
    URL="https://github.com/bluenviron/mediamtx/releases/download/${MTX_VER}/mediamtx_${MTX_VER}_linux_${ARCH}.tar.gz"
    curl -fL --retry 3 -o "$MTX" "$URL"
else
    echo "[package] 复用已有 MediaMTX 包: $MTX"
fi

# 3. 离线说明
cat > "$ROOT/deploy/OFFLINE_README.txt" <<'EOF'
离线一键安装包
================

解压后执行：
    sudo ./install.sh --offline

说明：
- Python 依赖从 deploy/wheels 离线安装（cp310，对应目标架构）
- MediaMTX 使用 deploy/mediamtx_v1.8.0_linux_<arch>.tar.gz
- 不再访问 apt/PyPI/GitHub
- 系统需已安装 python3/pip（建议 Python 3.10）；缺 venv 时脚本会回退系统 python
- 固件包需单独放到 data/Firmware/cv84x6/tftp/
EOF

# 4. 打包（排除 git/node_modules/运行时数据/固件/敏感配置）
#    先写到 /tmp，避免 tar 把正在生成的压缩包自身扫进去
TMP_OUT="/tmp/$NAME"
echo "[package] 创建 $NAME"
tar -czf "$TMP_OUT" -C "$ROOT" \
    --exclude=.git --exclude=node_modules --exclude=.venv \
    --exclude=__pycache__ --exclude='*.pyc' \
    --exclude='log/*' --exclude='data/production/*' --exclude='data/results.db' \
    --exclude='data/Firmware' --exclude='backups' \
    --exclude='cfg/ai_config.json' --exclude='cfg/webserver.env' --exclude='cfg/idh_config.json' \
    --exclude='cfg/mariadb.cfg' --exclude='cfg/mes.cfg' --exclude='oem_cfg_data/**/*.csv' \
    --exclude='dist_offline' --exclude='dist_ota' --exclude='product_test_offline_*.tar.gz' \
    .
mv -f "$TMP_OUT" "$OUT"

ls -lh "$OUT"
sha256sum "$OUT"
echo
echo "离线包已生成: $OUT"
echo "目标机器上: tar -xzf $(basename "$OUT") -C /data/product_test && cd /data/product_test && sudo ./install.sh --offline"
