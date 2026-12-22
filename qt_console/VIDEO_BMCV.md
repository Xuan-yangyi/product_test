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
  -> sws_scale to BGRA/YUV420 at the presenter-clamped size
  -> bm_memcpy_s2d_partial into BMCV-allocated device memory (buffer A or B)
  -> bm_image_attach(bm_image, bm_device_mem)
  -> bm_malloc_device_byte() exports a dma-buf
  -> drmPrimeFDToHandle() imports it as a DRM framebuffer
  -> drmModeSetPlane(overlay plane, framebuffer A or B)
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

## Double buffering (flicker fix)

A single DRM framebuffer cannot be used while the display controller scans it
out: `bm_memcpy_s2d_partial()` would rewrite pixels that are on screen and the
result is visible tearing/flicker.  `BmcvVideoSource` therefore owns **two**
`DrmBmcvPresenter` instances with two independent dma-buf/GEM/framebuffer
allocations:

```text
BmcvVideoSource::Impl
  DrmBmcvPresenter presenters[2]   // each owns bm_mem[3] + GEM handles + fb
  bm_image          images[2]      // attached to presenters[i] memory

per presented frame:
  idx = presentIndex & 1
  sws_scale(...) -> host BGRA/YUV420
  bm_memcpy_s2d_partial(presenters[idx].memories(), host)   // buffer OFF screen
  presenters[idx].present(images[idx])                      // drmModeSetPlane(fb[idx])
  presentIndex ^= 1
```

* Both presenters target the **same overlay plane and CRTC** (they enumerate
  the same list deterministically).  `start()` checks
  `planeId()/crtcId()/width()/height()` of both and refuses to start if they
  differ, so alternating framebuffers can never flap between two planes.
* The buffer being written is always the one **not** currently scanned out.
  Frames are presented at half the camera rate, so a buffer is reused only
  after about two presented frames (~130 ms at 15 fps) - much longer than one
  vblank - before the next copy touches it.
* The presenter clamps the rectangle to the active CRTC mode and aligns the
  width down to a multiple of 8.  `BmcvVideoSource` uses the presenter's final
  `width()/height()` for `sws_scale`/`bm_image_create`, so the source stride
  and the DRM row pitch always match even when the requested rectangle was
  clipped.
* Plane pitches match FFmpeg's `av_image_alloc(..., 32)` output exactly:
  ARGB uses `width * 4`; YUV420 uses a 32-byte-aligned luma pitch and
  32-byte-aligned chroma pitch.  This prevents a wide source stride from
  being copied into a narrower DRM pitch (which would skew the picture on a
  YUV-capable overlay plane).
* Teardown order: destroy/detach both `bm_image`s first, then
  `presenters[0].close()` / `presenters[1].close()` (which disables the plane,
  removes the fb, closes the imported GEM handles and frees the BMCV memory).
  `start()` calls `stop()` first, so a failed start never leaks a presenter.

### 5-minute no-flicker manual check

Run this on the arm64 target with `PT_WITH_BMCV=ON` (an x86 OFF build cannot
exercise DRM).  For a board without a keyboard, set
`PT_DRM_SOAK_MS=300000` (optionally `PT_DRM_SOAK_RTSP=rtsp://...`) before
starting the console: the camera page waits 3 s, starts the DRM overlay and
stops it after the requested duration, so the same 5-minute check runs
headless.

1. Build with `build_aarch64_bmcv.sh`, deploy the binary to SE9, start the
   console with EGLFS (`QT_QPA_PLATFORM=eglfs`,
   `QT_QPA_EGLFS_INTEGRATION=eglfs_kms`, the service's `cursor.json`).
2. Open **调机预览**.  Confirm the console log prints the expected
   `DrmBmcvPresenter: plane ... format ...` and `buffer ... fb ...` lines
   twice (one per presenter), with the same plane id.
3. On the 屏幕（HDMI）card press **DRM 全屏** (the screen camera RTSP must be
   configured in `cfg/camera_config.json`; without it the button only shows
   the in-page snapshot).  Let it play for **5 continuous minutes**.  Watch for
   black flashes, a horizontal tear line, stuttering, or the picture freezing
   on a stale frame.
4. Press **Esc** (or wait for the 60 s auto-stop), then start the DRM preview
   again.  The overlay must reappear cleanly, and the Qt UI must be visible
   again after the stop - no leftover full-screen video.
5. While playing, check the page toolbar `预览 N fps · CPU x%`; the console
   must stay responsive and CPU must not sit at 100%.  If it does, confirm the
   half-rate presentation is active and that the rectangle is the small
   operator preview, not the full screen.
6. After 5 minutes check `dmesg | grep -iE "drm|soph"` and the console log for
   `drmModeSetPlane`/`bm_memcpy_s2d_partial` errors.  Repeat stop/start three
   times and confirm no error is logged.

If flicker returns, check in this order: (a) both presenters report the same
plane id in the log, (b) `presentIndex ^= 1` still runs after every successful
`present()`, (c) no other process (old preview service, modetest) is writing
the overlay plane, (d) requested width is a multiple of 8.


## Embedded preview without DRM

`BmcvVideoSource::startFrames(url, width, height, callback)` runs the same
RTSP decode in a worker thread but skips the DRM presenters.  Frames go
through Sophon FFmpeg's `scale_bm` filter (BMCV CSC + resize, RGB24 output)
and are delivered as `QImage`s to the camera card.  `sws_scale` is only a
fallback when `scale_bm` is missing.

Measured on SE9 (2026-12-22), `rtsp://192.168.150.10:554/stream1`
(1920x1080 H.264) to an 800x450 card:

```text
h264_bm decode + scale_bm: 25 fps, decode thread ~8% CPU
software sws_scale:        2-10 fps
```

The screen card uses this path by default; `PT_CAMERA_SCREEN_RTSP` overrides
the URL.  Front/back cards keep the MJPEG/snapshot path and show an explicit
"相机离线" state when `camera/status` reports `source_ok=false`.

## Stopping a blocked RTSP session

`avformat_open_input()` / `av_read_frame()` block on the RTSP socket.  When
the camera drops SYN (unreachable host), leaving the camera page used to
join that worker and freeze the GUI until the 5 s timeout - opening OEM
data from the camera page took ~6 s.

The `AVFormatContext` now carries an `AVIOInterruptCB` that returns 1 when
`running` is false, so `stop()` aborts the connect/read immediately.  On
SE9, against a host that drops SYN:

```text
before: stop() 2075 ms
after:  stop() 0 ms
camera page -> OEM: goTo returned in 79 ms (probe)
```

`PT_GUI_PROBE=1` logs event-loop stalls, `PT_AUTO_PAGE=oem` navigates after
startup and `PT_AUTO_DELAY_MS` sets the delay, for measuring page switches
without a keyboard.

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
