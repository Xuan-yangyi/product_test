# feature/qt-main-parity 分支使用说明

本文件说明 Qt 原生控制台分支的定位、构建、运行、部署、页面使用和排障方法。
更细的逐项验收记录见 [`qt_console/PARITY_CHECKLIST.md`](../qt_console/PARITY_CHECKLIST.md)，
视频路径细节见 [`qt_console/VIDEO_BMCV.md`](../qt_console/VIDEO_BMCV.md)。

## 1. 分支定位

| 项目 | 内容 |
|---|---|
| 仓库 | `/media/cvitek2/martin.xuan/edge_sdk/product_test/product_test` |
| 分支 | `feature/qt-main-parity` |
| 远端 | `origin/feature/qt-main-parity`（GitHub: `Xuan-yangyi/product_test`） |
| 起点 | `feature/qt-native-console-v2`（main `182b2ab`） |
| 当前同步的 main | `991ef1f`（v2.2.1 `ef70564` + 二维码识别/Vatilon 相机路径/cam_screen 超时等 6 个提交） |
| 当前 HEAD | 以 `git log -1 --oneline` 为准；本文档提交在功能基线 `991ef1f` 之上 |
| 用途 | SE9 HDMI 上替代 Vue/WebEngine kiosk 的原生 Qt 控制台 |

分支只改 `qt_console/` 和必要的 `docs/`；后端/前端/脚本/资源通过合并 main 同步。
远程分支已推送：`origin/feature/qt-main-parity`，PR 入口由 GitHub 生成。
`main` 分支和 `product_test_main` 参考仓库不会被本分支修改。

## 2. 已验证环境

- 板子：SE9 `10.80.40.30`（当前验证板，1920x1080；历史 `.31` 为 2560x1440 板），aarch64，Ubuntu 22.04 用户态
- Qt：5.15.3（系统 Qt），EGLFS + KMS，软件光栅化（LLVMpipe）
- libsophon：0.4.16；sophon-ffmpeg：2.2.0（硬件 H.264/HEVC/JPEG 编解码）
- 显示器：当前 `.30` 为 **1920x1080**；历史 `.31` 为 DELL P2723D **2560x1440**
- 后端：main v2.2.2，`http://127.0.0.1:8099/api/v1`
- 服务：`product-test-console.service`（本控制台）、`product-test.service`（FastAPI）

## 3. 功能概览

导航顺序与 main v2.2.2 一致：

| 导航 | 页面内容 |
|---|---|
| 工单任务 | 8 位产测码获取工单、自动导入 SN、历史工单、SN 结果、选测试类型/工位、批量建任务、回填 |
| 生产测试 | 工位准备（可折叠）、SN/MAC 选号、固件/TFTP Root、单次流程、循环任务、TFTP 进度、FAIL/恢复/取消、人工交互、日志 |
| 老化测试 | IP 扫描、集群创建/启动/停止/恢复、温度/轮耗时曲线 |
| 接口测试 | IP 扫描、用例勾选、自动测试、DTS 配置、进度/日志 |
| 测试结果 / 详情 / AI 报告 | 统计、筛选、CSV、步骤/日志/syslog/AI |
| OEM 数据 | SN/MAC 号池、CSV 导入、绑定查询/导出 |
| 外观检测（原 SN 抓拍） | 正/反面抓拍配对、缩略图、大图 |
| 调机预览 | 前/后 MJPEG→快照、屏幕相机、亮度/对比度、最近抓拍、DRM 全屏、硬件 RTSP 实时内嵌 |
| 配置管理 | Profile/DTS/OEM/测试选项/AI/网络/存储、工位 IP、工单平台、软件升级（OTA） |
| 设备管理 / 新建产品型号 | 串口/网络/资源池、产品型号创建 |

壳层：200px 导航、36px 状态栏、20px 内容边距、暗色 token（`#1a1a2e/#16213e/#0f3460/#409eff` 等）。
状态栏时钟默认 **10 秒**刷新（1440p 软件合成下 1 秒一次会常驻 ~28% CPU，可用 `PT_CLOCK_INTERVAL_MS` 调整）。

**本机网络**：状态栏显示 `网络 eth0 <ip> ↑ · eth1 <ip> ↑`，↑/↓ 表示链路状态；
点击打开「本机网络状态」对话框，显示主机名、后端在线状态、网口/IP/掩码/MAC/链路和收发流量。
数据每 10 秒读取一次（`QNetworkInterface` + `/sys/class/net/*/statistics`），内容变化时才重绘。

## 4. 代码结构

```text
qt_console/
  main.cpp              入口：--api / --route / --size / --screenshot / --windowed
  main_window.*         壳层：NavMenu + StatusBar + QStackedWidget + Route 注册
  api_client.*          异步 JSON / multipart / 下载客户端
  run_console.sh        读取 HDMI 首选模式并设置 QT_SCALE_FACTOR 后启动
  cursor.json           EGLFS KMS 输出配置（不再强制 mode）
  product-test-console.service
  ui/                   theme、widgets、nav_menu、status_bar、product_line、dialogs、charts、image_decode
  pages/                page_widget + 13 个业务页面
  video/                BmcvVideoSource（硬件解码/DRM overlay/内嵌帧）、DrmBmcvPresenter
  tests/                QtTest：theme、api_client
  build_aarch64.sh      aarch64 UI-only 构建（Docker）
  build_aarch64_bmcv.sh aarch64 + BMCV/FFmpeg 构建（Docker）
```

## 5. 构建

### 5.1 aarch64（部署用）

不要在 SE9 上编译。构建在开发服务器的 arm64 Ubuntu 22.04 Docker 中完成：

```bash
cd qt_console
./build_aarch64.sh          # UI only，BMCV OFF
./build_aarch64_bmcv.sh     # UI + 硬件视频，BMCV ON
```

- 输出：`dist/product-test-console` 或 **`dist-bmcv/product-test-console`**
- `build_aarch64_bmcv.sh` 会只读挂载 SDK 到 `/sdk`，默认：
  - libsophon：`/sdk/libsophon/build/install/libsophon-0.4.16`
  - FFmpeg：`/sdk/sophon_media/install/ffmpeg/usr/local`
- 需要本机 docker 支持 `--platform linux/arm64`（qemu binfmt）

> **SE9 现场部署以 `dist-bmcv` 为准（勿用 UI-only 包）**
>
> - SE9 的 `run_console.sh` + `qt_console/runtime-libs` 依赖 `libbmcv/libbmlib/libavcodec`，
>   必须部署 `build_aarch64_bmcv.sh` 产物 `dist-bmcv/product-test-console`。
> - 2026-12-26 现场基线：`md5 284591bd54e81b4dc20a6369a81ccb1e`，
>   BuildID `e51388e9ce0da8d016c77a48487ed59b33b0a9e2`。
> - `dist/product-test-console`（`build_aarch64.sh`，UI-only，md5 `2cfaddfa…`）
>   **不用于 SE9**，不要拿它的 md5 做部署校验，否则会误判成“部署未生效”。


### 5.2 x86 快速编译 / 单元测试

```bash
cmake -S qt_console -B /tmp/qt-build -DCMAKE_BUILD_TYPE=Release -DPT_BUILD_TESTS=ON
cmake --build /tmp/qt-build -j"$(nproc)"
cd /tmp/qt-build && ctest --output-on-failure
```

x86 构建 `PT_WITH_BMCV=OFF`，只用于编译检查、单元测试和离屏截图。

### 5.3 可复用的 Docker 镜像（可选）

`build_aarch64*.sh` 每次都会在容器内 `apt-get install`，第一次较慢。
如需加速，可自行构建一个包含 `g++ cmake make pkg-config qtbase5-dev libdrm-dev` 的
arm64 镜像，然后用同样的挂载方式运行 CMake。

## 6. 运行

### 6.1 直接运行（调试）

```bash
# 全屏（默认）
./product-test-console --api http://127.0.0.1:8099/api/v1

# 窗口模式
./product-test-console --windowed --api http://127.0.0.1:8099/api/v1

# 指定初始页面
./product-test-console --route production --api http://127.0.0.1:8099/api/v1

# 指定窗口尺寸（布局检查）
./product-test-console --size 1280x720 --windowed
```

### 6.2 离屏截图（无需显示器）

```bash
QT_QPA_PLATFORM=offscreen ./product-test-console \
  --screenshot /tmp/shots --size 1920x1080 \
  --api http://127.0.0.1:8099/api/v1
```

每个主页面会生成 `production.png`、`aging.png`、`interface-test.png` 等。

### 6.3 环境变量

| 变量 | 作用 |
|---|---|
| `PT_CONSOLE_API` | 后端 base URL（`--api` 的默认值） |
| `PT_CLOCK_INTERVAL_MS` | 状态栏时钟刷新间隔，默认 1000；≥5000 时只显示 `HH:mm` |
| `PT_SCREEN_MODE` | 覆盖 `run_console.sh` 探测到的面板模式，如 `1920x1080` |
| `PT_CONSOLE_BIN` | 覆盖 `run_console.sh` 启动的二进制路径 |
| `PT_CAMERA_SCREEN_RTSP` | 覆盖屏幕相机 RTSP（默认 `rtsp://192.168.150.10:554/stream1`） |
| `PT_DRM_SOAK_MS` | 无键盘 DRM 全屏 soak 时长（毫秒，调试用） |
| `PT_DRM_SOAK_RTSP` | soak 使用的 RTSP |
| `PT_GUI_PROBE=1` | 打印事件循环卡顿 >100ms |
| `PT_AUTO_PAGE=oem` | 启动数秒后自动跳到页面（配合 `PT_AUTO_DELAY_MS`） |
| `PT_AUTO_DELAY_MS` | 自动跳页延迟，默认 4000 |

### 6.4 分辨率自适应

服务通过 `run_console.sh` 启动：

1. 从 `/sys/class/drm/card0-*/modes` 读取已连接 HDMI 的首选模式；
2. 计算 `QT_SCALE_FACTOR = min(width/1920, height/1080)`，限制在 `[1, 3]`；
3. 逻辑布局始终是 **1920x1080**，按面板物理像素渲染；
4. `cursor.json` 不强制 mode，EGLFS 使用显示器原生模式。

| 面板 | QT_SCALE_FACTOR |
|---|---|
| 1280x720 / 1366x768 | 1.000 |
| 1920x1080 | 1.000 |
| 2560x1440 | 1.333333 |
| 3840x2160 | 2.000000 |

启动日志可确认：

```text
run_console: panel 2560x1440, QT_SCALE_FACTOR=1.333333
Qt screen QRect(0,0 1920x1080) ... dpr 1.33333
```

1280x720 是最小布局；部分表格需要滚动，属于预期行为。4K 下 LLVMpipe CPU 会明显上升。

## 7. 部署到 SE9

### 7.1 首次准备

```bash
ssh linaro@10.80.40.30
cd /data/product_test/qt_console
sudo ./setup_runtime.sh
```

`setup_runtime.sh` 会准备 `runtime-libs/`（指向 `/opt/sophon` 的 FFmpeg/libsophon）
和 input 组权限；`runtime-libs` 不会覆盖系统 libdrm/EGL。

### 7.2 更新二进制

```bash
# 本机
scp qt_console/dist-bmcv/product-test-console \
  linaro@10.80.40.30:/tmp/product-test-console.new

# 板子
ssh linaro@10.80.40.30 '
  sudo cp /data/product_test/qt_console/build/product-test-console \
    /data/product_test/qt_console/build/product-test-console.bak-$(date +%Y%m%d-%H%M)
  sudo systemctl stop product-test-console.service
  sudo cp /tmp/product-test-console.new /data/product_test/qt_console/build/product-test-console
  sudo chmod 755 /data/product_test/qt_console/build/product-test-console
  sudo systemctl start product-test-console.service
'
```

### 7.2.1 OTA 自动更新

从 OTA 2.2.3+ 起，软件升级包会包含
`qt_console/build/product-test-console`（及可选的 kiosk 二进制），
升级完成后 `scripts/ota_update.py` 会自动重启正在运行的
`product-test-console` / `product-test-ui`。上面的手工 scp 流程保留为
离线/应急回滚方式。

`package_ota.sh` 默认从 `qt_console/dist/product-test-console` 取二进制；
如使用硬件视频版，可设置
`PT_CONSOLE_BIN=qt_console/dist-bmcv/product-test-console ./scripts/package_ota.sh`。

### 7.3 服务检查

```bash
systemctl is-active product-test-console.service
systemctl show product-test-console.service -p NRestarts --value
tail -50 /data/product_test/log/product-test-console.log
```

正常应有：

```text
run_console: panel 2560x1440, QT_SCALE_FACTOR=1.333333
Qt screen QRect(0,0 1920x1080) ... dpr 1.33333
```

### 7.3.1 部署后一致性校验（必做）

**后端与 Qt 控制台必须来自同一个分支/提交**，不要只更新其中一边。部署完在开发机上执行：

```bash
scripts/verify_deploy.sh 10.80.40.30 linaro
```

检查项：

- `product-test.service`、`product-test-console.service` 均为 active
- `GET /api/health` 正常
- `GET /api/v1/camera/status` 返回 **HTTP 200**（不是 503）且包含 `cameras`
- 控制台当前会话日志没有旧的 `board marked offline`
- 打印控制台二进制 md5 和后端版本，便于记录/比对

任何一项失败脚本都会以非 0 退出，不要继续上线。

背景：旧后端在板内预览服务 `127.0.0.1:8091` 不可达时让 `/camera/status` 返回 503，
旧控制台连续 3 次失败会把整页判离线，连直连的屏幕相机 RTSP 也停掉。现在后端返回
200 降级状态（回归测试 `backend/tests/test_camera_api.py`），控制台也只标记前/后两路、
不再停屏幕相机 RTSP，形成双层兜底。

### 7.4 回滚

```bash
sudo cp /data/product_test/qt_console/build/product-test-console.bak-* \
        /data/product_test/qt_console/build/product-test-console
sudo systemctl restart product-test-console.service
```

对齐前 MVP 版本保留为 `product-test-console.rollback-mvp`。

## 8. 页面使用要点

### 8.1 工单任务

1. 输入 8 位产测码 → **获取工单**
   - `POST /idh/work-order`
   - 自动 `POST /idh/import` 把本机 SN/MAC 导入号池
2. 选择测试类型（生产 / 接口 / 老化）和工位
   - 生产：`POST /production/loop/tasks/batch`，按工位固定 IP 创建循环任务
   - 接口/老化：`POST /tests/cluster` + `/start`
3. 历史工单：`GET /idh/work-orders`，查看结果 `GET /idh/work-orders/{code}`
4. **回填结果**：`POST /idh/fill`
5. 工位 IP 在「配置管理 → 工位/平台」维护；没有工位时不能建任务
6. **SE13 / 只有 Device SN 的工单**：平台只下发 Device SN，SN/MAC 列显示
   「设备回读」，不会把 Device SN 复制成 SN；烧录或测试结束读取设备
   `/factory/OEMconfig.ini` 后，工单详情自动显示真实 SN/MAC，并回传 IDH identity

### 8.2 生产测试

- 工位准备可折叠；字段：产品线、u-boot/系统 IP、工位号、测试配置、SN/MAC、固件、TFTP Root、产品/模块/DTS
- 循环任务表：工单/任务号、状态、轮次、SN/MAC、进度、当前步骤、PASS/FAIL、操作
- TFTP 进度：
  - 当前步骤下显示 `x / y 个文件`
  - 下方按工单聚合显示文件数/MB/速度（2s 轮询 `/production/tftp/status`）
- 失败任务显示 **FAIL**，可**恢复**；除已停止外都可**取消**
- 工位准备折叠状态保存在 `QSettings("product-test","qt-console")`
- **SE13 工位循环**：产品线可选 SE13；只用 Device SN，不需要 MAC 号池。
  创建任务时先原子取「本工单下一个未使用 Device SN」并**立即标记 used**
  （不是 reserved），另一个工位再创建时只会取下一个 unused，不会拿到同一个号；
  worker 第一轮沿用该号。随后生成 `oem_<工位IP>.bin` 并原子写入
  `data/Firmware/<LINE>`、全局共享目录、固件包目录（有号才生成，不影响创建）。
  SE13 的 OEM 块里 SN0/MAC0/MAC1 全为 0，DEVICE_SN 和产品字段按任务配置填写；
  U-Boot 会把设备内置 SN/MAC 合并后再写 boot1，平台不会覆盖设备原有 SN/MAC。
  SM13 同样在创建任务时原子取走一对 SN/MAC 并立即标记 used；两个工位并发
  创建时只会有一个占到同一组号，另一个自动取下一组，不会再出现 SN 重用。
  SE13/SM13 都会在创建任务时立即生成 `oem_<工位IP>.bin`（SM13 含 SN/MAC）。
- **取消任务时的号释放**：本轮未测试通过（还没开始/失败/取消）→ 预取的
  SN/MAC 释放回 `unused`，不会被永久占着；本轮已经通过 → 保持 `used`，
  避免同一 SN 被烧到第二块板。
- **产品专属 TFTP root**：TFTP root 跟着当前产品线走，不再按客户端 IP 固定绑定。
  创建/启动任务时按产品线（或 DTS_TYPE 推断）切到 `data/Firmware/<LINE>`
  （SE13 / SM13，如 `/data/product_test/data/Firmware/SE13`），并把固件包内容
  （boot.scr/fip.bin 等）用硬链接同步进该目录；OEM 文件 `oem_<IP>.bin` 也写在
  该目录。多个产品同时产测时由当前运行任务的产品线决定 root（同一时间只跑
  一个产品的 TFTP），页面传空或传全局 `/data/tftp` 都会落到产品目录。
- **SE13 OEM SN 校验**：设备启动、SSH 就绪后读取 `/factory/OEMconfig.ini`
  的 `DEVICE_SN`，与本轮产测认领的 Device SN 比较。不一致时立即断开本次
  SSH，等 20 秒重连重读，首次不一致后最多重试 3 次（共 4 次读取）；
  仍不一致则本轮测试 FAIL。
  SM13 保持原来的 4 次 / 5 秒校验。
- **设备身份回传**：OEM 校验通过后立即读取设备实际 `SN / MAC0 / MAC1`，
  按 `POST /public/test/{test_code}/identity`（或带工单号的旧路径）回传工单
  平台；`device_sn` 用 OEM 的 DEVICE_SN。同时把真实 SN/MAC 写回本地工单
  快照的 `items`（`test_key` 保持不变），工单测试结果/历史详情直接显示回读值。
  回传失败不影响本轮测试，进入 `idh_outbox` 等网络恢复后补传。

### 8.3 配置管理

- 「工位/平台」：最多 10 个固定工位 IP；工单平台地址/启用/自动回填
- 「软件升级」（OTA）：
  - 当前版本、清单地址、定期检测/间隔
  - 检查更新、发现新版本说明、立即更新
  - 升级中 1.5s 轮询进度；有测试任务运行时会禁用升级
  - 升级会重启产测服务，失败自动回滚

### 8.4 调机预览

- 前/后：优先 MJPEG，失败回退 JPEG 快照
- 屏幕相机：快照 + 黑屏检查；可 DRM 全屏
- 屏幕相机实时内嵌：`BmcvVideoSource::startFrames` + `scale_bm`，25fps（源在线时）
- 相机断开时每 30s 自动重试实时流，期间回退快照

### 8.5 外观检测

按 SN/日期查询抓拍，正反面按 `(sn, captured_at)` 配对，缩略图点击查看大图；
图片解码走 FFmpeg，避免 SE9 上 Qt JPEG 插件的 libjpeg ABI 冲突。

## 9. 测试

### 9.1 单元测试

```bash
cmake -S qt_console -B /tmp/qt-build -DPT_BUILD_TESTS=ON
cmake --build /tmp/qt-build -j"$(nproc)"
cd /tmp/qt-build && ctest --output-on-failure
```

当前：`test_theme`、`test_api_client`，2/2 通过。

### 9.2 页面截图

```bash
QT_QPA_PLATFORM=offscreen ./product-test-console \
  --screenshot /tmp/shots --size 1920x1080 --api http://127.0.0.1:8099/api/v1
```

建议同时在 `1280x720` 下检查滚动/分页是否正常。

### 9.3 后端契约（只读示例）

```bash
B=http://10.80.40.30:8099/api/v1
curl -s $B/../health
curl -s $B/production/config | head
curl -s $B/production/loop/tasks | head
curl -s $B/production/tftp/status | head
curl -s $B/production/stations
curl -s $B/idh/work-orders | head
curl -s $B/system/version
curl -s $B/system/update/status | head
```

### 9.4 TFTP 自检（不启动真实流程）

```bash
# 在板子上
sudo bash -c 'cd /data/product_test && PYTHONPATH=/data/product_test \
  python3 - <<PY
from backend.services.production.flow_manager import get_flow_manager
fm = get_flow_manager()
t = fm._tftp
t.set_root("/data/product_test/data/Firmware/cv84x6/tftp")
t.configure("0.0.0.0", 69)
assert t.start()
flow = {"flow_id": "selftest", "oem_file": "oem_10_80_40_150.bin", "logs": []}
try:
    fm._tftp_selftest(flow, {"port": 69}, "tftp", True)
    print("SELFTEST_OK")
finally:
    print("\n".join(flow.get("logs") or []))
    t.stop()
PY'
```

## 10. 排障

### 10.1 画面模糊 / 分辨率不对

- 看启动日志 `run_console: panel ... QT_SCALE_FACTOR=...` 和 `Qt screen ...`
- 面板模式强制错误时，用 `PT_SCREEN_MODE=1920x1080` 覆盖，或在 `cursor.json` 显式写 mode
- 1440p 下 CPU 高是 LLVMpipe 合成成本；可退回 1080p 或降低相机帧率

### 10.2 切页卡顿

- 检查是否为相机 RTSP 连接超时：应已由 `AVIOInterruptCB` 修复，`stop()` 从约 2s 降到 0ms
- 用 `PT_GUI_PROBE=1` 抓 `GUI stall` 日志
- OEM 页卡顿已通过懒加载 tab、固定列宽、10s 时钟优化

### 10.3 相机无画面

```bash
curl -s http://10.80.40.30:8099/api/v1/camera/status
curl -s -o /tmp/front.jpg -w '%{http_code}\n' \
  'http://10.80.40.30:8099/api/v1/camera/snapshot?cam=front&res=720p'
```

- `source_ok=false`/503：查相机网络（板子 eth1 `192.168.150.0/24`、ARP、RTSP 端口）
- 屏幕相机 `192.168.150.10` 在线时可走内嵌实时流；断开会自动重试
- `/camera/status` 返回 200 但 `preview_online=false`：板内 8091 预览服务没装/没起，
  只影响前/后两路；屏幕相机 RTSP 不受影响（控制台不会再整页判离线）
- 只有返回 503 才说明后端还是旧版本，先按 7.3.1 部署并校验

### 10.4 `Wrong JPEG library version`

- 服务已设置 `LD_PRELOAD=/lib/aarch64-linux-gnu/libjpeg.so.8`
- 控制台自身 JPEG 解码走 `ui/image_decode.*`（FFmpeg），不依赖 Qt qjpeg

### 10.5 `准备失败: TFTP 自检失败`

- 检查 TFTP root 下的文件名：
  - auto_tftp：`oem_<设备IP>.bin`、`boot.scr`
  - 非 auto：会话目录 `oem.bin` + `<包名>/boot.scr`
- 当前 main v2.2.2 已修复自检使用实际 OEM 文件名；板上前端 `flow_manager.py` 应与 main 一致
- 直接手工拉取：
  ```bash
  python3 - <<'PY'
  import socket, struct
  # 发送 RRQ 拉 oem_<ip>.bin / boot.scr，见第 9.4 节
  PY
  ```

### 10.6 OTA 无法升级

- `GET /system/update/status` 看 `can_update` / `active_tests`
- 有测试任务运行时会禁止升级；先停止任务
- 清单地址无法访问时 `check_error` 会显示原因
- 升级失败会自动回滚；必要时用二进制备份手工回滚

### 10.7 服务反复重启

- `tail -100 /data/product_test/log/product-test-console.log`
- 检查 `~/.config/product-test/qt-console.conf` 的 `last_route` 是否指向会触发崩溃的页面
  （历史问题已修：相机页 JPEG 解码）
- `systemctl show product-test-console.service -p NRestarts`

## 11. Git 工作流

### 11.1 拉取/更新 main

参考仓库在 `product_test_main`，分支已配置本地 remote `main`：

```bash
git fetch main main
git merge --no-ff main/main
# 处理冲突（qt_console 一般无冲突）
```

冲突原则：共享文件（`backend/`、`frontend/`、脚本）以上游 main 为准；
`qt_console/` 以本分支实现为准。

### 11.2 推送

```bash
git push origin feature/qt-main-parity     # 仅推特性分支
```

不要推送 `main`，除非明确要求。

### 11.3 备份分支

- `backup/pre-main-merge`：第一次合并 main 前
- `backup/pre-v220-sync`：同步 v2.2.1 前
- `agent/qt-parity-a..f`：各 workstream 原始分支

## 12. 已知限制 / 偏差

1. Qt 没有 WebRTC 栈：调机预览用 MJPEG/JPEG 快照；屏幕相机支持硬件 RTSP 内嵌。
2. 图表为 QPainter 自绘，不是 ECharts。
3. 1280x720 是紧凑布局，部分表格横向滚动；4K 未实测，CPU 会更高。
4. 全局 `UpdateNotifier` 弹窗未复刻，OTA 在「配置管理 → 软件升级」手动操作。
5. 生产详情以页面内卡片呈现，不是 main 的宽幅模态框。
6. 接口测试是扁平 tests 队列，没有 main 的接口集群卡片。
7. 旧 IDH 号段预览/释放/outbox 入口按新 main 移除；后端接口仍保留。
8. 硬件相关（相机源、产测设备、老化设备）的实机行为需要现场条件验证。

## 13. 接口测试按工位循环（Web 后端，Qt 页面接入说明）

接口循环与生产循环平行：每个工位固定 IP。测试用的 Device SN **不再取设备当前
SN**，而是从产测码对应的工单里按顺序原子领取（`interface_loop_sn_claims`），
测试任务和 OEM bin 都用这个工单 SN；设备实际 SN 只用于提示不一致。
接口循环也会保持 TFTP 69 端口、root 指向本产品目录，供 U-Boot 自动 TFTP 使用。
服务重启后 `running` 任务自动恢复。

### 13.1 数据表

- `interface_loop_tasks`：任务/工位/状态/计数/当前 Device SN/上次通过 SN/当前 test_id
- `interface_loop_runs`：每轮 `cycle/device_sn/test_id/passed/fail_items/error/时间`

### 13.2 HTTP API（前缀 `/api/v1/interface/loop`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/tasks/batch` | 按 `station_nos` 批量创建并启动；响应 `{code:0,data:{items:[task],errors:[{station_no,error}]}}` |
| GET | `/tasks` | 任务列表（按创建时间倒序） |
| GET | `/tasks/{id}` | 任务详情，含最近 30 条 `runs` |
| GET | `/tasks/{id}/runs` | 仅轮次记录 |
| POST | `/tasks/{id}/start` | 重新启动 worker（暂停/异常后可用） |
| POST | `/tasks/{id}/pause` | 暂停；正在跑的测试结束后停在两轮之间 |
| POST | `/tasks/{id}/resume` | 恢复运行 |
| POST | `/tasks/{id}/stop` | 停止并中止当前测试 |
| DELETE | `/tasks/{id}` | 停止并隐藏任务 |

批量创建请求字段：

```json
{
  "station_nos": [1, 2, 3],
  "test_code": "ABCD1234",
  "wo_no": "WO-20261223-001",
  "profile": "SE13-S64",
  "test_type": "se13_interface_test",
  "product_model": "SE13",
  "test_options": {},
  "max_cycles": 0,
  "max_consecutive_failures": 3,
  "sn_same_wait_seconds": 30,
  "sn_same_retries": 3,
  "test_timeout": 3600,
  "dry_run": false
}
```

`test_options` 为空且带 `wo_no/test_code` 时自动取 IDH 批次配置。`dry_run=true`
只解析工位/IP 并返回 `items/errors`，不创建任务。

### 13.3 状态与字段（Qt 页面直接用）

`status` 枚举：

| 值 | 含义 | Qt 建议显示/按钮 |
|---|---|---|
| `running` | 运行中 | 绿色，可暂停/停止 |
| `pausing` | 当前测试完成后暂停 | 黄色，可停止 |
| `paused` | 已暂停（工单无可用 SN、设备不可用/SSH 不可达、启动失败） | 黄色，可恢复/停止 |
| `stopped` | 已停止/达到计划轮次 | 灰色，可恢复/删除 |

失败原因看 `current_step` 与 `message`：`current_step=error` 表示 worker 异常
（如 SSH 连接工位失败），`current_step=paused` 且 `last_error=device_sn_not_changed`
表示换板检测超时。`last_error` 保存最近错误文本。

任务字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 任务 ID |
| `name` / `station_no` / `station_ip` | string/int/string | 工位信息 |
| `test_code` / `wo_no` / `profile` / `test_type` / `product_model` | string | 测试参数 |
| `current_device_sn` | string | 本轮读到的 DEVICE_SN |
| `last_passed_sn` | string | 上一轮通过的工单 Device SN |
| `current_cycle` | int | 已开始轮次 |
| `total_pass` / `total_fail` | int | 累计通过/失败 |
| `consecutive_failures` | int | 当前连续失败数 |
| `last_result` | `pass`/`fail`/空 | 最近一轮结果 |
| `current_test_id` | string | 当前接口测试 ID（可跳测试详情） |
| `current_step` / `message` | string | 当前步骤/中文说明 |
| `runs` | array | 详情接口返回的最近轮次 |

`runs[]` 字段：`cycle/device_sn/test_id/passed/fail_items/error/started_at/finished_at`。

### 13.4 测试记录 / IDH 回填使用的 SN

接口循环启动测试时把本轮读到的 `DEVICE_SN` 作为 `params.serial_number` 传入，
`TestManager.create_test()` 直接写入 `task.serial_number`，采集设备信息时不会再用
`fw_printenv serial_number` 覆盖。

普通接口测试（非循环）从 `/factory/OEMconfig.ini` 同时读 `SN` 和 `DEVICE_SN`，
并按当前工单号池 `IDH-<wo_no>` 的实际 `sn0` 选择：Device-SN-only 工单选
`DEVICE_SN`，同时下发 SN/Device SN 的工单选 `SN`；查不到号池时 SE13 优先
`DEVICE_SN`，其它线优先 `SN`。这样 `auto_fill_on_complete()` 的
`_sn_in_work_order()` 才能匹配到绑定并回填 IDH。

### 13.4.1 设备探测与 OEM 拉取进度

- 设备 SSH 探测：每次连接超时 **5 秒**，失败后每 5 秒重试；累计 **5 分钟**
  仍连不上 → 任务 `paused`，消息“网络连接失败：300s 内无法连接 …”
- TFTP 监听：设备拉取 `oem_<工位IP>.bin` 时任务步骤显示
  “设备正在拉取 OEM”；拉取完成后显示“OEM 已拉取完成（512B），U-Boot 烧录中”
- 设备 SSH 就绪后显示“OEM 烧录完成，开始接口测试”，然后进入用例执行

### 13.5 Device SN 顺序领取 / 单轮规则

- 任务创建和每轮开始都从 `idh_work_orders` 的 items 顺序里原子领取第一个未
  claim 的 Device SN（claim 表 `interface_loop_sn_claims`）；多工位并发不会领到
  同一个 SN
- 同一任务暂停/失败后恢复，会复用它未完成的 claim（同一 SN）；成功标记
  `passed`，失败标记 `failed`，取消时释放未通过的 claim
- 测试任务 `serial_number` 和 `oem_<IP>.bin` 都使用这个工单 SN；设备实际
  DEVICE_SN 不一致只记日志提示，不改变本轮测试号
- 一块板只跑一轮；失败立即 `stopped`；成功后 SSH 不断开时停在 `waiting_unplug`，
  断开后才进入下一轮并领取下一个工单 SN
- `max_cycles>0` 达到轮次后 `stopped`

**失败后“恢复”= 重新开始**：任务因接口测试失败进入 `stopped`（`last_result=fail`、
`current_step=failed`）后，点击“恢复”会先清空上一轮失败记录——删除该任务的
`interface_loop_runs` 历史、清空 `last_result/last_error/current_test_id`，轮次与
通过/失败计数归零，再把状态置为 `running`，重新领取同一个未完成 SN 并测试。
详情页因此不再显示上一次的 FAIL 和 case 结果，而是从空记录开始，测试执行到哪
一项就显示哪一项（详情弹窗每 2s 刷新当前测试的 steps）。暂停后恢复（未失败）
不受影响，不会清空记录。

**SE13 接口测试身份回传**：OEM 烧录完成、SSH 就绪后立即异步读取设备
`SN / DEVICE_SN / MAC0 / MAC1` 并上传 `POST /public/test/{wo}/{code}/identity`，
不等测试结果；测试结束（成功或失败）时结果回填的 `result` 里也带上这四个
回读字段。接口循环按工单顺序认领的 SN 直接视为本工单有效 SN，不再依赖
`oem_bindings` 才允许回填。若平台以“SN/MAC 已存在（已绑定其它 Device SN）”
拒绝，身份报文体保留在 `idh_outbox` 待补传，并在日志中记录冲突。

**接口循环保持 TFTP 端口**：创建/恢复接口循环任务、以及每轮启动测试前，都会
确保内置 TFTP 服务在 69 端口运行，root=`data/Firmware/<LINE>`，extra root=
固件包目录；这样 U-Boot 自动 TFTP 可直接拉 `oem_<IP>.bin`/`boot.scr`。任务暂停
时端口保持；任务停止/失败/达到轮次，且没有其它接口任务或生产流程使用时关闭。
不同产品线同时占用不同 root 会明确报错（单 TFTP 实例限制）。

**接口循环也生成 OEM bin**：接口循环任务在创建时（设备可达）以及每轮读取
Device SN 时，会用设备实际身份刷新 `oem_<工位IP>.bin`：SM13 写实际 SN/MAC，
SE13 写 SN/MAC 全 0 + 实际 DEVICE_SN。写入 `/data/tftp`、`data/Firmware/<LINE>`、
固件包目录；接口循环本身不烧录，文件供 U-Boot 自动 TFTP 使用。

**接口循环的单轮/换板规则**：

- 一块板只跑一轮；本轮测试失败 → 任务立即 `stopped`，不再重试/开下一轮
- 本轮通过但工位设备 SSH 仍连接 → 停在 `waiting_unplug`，不自动开下一轮；
  等设备断电/换板（SSH 断开）后，再等新设备 SSH 就绪才进入下一轮
- 完成的测试 `current_test_id` 会保留，详情中间栏持续显示本轮 case 结果，
  直到下一轮开始或手动停止，不再只闪一下然后只剩轮次记录

**人工检查项**：循环任务无人值守，会把
`led_check / hdmi_check / power_key_check / reset_key_check / rtc_cell_check`
显式写成 `false`（仅删除 key 不够，profile 里的默认启用会把它重新打开），
`config_service` 对 `source=interface_loop` 再做一次强制关闭，避免卡在 900s
的人工确认交互上。需要人工确认的项目请使用单次接口测试。

**Profile**：批量创建时后端会按产品型号校验 profile；传错（如 SE13 工单传了
SM13 profile）会自动换成同名型号的 profile。

**上传校验**：设备端脚本自己生成的额外文件（如
`audio_test/ref/test_v218.wav`）只告警不判失败；文件缺失或 MD5 不一致仍然失败。
SE13 音频回环脚本已把录音改到 `/tmp`，不再污染测试目录。

### 13.6 Web / Qt 入口

- 「工单任务 → 接口测试 → 勾选循环任务（按工位）」调用批量接口；
  接口测试的 `profile` 按工单产品型号自动匹配（如 SE13 工单用 SE13 profile），
  不再固定用生产配置里的 SM13 profile。
- 「接口测试」页顶部显示循环任务表，3s 轮询，支持暂停/恢复/停止；
  有 `current_test_id` 时可点「查看测试」进入 `/test-run/{id}` 查看步骤和日志。
- **测试日志补拉**：`/test-run/{id}` 不再只依赖 WebSocket 推送。页面打开时先调
  `GET /tests/{id}/logs?after_seq=0` 拉取已有日志，之后每 1.5s 按 `after_seq` 增量
  轮询，WebSocket 日志与轮询结果按 `时间戳+来源+内容` 去重。因此页面晚打开、
  刷新、甚至后端重启后仍能看到历史日志（日志同时落盘到
  `log/run_<test_id>.jsonl`，内存缓冲最多保留 2000 条）。
- Qt 控制台：IDH 页「接口循环测试」创建；接口页循环任务卡可「任务详情」弹窗
  查看状态、当前步骤、当前测试 case 和最近轮次。
- **DTS**：接口测试页不再在进入/切产品线时自动弹「DTS 配置」。DTS 优先取
  本地固定值，其次取所选 profile，最后取产品线默认值；只有完全取不到时才提示
  人工配置。产测码/接口循环由后端按 profile 运行，不需要工人在页面上专门配置 DTS。

