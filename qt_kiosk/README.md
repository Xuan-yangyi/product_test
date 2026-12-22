# product-test HDMI kiosk (Qt WebEngine)

Minimal Qt WebEngine wrapper for the existing Vue product-test UI. It does
**not** touch the FastAPI backend or the Vue application:

```text
product-test.service      FastAPI :8099
product-test-ui.service   this kiosk -> http://127.0.0.1:8099/#/production
                          -> Qt WebEngine/Chromium -> HDMI
```

The kiosk is only a display shell.  Images and the 1080p camera preview are
rendered by Chromium; this is **not** the `1688player` VO/DRM-overlay path.

## Build on the target (SE9)

Ubuntu 22.04 / aarch64:

```bash
sudo apt update
sudo apt install -y \
  g++ cmake \
  qtbase5-dev qtwebengine5-dev \
  libqt5webenginewidgets5

cd /data/product_test/qt_kiosk
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"
```

Output:

```text
build/product-test-ui
```

## First run (debug, don't take over HDMI yet)

The HDMI service must not be running while testing, otherwise the vendor
`SophUI` and this kiosk fight over the framebuffer.

```bash
sudo systemctl stop SophonHDMI.service

cd /data/product_test/qt_kiosk
export QT_QPA_PLATFORM=eglfs
export QT_QPA_EGLFS_INTEGRATION=eglfs_kms
export QT_QPA_EGLFS_KMS_CONFIG="$PWD/cursor.json"
export QTWEBENGINE_DISABLE_SANDBOX=1
export QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disable-gpu-compositing"

./build/product-test-ui --windowed
```

On the current SE9 image Mesa has no `cvitek_dri.so`; EGLFS uses LLVMpipe
(software rasterizer).  Without the two `QTWEBENGINE_CHROMIUM_FLAGS` above,
Chromium's GPU process fails with `Failed to send GpuChannelMsg_CreateCommandBuffer`
and the page does not load.  These flags force software compositing.  Remove
them only after verifying that the target has a working DRM/GPU driver.


If the page appears but is not full-screen, remove `--windowed`.

### Display backend fallback

The preferred path is **EGLFS + KMS** (Qt WebEngine needs a GL-capable QPA
plugin).  If EGLFS fails on a particular board, try the vendor linuxfb path:

```bash
export QT_QPA_PLATFORM=linuxfb:fb=/dev/dri/card0
export QT_QPA_FB_DRM=1
export QT_QPA_PLATFORM_PLUGIN_PATH=/usr/lib/aarch64-linux-gnu/qt5/plugins
```

Whether Qt WebEngine works on linuxfb depends on the Qt build; if both EGLFS
and linuxfb fail, use a Wayland/X11 compositor as the QPA backend.

### Root / sandbox

The service template runs as `linaro`, which normally owns
`/dev/dri/card0`.  If a board exposes card0 only to root, change `User=` in
the unit to `root`.  Qt WebEngine refuses to start as root with its sandbox
enabled; the program sets `QTWEBENGINE_DISABLE_SANDBOX=1` automatically in
that case.

## Install as a service

```bash
sudo cp /data/product_test/qt_kiosk/product-test-ui.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now product-test-ui.service
```

Before enabling it, disable the vendor HDMI UI:

```bash
sudo systemctl disable --now SophonHDMI.service
```

Only one Qt/framebuffer client can own HDMI at a time.  If the vendor UI must
stay available, integrate the kiosk into
`/bm_services/SophonHDMI/run_hdmi_show.sh` instead of enabling both services.

Check:

```bash
systemctl status product-test.service product-test-ui.service
tail -f /data/product_test/log/product-test-ui.log
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PT_KIOSK_URL` | `http://127.0.0.1:8099/#/production` | page to display |
| `PT_KIOSK_CACHE` | `~/.cache/product-test-kiosk` | Chromium profile/cache |
| `QT_QPA_PLATFORM` | `eglfs` in unit | display QPA backend |
| `QTWEBENGINE_DISABLE_SANDBOX` | set for root | Chromium sandbox |

`cursor.json` selects the DRM device and HDMI mode.  Adjust the connector name
and mode for the target:

```bash
modetest -c -M cvitek
```

Current template: `/dev/dri/card0`, `HDMI-A-1`, `1920x1080@60`.

## Camera preview

The Vue camera page currently prefers WebRTC (H264).  Qt WebEngine builds are
not guaranteed to include H264; test it before relying on it.  If WebRTC does
not play, use the existing MJPEG endpoint instead:

```text
/api/v1/camera/stream?cam=front&res=720p
/api/v1/camera/stream?cam=front&res=1080p
```

MJPEG is decoded by Chromium as JPEG, so it does not depend on H264 codec
support.  Use 720p/substream for the operator preview when possible; 1080p is
significantly more CPU/memory.

## Kiosk controls

| Key | Action |
|---|---|
| `F5` / `Ctrl+R` | reload page |
| `Ctrl+Alt+Q` | quit kiosk |

The context menu is disabled.  Page load failures and Chromium renderer
crashes are retried automatically (3s / 1s).

## Notes

- This is a Chromium/CPU rendering path; it does not use BMCV/VPSS/VO or DRM
  overlay planes.
- The backend remains at `127.0.0.1:8099`; the kiosk does not require an
  external browser or office network.
- The production-test backend and `product-test.service` are unchanged.
