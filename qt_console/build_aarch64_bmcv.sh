#!/usr/bin/env bash
#
# Build the native Qt console with the BMCV/DRM video path enabled.
# The SDK is bind-mounted read-only; SE9 is never used as a compiler.
#
# Override SDK_ROOT or the four path variables if the SDK layout differs.
#
set -euo pipefail

cd "$(dirname "$0")"
OUT_DIR="${OUT_DIR:-$PWD/dist-bmcv}"
SDK_ROOT="${SDK_ROOT:-/media/cvitek2/martin.xuan/edge_sdk/sdk2.4}"
DOCKER="${DOCKER:-docker}"

BMCV_INC="${BMCV_INC:-/sdk/libsophon/build/install/libsophon-0.4.16/include}"
BMCV_LIB="${BMCV_LIB:-/sdk/libsophon/build/install/libsophon-0.4.16/lib}"
FFMPEG_INC="${FFMPEG_INC:-/sdk/sophon_media/install/ffmpeg/usr/local/include}"
FFMPEG_LIB="${FFMPEG_LIB:-/sdk/sophon_media/install/ffmpeg/usr/local/lib}"

mkdir -p "$OUT_DIR"

"$DOCKER" run --rm --platform linux/arm64 \
  -v "$PWD:/src:ro" \
  -v "$OUT_DIR:/out" \
  -v "$SDK_ROOT:/sdk:ro" \
  -e HOST_UID="$(id -u)" \
  -e HOST_GID="$(id -g)" \
  -e DEBIAN_FRONTEND=noninteractive \
  -e BMCV_INC="$BMCV_INC" \
  -e BMCV_LIB="$BMCV_LIB" \
  -e FFMPEG_INC="$FFMPEG_INC" \
  -e FFMPEG_LIB="$FFMPEG_LIB" \
  ubuntu:22.04 bash -lc '
    set -euo pipefail
    apt-get update
    apt-get install -y --no-install-recommends \
      g++ cmake make pkg-config qtbase5-dev libdrm-dev \
      libqtermwidget5-0-dev qtermwidget5-data libutf8proc-dev

    rm -rf /work
    cp -a /src /work
    rm -rf /work/build /work/dist /work/dist-bmcv
    cd /work
    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
      -DPT_WITH_BMCV=ON \
      -DBMCV_INCLUDE_DIR="$BMCV_INC" \
      -DBMCV_LIB_DIR="$BMCV_LIB" \
      -DFFMPEG_INCLUDE_DIR="$FFMPEG_INC" \
      -DFFMPEG_LIB_DIR="$FFMPEG_LIB"
    cmake --build build -j"$(nproc)"
    cp build/product-test-console /out/product-test-console
    chown "$HOST_UID:$HOST_GID" /out/product-test-console
  '

echo
echo "built: $OUT_DIR/product-test-console"
file "$OUT_DIR/product-test-console"
readelf -d "$OUT_DIR/product-test-console" | grep NEEDED | head -20
