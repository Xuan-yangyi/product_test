# Qt 原生控制台分支（feature/qt-main-parity）

本分支在 **main v2.2.1 功能** 的基础上，增加了 SE9 HDMI 上使用的 **原生 Qt 控制台**（`qt_console/`）。
Web 产测界面保持不变；原生控制台通过同一套 FastAPI 接口工作，用于替代 WebEngine kiosk。

- 分支：`feature/qt-main-parity`
- 远端：`origin/feature/qt-main-parity`（GitHub `Xuan-yangyi/product_test`）
- 当前 main 同步基线：v2.2.1 + 二维码识别 / Vatilon 相机路径 / cam_screen 超时等 6 个修复
- 完整使用说明：[`docs/qt-main-parity-usage.md`](docs/qt-main-parity-usage.md)
- 验收清单：[`qt_console/PARITY_CHECKLIST.md`](qt_console/PARITY_CHECKLIST.md)
- 视频路径：[`qt_console/VIDEO_BMCV.md`](qt_console/VIDEO_BMCV.md)

## 三种桌面形态

同一后端支持三种显示形态，切换只影响显示层，不丢测试数据：

| 形态 | 显示端 | 服务 | 入口 |
|---|---|---|---|
| `web` | 任意浏览器/PC | `product-test.service` | `http://<盒子IP>:8099/` |
| `kiosk` | SE9 HDMI | `product-test-ui.service` | Qt WebEngine + main Vue |
| `native` | SE9 HDMI | `product-test-console.service` | 纯 Qt 控制台（本分支） |

```bash
sudo scripts/desktop_mode.sh status   # 查看当前 HDMI 归属
sudo scripts/desktop_mode.sh web      # 浏览器访问（不占 HDMI）
sudo scripts/desktop_mode.sh kiosk    # HDMI 切到 Qt 壳 + Vue
sudo scripts/desktop_mode.sh native   # HDMI 切到纯 Qt
```

kiosk 与 native 互斥，两者都会停用 `SophonHDMI.service`。
完整定义与对比见 [`docs/desktop-modes.md`](docs/desktop-modes.md)。

## 能做什么

13 个页面全部可用：工单任务、生产测试、老化测试、接口测试、测试结果/详情/AI 报告、
OEM 数据、外观检测（原 SN 抓拍）、调机预览、配置管理、设备管理、新建产品型号。

界面使用 main 的暗色设计：200px 导航、36px 状态栏、20px 内容边距、`#1a1a2e/#16213e/#0f3460/#409eff` token；
分辨率自适应（1080p/1440p/4K，逻辑布局 1920x1080）；
相机预览走硬件 H.264/HEVC 解码 + BMCV `scale_bm`，源在线时 25fps。

**桌面网络信息**：状态栏显示本机网口摘要
`网络 eth0 10.80.40.30 ↑`（当前验证板只有 eth0；↑/↓ 为链路状态），
点击可打开「本机网络状态」对话框，查看主机名、后端在线状态、网口/IP/掩码/MAC/链路/收发流量。

## 前置条件

- 盒子：SE9 / CV84x6，Ubuntu 22.04 用户态，HDMI 显示器
- 板子运行时：
  - Qt 5.15（系统包）
  - `libdrm`
  - `/opt/sophon` 下的 libsophon / sophon-ffmpeg
  - `/data/product_test/qt_console/runtime-libs`（`setup_runtime.sh` 生成）
- 后端：main v2.2.1 的 `product-test.service`，监听 `127.0.0.1:8099`
- 构建：开发服务器上的 arm64 Docker（**不要在 SE9 上编译**）

## 快速开始

### 1. 构建（开发服务器）

```bash
cd qt_console
./build_aarch64_bmcv.sh       # UI + 硬件视频，输出 dist-bmcv/product-test-console
```

只编 UI（无相机硬件路径）时用 `./build_aarch64.sh`。

### 2. 部署到 SE9

```bash
scp qt_console/dist-bmcv/product-test-console \
  linaro@10.80.40.30:/tmp/product-test-console.new

ssh linaro@10.80.40.30 '
  sudo cp /data/product_test/qt_console/build/product-test-console \
    /data/product_test/qt_console/build/product-test-console.bak-$(date +%Y%m%d-%H%M)
  sudo systemctl stop product-test-console.service
  sudo cp /tmp/product-test-console.new /data/product_test/qt_console/build/product-test-console
  sudo chmod 755 /data/product_test/qt_console/build/product-test-console
  sudo systemctl start product-test-console.service
'
```

首次使用先执行 `sudo ./setup_runtime.sh` 准备 `runtime-libs` 与 input 组权限。

### 3. 检查

```bash
systemctl is-active product-test-console.service
tail -50 /data/product_test/log/product-test-console.log
```

正常日志包含：

```text
run_console: panel 2560x1440, QT_SCALE_FACTOR=1.333333
Qt screen QRect(0,0 1920x1080) ... dpr 1.33333
```

更完整的部署后校验（推荐每次部署都跑）：

```bash
scripts/verify_deploy.sh 10.80.40.30 linaro
```

它会检查 `product-test.service` / `product-test-console.service`、`/api/health`、
`/api/v1/camera/status` 是否返回 200 且带相机列表，以及控制台日志里是否还出现旧的
`board marked offline` 行为。任何一项不满足都会以非 0 退出。

## 部署一致性（重要）

曾经出现过「Qt 控制台是新分支、后端还是旧版本」的混部：旧后端在板内预览服务
（`127.0.0.1:8091`）不可达时让 `/camera/status` 返回 503，控制台连续失败 3 次就把整页
判离线，连**不依赖 8091 的屏幕相机 RTSP** 也停掉，表现为预览几秒一卡、频繁掉线。

现在的保证分三层：

1. **后端契约**：`/api/v1/camera/status` 在 8091 不可达时返回 **200 降级状态**
   （`preview_online=false`，前/后两路标离线），不再 503；
   回归测试：`backend/tests/test_camera_api.py`。
2. **控制台兜底**：即使后端仍是旧版（503），`CameraPage` 也只把前/后两路标离线，
   **不会停止屏幕相机 RTSP**，状态接口恢复后自动续流。
3. **部署校验**：后端与 Qt 控制台必须来自**同一个分支/提交**；部署后运行
   `scripts/verify_deploy.sh`，失败就不要继续上线。

部署时建议同时记录指纹，便于排查混部：

```bash
git -C /path/to/product_test rev-parse --short HEAD
md5sum qt_console/dist-bmcv/product-test-console
ssh linaro@10.80.40.30 'md5sum /data/product_test/qt_console/build/product-test-console; \
  curl -s http://127.0.0.1:8099/api/v1/version'
```


### 4. 调试运行（不装服务）

```bash
cd /data/product_test/qt_console
export PT_CONSOLE_API=http://127.0.0.1:8099/api/v1
./build/product-test-console --windowed --route production
```

## 显示适配

服务通过 `run_console.sh` 启动：

- 读取 HDMI 首选模式，计算 `QT_SCALE_FACTOR = min(w/1920, h/1080)`（限制 1~3）
- 逻辑布局始终 1920x1080，按面板物理像素渲染
- `cursor.json` 不强制 mode，EGLFS 使用显示器原生模式

| 面板 | Scale |
|---|---|
| 1920x1080 | 1.000 |
| 2560x1440 | 1.333 |
| 3840x2160 | 2.000 |
| 1280x720 | 1.000（最小布局） |

强制某个模式：`PT_SCREEN_MODE=1920x1080`（环境变量或写进 unit）。

## 生产测试/工单任务要点

- 工位 IP 在「配置管理 → 工位/平台」维护（最多 10 个）
- 工单任务：输入 8 位产测码 → 获取工单并自动导入 SN → 选测试类型/工位 → 批量建任务
- 生产任务：TFTP 按文件进度、失败显示 FAIL、可恢复/取消、工位准备可折叠
- 配置管理 → 软件升级：检查/下载/安装/回滚 OTA；有测试任务运行时会禁止升级

## 测试

```bash
cmake -S qt_console -B /tmp/qt-build -DPT_BUILD_TESTS=ON
cmake --build /tmp/qt-build -j"$(nproc)"
cd /tmp/qt-build && ctest --output-on-failure
```

离屏截图：

```bash
QT_QPA_PLATFORM=offscreen ./product-test-console \
  --screenshot /tmp/shots --size 1920x1080 --api http://127.0.0.1:8099/api/v1
```

后端契约与 TFTP 自检命令见 [`docs/qt-main-parity-usage.md`](docs/qt-main-parity-usage.md) 第 9 节。

## 常见问题（详见完整文档第 10 节）

| 现象 | 处理 |
|---|---|
| 画面模糊 / 错位 | 看 `run_console` 日志；用 `PT_SCREEN_MODE` 覆盖模式 |
| 切页卡顿 | 相机 RTSP 中断已修复；可用 `PT_GUI_PROBE=1` 抓卡顿 |
| 相机无画面 | 查 `camera/status`、eth1 192.168.150.x、RTSP 端口 |
| `Wrong JPEG library version` | 确认 unit 的 `LD_PRELOAD=libjpeg.so.8` |
| TFTP 自检失败 | root 下应有 `oem_<设备IP>.bin` 与 `boot.scr` |
| OTA 不能升级 | 查 `system/update/status` 的 `can_update/active_tests` |

## 回滚

- 二进制：覆盖 `product-test-console.bak-*` 后重启服务
- 对齐前 MVP：`product-test-console.rollback-mvp`
- 后端/配置：升级前备份在 `/data/product_test/...bak-*`

## 注意

- 本分支只影响 Qt 控制台与相关文档；Web 产测的安装与使用方式不变。
- 不要在本分支上修改 `main` 的部署约定；合并 main 时后端/前端以上游为准。
