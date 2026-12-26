# 三种桌面形态定义

同一套 FastAPI 后端可以被三种“桌面”访问。三者只改变**显示层**，测试数据、号池、
TFTP、结果库完全共用。

```text
                    ┌──────────────────────────────┐
                    │  FastAPI :8099 + SQLite      │
                    │  TFTP / mediamtx / 生产流程  │
                    └──────────────┬───────────────┘
                                   │ REST / WebSocket
          ┌────────────────────────┼────────────────────────┐
          │                        │                        │
   ┌──────┴──────┐          ┌──────┴──────┐          ┌──────┴──────┐
   │ web         │          │ kiosk       │          │ native      │
   │ 浏览器      │          │ Qt 壳 + Vue │          │ 纯 Qt       │
   │ 任意 PC     │          │ Qt WebEngine│          │ Qt Widgets  │
   └─────────────┘          └─────────────┘          └─────────────┘
```

## 1. 定义

| 形态 | 名称 | 显示端 | 服务 | 入口 |
|---|---|---|---|---|
| A | `web` | 任意浏览器/PC | `product-test.service`（+ mediamtx） | `http://<盒子IP>:8099/` |
| B | `kiosk` | SE9 HDMI | `product-test-ui.service`（Qt WebEngine） | `http://127.0.0.1:8099/#/production` |
| C | `native` | SE9 HDMI | `product-test-console.service`（Qt Widgets） | 本机 REST `/api/v1` |

### A. web（网页打开）

- 组件：FastAPI + `frontend/dist`，浏览器访问
- 不占用 HDMI；可以和 kiosk/native 同时存在
- UI 就是 main 的 Vue 页面，功能随 main 更新
- 适合：工程调试、办公室/远程操作、浏览器大屏
- 相机：浏览器 WebRTC
- 资源：由浏览器所在 PC 承担

### B. kiosk（Qt 壳 + Vue）

- 组件：`qt_kiosk/`（Qt WebEngine 容器）加载本机 `http://127.0.0.1:8099`
- UI 与 main Vue 完全一致，不需要在 Qt 里重写页面
- 占用 HDMI；与 native、`SophonHDMI` 互斥
- 适合：需要“和网页一模一样”的现场 HDMI 展示
- 相机：Chromium WebRTC
- 资源：Chromium 较重，SE9 上 CPU/内存占用最高
- 构建：`qt_kiosk/build_aarch64.sh`；离线包内有预编译 `qt_kiosk/prebuilt/product-test-ui`
- 安装：`install.sh --with-kiosk`，或手工安装 `qt_kiosk/product-test-ui.service`

### C. native（纯 Qt）

- 组件：`qt_console/`（Qt Widgets 原生控制台）
- 13 个页面原生重写，REST 调用与 web 相同的 `/api/v1`
- 占用 HDMI；与 kiosk、`SophonHDMI` 互斥
- 适合：产线长期运行、低资源占用、需要硬件相机/DRM 的场景
- 相机：MJPEG/JPEG 快照 + 硬件 H.264/HEVC 解码 + BMCV `scale_bm`（内嵌 25fps）/ DRM overlay
- 资源：最低；但功能更新需要跟随 main 合并后再编译
- 构建/部署：见 `qt_console/README.md`、`docs/qt-main-parity-usage.md`
- 安装：`install.sh --with-console`（需要 `qt_console/dist/product-test-console`），OTA 2.2.3+ 也会携带并重启该二进制

## 2. 对比

| 维度 | web | kiosk（Qt+Vue） | native（纯 Qt） |
|---|---|---|---|
| UI 来源 | main Vue | main Vue | 原生重写 |
| HDMI | 不占用 | 占用 | 占用 |
| 资源占用 | 浏览器端 | 高（Chromium） | 低 |
| 功能更新 | 改 main 前端即可 | 改 main 前端即可 | 需同步 Qt 代码并重编 |
| 相机 | WebRTC | WebRTC | MJPEG/快照 + 硬件 RTSP |
| 首屏/交互 | 依赖浏览器 | 与网页一致 | 原生控件 |
| 离线安装 | 支持 | 离线包内置 kiosk | 需带 Qt 二进制 |
| 推荐场景 | 调试/远程 | UI 完全一致的过渡方案 | 产线正式运行 |

## 3. 服务与互斥

```text
product-test.service            FastAPI :8099（三种形态共用）
product-test-mediamtx.service   WebRTC/RTSP 预览（web/kiosk 需要）
product-test-ui.service         kiosk（Qt WebEngine）
product-test-console.service    native（纯 Qt）
SophonHDMI.service              厂商 HDMI UI（需停用）
```

HDMI 同一时间只能有一个客户端：

- `kiosk` 与 `native` 互斥
- 两者都要先停用 `SophonHDMI.service`
- `web` 不占 HDMI，可与任意一种共存

### 切换脚本

仓库提供 `scripts/desktop_mode.sh`：

```bash
sudo scripts/desktop_mode.sh status     # 查看当前状态
sudo scripts/desktop_mode.sh web        # 只保证后端运行，打印访问地址
sudo scripts/desktop_mode.sh kiosk      # HDMI 切到 Qt WebEngine kiosk
sudo scripts/desktop_mode.sh native     # HDMI 切到纯 Qt 控制台
```

等价的手工命令：

```bash
# kiosk
sudo systemctl disable --now product-test-console SophonHDMI
sudo systemctl enable --now product-test-ui

# native
sudo systemctl disable --now product-test-ui SophonHDMI
sudo systemctl enable --now product-test-console

# web（不影响 HDMI 服务）
sudo systemctl start product-test product-test-mediamtx
```

## 4. 构建与部署

### web

```bash
sudo ./install.sh                 # 后端 + frontend/dist + mediamtx
# 浏览器访问 http://<盒子IP>:8099/
```

### kiosk

```bash
# 服务器构建
cd qt_kiosk && ./build_aarch64.sh
# 或使用 install.sh 的离线预编译
sudo ./install.sh --with-kiosk
```

### native

```bash
# 服务器构建（不要在 SE9 上编译）
cd qt_console && ./build_aarch64_bmcv.sh
# 板子首次运行
cd /data/product_test/qt_console && sudo ./setup_runtime.sh
# 安装 unit、部署二进制，见 qt_console/README.md
```

## 5. 状态与配置差异

| 项目 | web / kiosk | native |
|---|---|---|
| 产品线选择 | 浏览器 `localStorage` | QSettings `ui/product_line` |
| 当前页面 | URL hash | QSettings `ui/last_route` |
| 主题 | main CSS token | `ui/theme.*` 同一套 token |
| 测试数据 | 后端 SQLite（共用） | 后端 SQLite（共用） |
| 号池/TFTP | 后端（共用） | 后端（共用） |

切换形态不会丢测试数据，但**产品线/当前页面**在不同显示端各自保存。

## 6. 验收要点

- 三种形态都能登录/打开同一后端，健康检查 `GET /api/health` = 200
- kiosk/native 切换后 HDMI 只显示一个界面，`systemctl status` 中另一个为 inactive
- `SophonHDMI.service` 在 kiosk/native 下必须 inactive
- web 不影响 HDMI 上正在运行的 kiosk/native
- native 状态栏显示本机 eth0/eth1 IP 和链路；点击可看网口详情
- kiosk 页面刷新（F5）后仍停留在 `#/production`

## 7. 选择建议

| 场景 | 建议 |
|---|---|
| 研发/调试、远程看结果 | web |
| 现场 HDMI 需要与网页完全一致、资源充足 | kiosk |
| 产线正式运行、要求低 CPU/稳定 | native |

后续如果要做“开机自动选择形态”，建议在 `/etc/product-test/desktop_mode` 写入
`web|kiosk|native`，由开机脚本读取后调用 `scripts/desktop_mode.sh`。
