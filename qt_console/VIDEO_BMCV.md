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
FFmpeg RTSP decode (h264_bm on SE9)
  -> sws_scale to BGRA at the requested size
  -> bm_memcpy_s2d_partial into BMCV-allocated device memory
  -> bm_image_attach(bm_image, bm_device_mem)
  -> bm_malloc_device_byte() exports a dma-buf
  -> drmPrimeFDToHandle() imports it as a DRM framebuffer
  -> drmModeSetPlane(overlay plane)
```

The display side is zero-copy: the `bm_image` is attached directly to the
BMCV device memory that DRM imports and the overlay plane scans out.  There is
no framebuffer copy in `DrmBmcvPresenter::present()`.

The HDMI overlay planes on the current SE9 kernel expose only ARGB/RGB
formats (`AR24`, `AR12`, `AR15`), not YUV420.  The presenter therefore detects
the plane's formats and falls back to `DRM_FORMAT_ARGB8888`; YUV420 is still
used automatically when a plane advertises it.

> Do not use `bm_mem_from_device(drm_dma_buf_fd, size)` as the old 1688player
> sample does.  `bm_mem_from_device()` stores its argument as a device
> address; an fd such as 21 becomes address 0x15, so the copy succeeds but
> writes to the wrong place (the overlay stays black).  The working path is to
> let BMCV allocate the memory and import its exported dma-buf into DRM.

**Remaining TODO for full decode-to-display zero-copy:** feed the RTSP stream
to `bmcv_vdec` (or use the decoder's device-memory output) so the decoded
`bm_image` is already in the attached display buffer.  This also removes the
`sws_scale` + `bm_memcpy_s2d_partial` CPU cost.  The presenter API is already
shaped for that: pass the hardware-produced `bm_image` to
`attach()`/`present()` without changing the DRM buffer layout.

## DRM details

- Reuses the DRM fd already opened by Qt EGLFS in `/proc/self/fd`.
- Enumerates the connected connector, its CRTC, and a free overlay plane at
  runtime; no hard-coded plane/crtc IDs.  On SE9 the HDMI overlay is plane 80
  (ARGB8888 only), CRTC 101.
- Allocates the scanout buffer with `bm_malloc_device_byte()` and imports the
  returned dma-buf with `drmPrimeFDToHandle()`; ARGB uses one plane, YUV420
  would use three independently imported planes.
- The overlay plane is independent of the Qt primary plane, so the UI can
  keep drawing around the video rectangle.
- Destination x/y are rounded to even values and the rectangle is clamped to
  the active CRTC mode; otherwise some DRM drivers return `EINVAL`.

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
