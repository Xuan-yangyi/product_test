# Native Qt production console

Branch: `feature/qt-native-console`

Native Qt Widgets replacement for the HDMI operator console.  It talks only
to the existing FastAPI backend (`http://127.0.0.1:8099/api/v1`); the backend,
database, TFTP and SSH logic are unchanged.

This is the first buildable MVP, not full Vue-UI parity yet.

## What is implemented

- Task list: `GET /production/loop/tasks`
- Create SM13 station loop task:
  `POST /production/loop/tasks`
- Task detail and live progress:
  `GET /production/loop/tasks/{id}`
- Completed-device runs:
  `GET /production/loop/tasks/{id}/runs`
- Test case table:
  `GET /tests/{test_id}`
- Pause / resume / cancel:
  `POST /production/loop/tasks/{id}/{pause|resume|cancel}`
- Manual interaction popup:
  - poll `GET /tests/interactions/pending`
  - respond `POST /tests/{test_id}/interact`
- DRM overlay video-plane test button:
  - reuses Qt EGLFS's `/dev/dri/card0` fd
  - finds a free overlay plane on the HDMI CRTC
  - displays a test pattern through DRM/KMS, not through a Qt widget

## Build on the server

Do not compile on SE9.  The server uses an arm64 Ubuntu 22.04 container:

```bash
cd qt_console
chmod +x build_aarch64.sh build_aarch64_bmcv.sh
./build_aarch64.sh          # UI only, BMCV OFF
./build_aarch64_bmcv.sh     # UI + BMCV/DRM video
```

Output:

```text
qt_console/dist/product-test-console
```

The build container installs only:

```text
g++ cmake make qtbase5-dev libdrm-dev
```

## Deploy to SE9

Runtime setup (installs runtime packages, input group and a dedicated
libsophon/FFmpeg library directory that does **not** shadow system libdrm/EGL):

```bash
sudo ./setup_runtime.sh
```

Copy:

```bash
scp dist/product-test-console \
    linaro@10.80.40.31:/data/product_test/qt_console/build/product-test-console
```

Debug run (does not install a service):

```bash
cd /data/product_test/qt_console
export PT_CONSOLE_API=http://127.0.0.1:8099/api/v1
export QT_QPA_PLATFORM=eglfs
export QT_QPA_EGLFS_INTEGRATION=eglfs_kms
export QT_QPA_EGLFS_KMS_CONFIG=/data/product_test/qt_console/cursor.json
export MESA_LOADER_DRIVER_OVERRIDE=kms_swrast
export LIBGL_ALWAYS_SOFTWARE=1
export LD_LIBRARY_PATH=/data/product_test/qt_console/runtime-libs

./build/product-test-console --windowed
```

Remove `--windowed` for full-screen.

## Display ownership

Only one client may own HDMI at a time:

```text
product-test-ui.service   Qt WebEngine kiosk
product-test-console      this native console
SophonHDMI.service        vendor UI
```

Before enabling this console:

```bash
sudo systemctl disable --now product-test-ui.service
sudo systemctl disable --now SophonHDMI.service
sudo cp /data/product_test/qt_console/product-test-console.service \
        /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now product-test-console.service
```

## DRM/BMCV video path

`drm_video.cpp` currently demonstrates the hardware **DRM overlay plane**
route:

```text
QImage -> ARGB8888 dumb buffer -> DRM overlay plane -> HDMI video layer
```

This is the same layer model as `1688player` (`VideoConsole` uses
`drmModeSetPlane` plus BMCV device memory).  It is not the CVITEK `/dev/cvo`
VO API.

The next step is zero-copy BMCV:

1. Decode camera/video with FFmpeg + BMCV/VPU into `bm_image`.
2. Create the DRM buffer with `bm_mem_from_device(dma_fd)`.
3. Attach with `bm_image_attach()` instead of the `memcpy` in
   `DrmVideoPlane::showImage()`.
4. Feed the plane with the BMCV-processed `bm_image`.

The 1688player `VideoConsole.h` / `buffers.cpp` can be ported for step 2-4,
but its hard-coded plane/crtc IDs and SDK-1.8 `soph_drm.ko` cannot be copied
as-is.  Use the current `soph_drm` and enumerate planes at runtime.

Build option for the next commit:

```text
PT_WITH_BMCV=ON
BMCV_INCLUDE_DIR=/path/to/libsophon/include
BMCV_LIB_DIR=/path/to/libsophon/lib
```

## Known TODO

- Camera/video source selection and BMCV zero-copy overlay
- Firmware/profile dropdowns fetched from REST
- Configuration, results, OEM pool screens
- Task edit/clone and richer error display
- Keyboard shortcuts / touch keyboard
- Full parity with the Vue production page

## Display resolution

`cursor.json` uses `HDMI1 / 1920x1080@60`.  LLVMpipe software rendering is
approximately 90% CPU at 1080p and 166% at 2560x1440 on the current SE9.
1080p is the current default; 720p is available if cursor latency matters.

## Camera preview button

The header has a **相机预览** button.  It prompts for an RTSP URL (default
`rtsp://192.168.150.10:554/stream1`, overridable with `PT_CAMERA_RTSP`) and
calls `BmcvVideoSource::start()` with the DRM rectangle of the video host.

- Built with `PT_WITH_BMCV=OFF` (default): the button reports that BMCV is not
  enabled; the rest of the console still builds and runs.
- Built with `PT_WITH_BMCV=ON`: FFmpeg decodes the RTSP stream, converts to
  YUV420, copies into the DMA-BUF-backed `bm_image`, attaches it to the DRM
  overlay plane, and presents with `drmModeSetPlane()`.

See `VIDEO_BMCV.md` for the ON build flags and the remaining hardware-decode
TODO.
