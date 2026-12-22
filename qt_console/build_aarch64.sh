#!/usr/bin/env bash
#
# Build the native Qt console for aarch64 on the build server.
# SE9 itself is never used as a compiler.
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
      g++ cmake make pkg-config qtbase5-dev libdrm-dev

    rm -rf /work
    cp -a /src /work
    rm -rf /work/build /work/dist
    cd /work
    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
    cmake --build build -j"$(nproc)"
    cp build/product-test-console /out/product-test-console
    chown "$HOST_UID:$HOST_GID" /out/product-test-console
  '

echo
echo "built: $OUT_DIR/product-test-console"
file "$OUT_DIR/product-test-console"
readelf -h "$OUT_DIR/product-test-console" | grep -E "Class:|Machine:"
