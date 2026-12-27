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
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

echo "[package] 版本=$VERSION 架构=$ARCH Python=cp$PYVER"

# 1. 用目标平台和 ABI 解析整套依赖。缓存可混存多个架构，包里只带本次解析选中的文件。
mkdir -p "$WHEELS" "$STAGE/deploy"
# pip 的 --python-version 只约束 wheel / Requires-Python。高版本构建机按本机
# python_version 解析 anyio 条件依赖，给 Python 3.10 打包时会漏掉 exceptiongroup。
target_deps=()
case "$PYVER" in
    38|39|310) target_deps+=("exceptiongroup>=1.0.2") ;;
esac
resolve_wheels() {
    python3 -m pip download --only-binary=:all: --find-links "$WHEELS" \
        --platform "$PLATFORM" --python-version "$PYVER" --implementation cp \
        --abi "cp${PYVER}" -r "$ROOT/backend/requirements.txt" "${target_deps[@]}" "$@"
}
if resolve_wheels --no-index -d "$STAGE/cached" >"$STAGE/cache.log" 2>&1; then
    echo "[package] 复用匹配的离线依赖"
    mv "$STAGE/cached" "$STAGE/deploy/wheels"
else
    echo "[package] 缓存不完整，下载目标架构的依赖"
    resolve_wheels -d "$STAGE/deploy/wheels"
    cp "$STAGE/deploy/wheels/"*.whl "$WHEELS/"
fi

# 2. MediaMTX 本地包
if ! tar -tzf "$MTX" >/dev/null 2>&1; then
    echo "[package] 下载 MediaMTX ${MTX_VER} ${ARCH}"
    URL="https://github.com/bluenviron/mediamtx/releases/download/${MTX_VER}/mediamtx_${MTX_VER}_linux_${ARCH}.tar.gz"
    curl -fL --retry 3 -o "$STAGE/mediamtx.tar.gz" "$URL"
    tar -tzf "$STAGE/mediamtx.tar.gz" >/dev/null
    mv "$STAGE/mediamtx.tar.gz" "$MTX"
else
    echo "[package] 复用已有 MediaMTX 包: $MTX"
fi

# 3. 离线说明
cat > "$STAGE/deploy/OFFLINE_README.txt" <<EOF
离线一键安装包
================

解压后执行：
    sudo ./install.sh --offline

说明：
- Python 依赖从 deploy/wheels 离线安装（cp${PYVER}，${PLATFORM}）
- MediaMTX 使用 deploy/${MTX##*/}
- 不再访问 apt/PyPI/GitHub
- 系统需已安装对应版本的 Python 和 pip，缺 venv 时脚本会回退系统 python
- 固件包需单独放到 data/Firmware/cv84x6/tftp/
EOF

# 4. 打包（排除 git/node_modules/运行时数据/固件/敏感配置）
#    data 下仅分发测试资源，避免打入运行记录、抓拍、数据库、OTA 备份或固件。
resources=()
for item in "$ROOT"/data/{*_test_files,OEM_config_files,audio}; do
    if [ -d "$item" ]; then
        resources+=("${item#"$ROOT"/}")
    fi
done
TMP_OUT="$STAGE/$NAME"
echo "[package] 创建 $NAME"
tar -czf "$TMP_OUT" -C "$ROOT" \
    --exclude=.git --exclude=node_modules --exclude=.venv --exclude=.pytest_cache --exclude=.ruff_cache \
    --exclude=__pycache__ --exclude='*.pyc' \
    --exclude='./log' --exclude='./data' --exclude='./sn_monitor/data' --exclude=backups --exclude='./cfg/runtime' \
    --exclude='./deploy/wheels' --exclude='./deploy/mediamtx_*' --exclude='./deploy/OFFLINE_README.txt' \
    --exclude='cfg/ai_config.json*' --exclude='cfg/webserver.env*' --exclude='cfg/idh_config.json*' \
    --exclude='cfg/storage_config.json*' --exclude='cfg/mariadb.cfg' --exclude='cfg/mes.cfg' \
    --exclude='oem_cfg_data/*.csv' \
    --exclude='dist_offline' --exclude='dist_ota' --exclude='product_test_offline_*.tar.gz' \
    . "${resources[@]}" "deploy/${MTX##*/}" \
    -C "$STAGE" deploy/wheels deploy/OFFLINE_README.txt
mv -f "$TMP_OUT" "$OUT"

ls -lh "$OUT"
sha256sum "$OUT"
echo
echo "离线包已生成: $OUT"
echo "目标机器上: tar -xzf $(basename "$OUT") -C /data/product_test && cd /data/product_test && sudo ./install.sh --offline"
