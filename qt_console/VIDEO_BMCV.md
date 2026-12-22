# BMCV / DRM video path

This directory contains the optional camera/video path for the native Qt
console.  It is intentionally separate from `main_window.*` so the UI can be
developed independently.

## API

```cpp
#include "video/bmcv_video_source.h"

BmcvVideoSource source;
QString error;
source.start("rtsp://192.168.150.10:554/stream1", x, y, w, h, &error);
source.isRunning();
source.lastError();
source.stop();
```

`start()` opens the DRM overlay plane and starts a decoder thread.  The
rectangle is in screen pixels.

## Build

Default build (no libsophon/FFmpeg headers required):

```bash
./build_aarch64.sh
```

BMCV build:

```bash
cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DPT_WITH_BMCV=ON \
  -DBMCV_INCLUDE_DIR="/path/libsophon/include;/path/sophon_ffmpeg/include" \
  -DBMCV_LIB_DIR="/path/libsophon/lib" \
  -DFFMPEG_INCLUDE_DIR="/path/sophon_ffmpeg/include" \
  -DFFMPEG_LIB_DIR="/path/sophon_ffmpeg/lib"
cmake --build build -j
```

Example paths from this SDK tree:

```text
BMCV_INCLUDE_DIR=/media/cvitek2/martin.xuan/edge_sdk/sdk2.4/libsophon/build/libsophav/bmcv/include;/media/cvitek2/martin.xuan/edge_sdk/sdk2.4/libsophon/bmlib/include
BMCV_LIB_DIR=/media/cvitek2/martin.xuan/edge_sdk/sdk2.4/libsophon/build
FFMPEG_INCLUDE_DIR=/media/cvitek2/martin.xuan/edge_sdk/sdk2.4/sophon_media/buildit/release/ffmpeg/include
FFMPEG_LIB_DIR=/media/cvitek2/martin.xuan/edge_sdk/sdk2.4/sophon_media/buildit/release/ffmpeg/lib
```

The exact libsophon/FFmpeg layout differs between SDK releases; adjust the
paths and verify with `ldd build/product-test-console`.

## Current data flow

```text
FFmpeg RTSP decode (software)
  -> sws_scale to YUV420P at the requested size
  -> bm_memcpy_s2d_partial into DRM YUV420 dumb-buffer device memory
  -> bm_image_attach(bm_image, drm_device_mem)
  -> drmModeSetPlane(overlay plane)
```

The DRM side is zero-copy: the `bm_image` is attached directly to the buffer
that the display plane scans out.  There is no framebuffer copy in
`DrmBmcvPresenter::present()`.

**Remaining TODO for full zero-copy:** replace the software FFmpeg decode and
`bm_memcpy_s2d_partial` upload with the SDK's hardware video decoder
(`bmcv_vdec` / FFmpeg `h264_bm`) so decoded frames already live in device
memory.  The presenter API is already shaped for that change: pass the
hardware-produced `bm_image` to `attach()`/`present()` without touching the
DRM buffer layout.

## DRM details

- Reuses the DRM fd already opened by Qt EGLFS in `/proc/self/fd`.
- Enumerates the connected connector, its CRTC, and a free overlay plane at
  runtime; no hard-coded plane/crtc IDs.
- Uses one YUV420 dumb buffer with three plane offsets, the same layout as
  1688player's `VideoConsole`.
- The overlay plane is independent of the Qt primary plane, so the UI can
  keep drawing around the video rectangle.

## Why not copy 1688player directly

The reference archive is SDK 1.8 / Qt 5.12 and ships a `soph_drm.ko` whose
vermagic does not match the current SE9 kernel.  Its hard-coded plane 36 /
crtc 40 IDs are also unsafe.  This implementation reuses the concepts but
uses the current `soph_drm`, current libsophon, and runtime DRM enumeration.

## Build caveat

The default `PT_WITH_BMCV=OFF` build is verified on the server arm64
container.  The ON build requires the exact libsophon/FFmpeg headers and
libraries from the target SDK; the current Docker build image does not install
them.  Compile ON on the server with the SDK paths above, not on SE9.
