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

## Build on the server (do not compile on SE9)

The build server uses an arm64 Ubuntu 22.04 container (qemu binfmt).  The
server does not install Qt dev packages and SE9 is never used as a compiler.

Requirements:

```text
docker
qemu-aarch64 binfmt registered
```

Build:

```bash
cd qt_kiosk
chmod +x build_aarch64.sh
./build_aarch64.sh
```

Output:

```text
qt_kiosk/dist/product-test-ui
```

Deploy only the binary to SE9 (runtime libraries only, no `-dev` packages):

```bash
scp qt_kiosk/dist/product-test-ui \
  linaro@10.80.40.31:/data/product_test/qt_kiosk/build/product-test-ui
```

The target needs the Qt WebEngine runtime and CJK fonts.  The helper script
does the runtime setup:

```bash
sudo ./setup_runtime.sh
```

It installs `libqt5webenginewidgets5` and `fonts-noto-cjk`, installs the
fontconfig preference for Noto CJK, and adds `linaro` to the `input` group.

Equivalent manual commands:

```bash
sudo apt install -y libqt5webenginewidgets5 fonts-noto-cjk
sudo install -m 0644 99-cjk-fonts.conf /etc/fonts/conf.d/99-cjk-fonts.conf
sudo fc-cache -f
sudo usermod -aG input linaro
```

The systemd unit also uses `SupplementaryGroups=input`.  Re-login or restart
the service after changing group membership.

Qt EGLFS uses libinput for keyboard/mouse.  Check the devices:

```bash
ls -l /dev/input/event*
udevadm info --query=property --name=/dev/input/event0 | grep ID_INPUT
```

If the keyboard is plugged in after the kiosk starts and is not picked up,
restart `product-test-ui.service`.  A USB mouse alone is enough to verify the
cursor; plug a USB keyboard for text input.

For an air-gapped target, install the matching `.deb` files or copy the
runtime libraries from the build image.  Do not copy the build directory from
the server's container; only the executable is needed.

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
(software rasterizer).  Install `libgl1-mesa-dri` and force swrast with:

```bash
export MESA_LOADER_DRIVER_OVERRIDE=swrast
export LIBGL_ALWAYS_SOFTWARE=1
```

The systemd unit already sets both variables.  Without the two `QTWEBENGINE_CHROMIUM_FLAGS` above,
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

`cursor.json` selects the DRM device and HDMI mode.  Qt's EGLFS KMS screen
name may be `HDMI1` even though the kernel connector is `HDMI-A-1`; if the
name does not match, Qt silently uses the preferred mode (2560x1440 on the
current monitor), which makes the software-rendered cursor very slow.

Check the actual name with:

```bash
QT_QPA_EGLFS_DEBUG=1 QT_QPA_EGLFS_KMS_CONFIG=./cursor.json \
  ./build/product-test-ui --windowed 2>&1 | grep "QPlatformScreen"
```

Current template: `/dev/dri/card0`, `HDMI1`, `1280x720@60`.  720p keeps
LLVMpipe cursor/page rendering responsive; 1080p can be used on faster
hardware or after enabling a working GPU driver.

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
