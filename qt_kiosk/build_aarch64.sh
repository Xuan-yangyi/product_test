#!/usr/bin/env bash
#
# Build the aarch64 product-test kiosk on the build server.
#
# The build runs in an arm64 Ubuntu 22.04 container (qemu binfmt), so the
# server never installs Qt dev packages and SE9 is never used as a compiler.
#
# Requirements on the build server:
#   - docker
#   - qemu-aarch64 binfmt registered (docker run --platform linux/arm64 works)
#
# Usage:
#   ./build_aarch64.sh
#   OUT_DIR=/tmp/out ./build_aarch64.sh
#
set -euo pipefail

cd "$(dirname "$0")"
OUT_DIR="${OUT_DIR:-$PWD/dist}"
mkdir -p "$OUT_DIR"

DOCKER="${DOCKER:-docker}"

"$DOCKER" run --rm --platform linux/arm64 \
  -v "$PWD:/src:ro" \
  -v "$OUT_DIR:/out" \
  -e HOST_UID="$(id -u)" \
  -e HOST_GID="$(id -g)" \
  -e DEBIAN_FRONTEND=noninteractive \
  ubuntu:22.04 bash -lc '
    set -euo pipefail

    apt-get update
    apt-get install -y --no-install-recommends \
      g++ cmake make \
      qtbase5-dev qtwebengine5-dev libqt5webenginewidgets5

    rm -rf /work
    cp -a /src /work
    rm -rf /work/build /work/dist /work/cache

    cd /work
    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
    cmake --build build -j"$(nproc)"

    cp build/product-test-ui /out/product-test-ui
    chown "$HOST_UID:$HOST_GID" /out/product-test-ui
  '

echo
echo "built: $OUT_DIR/product-test-ui"
file "$OUT_DIR/product-test-ui"
readelf -h "$OUT_DIR/product-test-ui" | grep -E "Class:|Machine:"
