# Native Qt production console

Branch: `feature/qt-main-parity` (derived from `feature/qt-native-console-v2`)

> 完整的分支使用说明（构建 / 运行 / 部署 / 排障 / 已知限制）：
> [`docs/qt-main-parity-usage.md`](../docs/qt-main-parity-usage.md)

Native Qt Widgets replacement for the HDMI operator console.  It talks only
to the existing FastAPI backend (`http://127.0.0.1:8099/api/v1`); the backend,
database, TFTP and SSH logic are unchanged.

This branch brings the native console to feature parity with the main Vue
console (reference repository `product_test_main` @ `182b2ab`) and copies its
dark design system.

## Pages

| Route | Page | Main reference |
|---|---|---|
| `production` | 生产测试（工位准备 / 循环任务 / 流程状态 / 实时日志 / 人工交互） | `ProductionTestView.vue` |
| `aging` | 老化测试（IP 扫描 / 集群启停 / 节点卡 / 温度与轮耗时曲线） | `ClusterAgingView.vue` |
| `interface-test` | 接口测试（扫描 / 用例勾选 / 自动测试队列 / DTS） | `InterfaceTestView.vue` |
| `results` | 测试结果（统计 / 筛选 / 分页 / CSV 导出） | `TestResultsView.vue` |
| `result-detail` | 测试详情（概览 / 步骤 / 老化日志 / syslog / AI） | `ResultDetailView.vue` |
| `ai-report` | AI 分析报告（Markdown） | `AiReportView.vue` |
| `oem` | OEM 数据（SN/MAC 号池、导入、绑定导出） | `OemPoolView.vue` |
| `sn-capture` | 外观检测（正/反面配对、缩略图、大图） | `SnCaptureView.vue` |
| `camera` | 调机预览（屏幕相机硬件 H.264 实时内嵌 25fps、前/后 MJPEG/快照、黑屏检查、DRM 全屏） | `CameraPreviewView.vue` |
| `idh` | IDH 工单（配置 / 拉单 / 号段 / 回填 / 待回传） | `IdhWorkOrderView.vue` |
| `config` | 配置管理（Profile / DTS / OEM / 测试选项 / AI / 网络 / 存储 / 工位平台 / 软件升级） | `ConfigManageView.vue` |
| `devices` | 设备管理（串口 / 网络 / 资源池 / 设备详情） | `DeviceManageView.vue` |
| `product-model` | 新建产品型号 | `ProductModelCreateView.vue` |

Shell: 200px left navigation with product-line switch
(Athena2 / SE13 / SM13), 36px status bar, 20px content padding, dark tokens
from `frontend/src/styles/variables.css`.

## Layout

```text
qt_console/
  main.cpp             application entry, --api/--route/--screenshot
  main_window.{h,cpp}  shell: NavMenu + StatusBar + QStackedWidget
  api_client.{h,cpp}   async JSON/multipart/upload/download client
  ui/                  theme, shared widgets, dialogs, charts, product line
  pages/               one PageWidget per route
  video/               optional BMCV/DRM camera preview (PT_WITH_BMCV=ON)
  tests/               QtTest unit tests
```

## Build on the server

Do not compile on SE9.  Cross-build in an aarch64 Ubuntu 22.04 container:

```bash
cd qt_console
./build_aarch64.sh          # UI only, BMCV OFF
./build_aarch64_bmcv.sh     # UI + BMCV/DRM video
```

Output: `qt_console/dist-bmcv/product-test-console`.

Unit tests (host or x86 container, BMCV OFF):

```bash
cmake -S qt_console -B /tmp/qt-build -DPT_BUILD_TESTS=ON
cmake --build /tmp/qt-build -j$(nproc)
cd /tmp/qt-build && ctest --output-on-failure
```

UI review without a display:

```bash
QT_QPA_PLATFORM=offscreen ./product-test-console --screenshot /tmp/shots \
  --api http://127.0.0.1:8099/api/v1
```

## Deploy to SE9

Runtime setup (installs runtime packages, input group and a dedicated
libsophon/FFmpeg library directory that does **not** shadow system libdrm/EGL):

```bash
sudo ./setup_runtime.sh
```

Backup the current binary and copy the new one:

```bash
ssh linaro@10.80.40.31 \
  'sudo cp /data/product_test/qt_console/build/product-test-console \
     /data/product_test/qt_console/build/product-test-console.bak-$(date +%Y%m%d-%H%M)'
scp dist-bmcv/product-test-console \
  linaro@10.80.40.31:/tmp/product-test-console.new
ssh linaro@10.80.40.31 \
  'sudo systemctl stop product-test-console.service && \
   sudo cp /tmp/product-test-console.new \
     /data/product_test/qt_console/build/product-test-console && \
   sudo chmod 755 /data/product_test/qt_console/build/product-test-console && \
   sudo systemctl start product-test-console.service'
```

Check:

```bash
ssh linaro@10.80.40.31 \
  'systemctl is-active product-test-console.service; \
   tail -50 /data/product_test/log/product-test-console.log'
```

**Rollback:** copy the newest
`/data/product_test/qt_console/build/product-test-console.bak-*` back over
`product-test-console`, then `sudo systemctl restart product-test-console.service`.

The pre-parity MVP binary is also kept on the board as
`product-test-console.rollback-mvp` (256 KB, the single-page production MVP);
use it if the full console cannot start on a board without the matching Qt /
libsophon runtime.

## Display mode

`run_console.sh` reads the connected HDMI panel's preferred mode, exports
`QT_SCALE_FACTOR = min(width/1920, height/1080)` (clamped to [1, 3]) and lets
EGLFS use that preferred mode (`cursor.json` no longer forces one).  The
logical layout therefore stays 1920x1080 on every panel:

```text
1920x1080 -> 1.000
2560x1440 -> 1.333
3840x2160 -> 2.000
1280x720  -> 1.000 (layout minimum)
```

Override the detected mode with `PT_SCREEN_MODE=WxH` for testing.  The
status-bar clock defaults to a 10 s cadence (`PT_CLOCK_INTERVAL_MS`) because
a 1 s tick forces a full-screen LLVMpipe composite at 2560x1440; at the slow
cadence it displays `HH:mm`.  The camera
card's embedded frame size follows the widget's physical size, and
`--size WxH` renders the app at a fixed window size for layout checks.

## Display ownership

Only one client may own HDMI at a time:

```text
product-test-ui.service   Qt WebEngine kiosk
product-test-console      this native console
SophonHDMI.service        vendor UI
```

## DRM/BMCV video path

The optional camera preview has two hardware paths:

- Embedded cards: `BmcvVideoSource::startFrames()` decodes RTSP with the
  Sophon hardware decoder and converts/resizes through the `scale_bm` filter
  (BMCV CSC), then delivers RGB frames to the Qt card at the source rate
  (25 fps for the 192.168.150.10 screen camera).  Software `sws_scale` could
  only manage ~2 fps for 1080p on SE9.
- Full-screen: a DRM overlay plane fed by BMCV device memory.  Two independent
  presenters/buffers are used alternately so the display never scans a buffer
  that is being written.

See `VIDEO_BMCV.md` for both data flows and the 5-minute flicker check.
