# Qt 控制台 main 对齐验收清单

分支：`feature/qt-main-parity`（基线 `feature/qt-native-console-v2` + main 参考 `product_test_main@182b2ab`）

验收时间：2026-12-22
验收环境：x86 Qt 5.15.3 容器（`QT_QPA_PLATFORM=offscreen`）渲染 1920×1080 截图；
接口契约对 SE9 `10.80.40.30:8099`（后端 2.2.1；历史契约在 `10.80.40.31`）只读验证；
aarch64 + BMCV 构建产物用于部署。

## 功能 checklist

- [x] 左侧导航 200px、状态栏 36px、内容 padding 20px、卡片圆角 4px
- [x] 桌面本机网络信息：状态栏显示 eth0/eth1 IP 与链路（↑/↓），点击打开
      网口详情（主机名、后端在线、IP/掩码/MAC/链路/收发流量）
- [x] 三种桌面形态已定义并文档化：web（浏览器）、kiosk（Qt WebEngine +
      main Vue）、native（纯 Qt）；`scripts/desktop_mode.sh` 可查看/切换，
      kiosk 与 native 互斥，`docs/desktop-modes.md` 记录对比与部署方式
- [x] 生产/接口页布局对齐 main：生产 16px padding + 18px 标题 + 420px 准备列
      + 14px 表单行距；接口 24px 标题 + 1400px 居中 + 4 列用例网格；卡片
      body padding 20px、控件高度 ~32px；未扫描/未选设备时隐藏对应卡片
- [x] 分辨率自适应：`run_console.sh` 读取显示器首选模式并计算 Qt scale
      （1080p→1.0、1440p→1.333、4K→2.0，小屏保持 1.0），逻辑布局始终
      1920x1080，按面板物理像素渲染；`cursor.json` 不再强制模式
- [x] 1280x720 最小布局检查：`--size 1280x720` 截图逐页检查，测试结果页
      改为可滚动 + 自适应列宽（分页条不再压住表格），其余页面可滚动/正常
- [x] 导航项与 main 一致（SM13 时 9 项：生产/老化/接口/结果/OEM/外观检测/调机预览/工单任务/配置）
- [x] 产品线切换（Athena2 / SE13 / SM13），QSettings 持久化；非 SM13 隐藏生产测试并回退接口测试
- [x] 生产测试：工位准备、循环任务表、6 步流程状态、接口测试进度、实时日志、新建/暂停/恢复/取消、人工交互、完成弹窗
- [x] 接口测试：IP 段扫描、设备表、用例勾选（19/23）、DTS 配置、自动测试队列、启动/停止、进度/日志
- [x] 老化测试：IP 段扫描、设备表、老化参数、集群启动/停止/恢复、节点卡、温度/轮耗时曲线、老化历史查询/归档下载
- [x] 测试结果：统计卡、筛选、分页、跨页勾选、CSV 导出、详情跳转
- [x] 测试详情：概览、步骤表、老化日志/系统日志/AI 分析 tab、404 空状态
- [x] AI 报告：Markdown 渲染、返回/刷新、过期 404 空状态
- [x] OEM 数据：SN/MAC 号池、CSV 导入、固定名导入、绑定查询/导出
- [x] 从调机预览切到其他页不再卡 6 秒：`BmcvVideoSource` 的 RTSP 连接/读取
      增加了 `AVIOInterruptCB`，相机不可达（丢 SYN）时 `stop()` 从 2075 ms
      降到 0 ms；UI 探针实测 camera→OEM `goTo` 79 ms（之前要等 RTSP 超时）
- [x] 100 行 SN/MAC 表点击/重绘不卡：列模式从 `ResizeToContents` 改为固定宽度
      + SN/MAC 列 Stretch；SE9 实测 fill 3 ms / repaint 0 ms（旧模式首次重绘
      在负载下到 6.3 s，离屏基准 142 ms -> 56 ms）
- [x] 状态栏时钟 1 s -> 10 s：2560x1440 EGLFS/LLVMpipe 下每秒整屏合成会让
      控制台常驻 ~28-34% CPU，改后空闲 ~5%，点击响应明显改善；时钟显示
      `HH:mm`，可用 `PT_CLOCK_INTERVAL_MS` 调整
- [x] OEM 打开不再卡屏：由“同时拉取 SN/MAC/绑定并一次性插入”改为只加载当前
      tab，其余 tab 首次切换时加载；填充时关闭 view 更新。SE9 实测
      `filled pool "sn" 100 rows in 3 ms`，打开时只请求 `oem/pool/sn`。
- [x] 外观检测（原 SN 抓拍）：SN/日期查询、正反面配对、缩略图缓存、大图缩放
- [x] IDH 工单：配置保存、拉单/号段/导入/释放/回填、待回传 outbox
- [x] 配置管理：Profile 列表/新建/删除、DTS、OEM 替换、测试选项、AI 配置、网络、存储
- [x] 设备管理：串口/网络/资源池/设备详情、新建产品型号入口
- [x] 新建产品型号：模板/测试类型/用例配置、POST product-models
- [x] 调机预览：前/后 MJPEG 流 + 快照回退、屏幕相机、黑屏检查、亮度/对比度、最近抓拍、DRM 全屏
- [x] 稳定性回归（非闪烁观测）：
      - 调机预览页 18:17:37–18:24:07 连续运行 6m30s，屏幕相机 JPEG 持续解码，
        `NRestarts=0`、无 `Wrong JPEG`；
      - 生产页 offscreen 运行 10 分钟，由 `timeout` 结束（exit=124），无崩溃；
      - 生产页服务持续运行 6m40s+，`NRestarts=0`，后端轮询正常。
- [x] 内嵌实时预览（192.168.150.10）：`h264_bm` + `scale_bm` 硬件解码/CSC，
      800x450 实测 25 fps；解码线程约 8% CPU，整机 CPU 约 55%（软件光栅化
      合成占主要部分）。前/后 IPC（.8/.9:8554）当前离线，卡片显式显示离线。
- [ ] 相机预览连续 5 分钟 DRM 双缓冲视频 soak + 肉眼无闪烁/撕裂：
      **未完成**。当前控制台日志只有早期（17:46 之前）的
      `DrmBmcvPresenter` 初始化记录，18:17 之后没有新的 presenter 初始化，
      因此尚不能声称完成过一次真实的 5 分钟 DRM 播放验证。前后相机
      `source_ok=false`，屏幕相机没有对准 HDMI，实验台也无法从 HDMI 采集
      画面。已提供 `PT_DRM_SOAK_MS` 无键盘 soak 入口；相机恢复后按
      `VIDEO_BMCV.md` 补测：确认日志出现两个 presenter 的 fb 初始化、
      持续 5 分钟无 `present failed`/`bm_memcpy_s2d_partial failed`，
      并在现场显示器上确认无黑闪/撕裂。

## main v2.1.17 新增功能对齐（b1c1fd4）

- [x] 生产测试：工位号、TFTP Root、工单/IDH 任务号列、TFTP 按文件进度
      （任务步骤 + 按工单聚合面板，2s 轮询 `/production/tftp/status`）、
      FAIL 状态、失败任务可恢复/取消、工位准备面板可折叠
- [x] 配置管理新增「工位/平台」tab：`GET/PUT /production/stations`
      （最多 10 个固定工位 IP）和 `GET/POST /idh/config`（平台地址/启用/自动回填）
- [x] 工单任务页重写：8 位产测码获取工单、自动导入本机 SN、历史工单、
      每个 SN 的生产/接口/老化结果、选择测试类型和工位、
      生产用 `/production/loop/tasks/batch`，接口/老化用 `/tests/cluster`，
      回填 `/idh/fill`
- [x] 导航：工单任务置顶并改名（与 main NavMenu 一致）
- [x] 后端/前端/语音资源/安装脚本已从 main `182b2ab..b1c1fd4` 合并到
      **feature/qt-main-parity 分支**；`main` 分支和 `product_test_main` 未修改
- [x] 契约测试（SE9；当前 10.80.40.30，历史 10.80.40.31）：`POST /idh/work-order` 返回 99 个 SN 与
      OEM 配置；`GET /idh/work-orders/5EHWKWSA` 返回 100 条
      production/interface/aging 结果；`GET /production/stations` 返回工位 1；
      `POST /production/loop/tasks/batch` dry-run 返回工位 1 与测试选项；
      `GET /production/tftp/status` 200
- [ ] 真实创建 IDH 任务/生产批量任务未在本次测试中执行（会写入外部 IDH 平台
      或在工位 1 启动实际产测），仅做了 dry-run 与参数校验；需要现场确认后再点

## 后端修复：多工位 TFTP 自检误报

- [x] 现象：新建任务后 `准备失败: TFTP 自检失败（板子会拉不到文件）: 文件不存在`
- [x] 原因：多工位改造后 OEM 文件名是 `oem_<设备IP>.bin`，auto_tftp 的
      TFTP root 是固件包目录；自检仍在拉旧的 `oem.bin` 和
      `<包名>/boot.scr`，服务端因此返回“文件不存在”
- [x] 修复（`backend/services/production/flow_manager.py`）：
      - 自检拉取 `flow["oem_file"]`（`oem_<ip>.bin`）
      - boot 脚本兼容 `boot.scr` 与 `<包名>/boot.scr` 两种 root 布局
      - TFTP 错误信息按 UTF-8 解码（不再乱码）
      - 非 auto_tftp 的 u-boot 变量也使用每工位 OEM 文件名
- [x] 板上验证：直接自检 `TFTP 自检通过（oem_10_80_40_150.bin/boot.scr）`；
      恢复真实任务后 `阶段 prepare 完成`、进入 `uboot(auto TFTP)`/`booting`，
      随后手动取消；任务 `stopped`，号池 SN 221 / MAC 121 已释放为 `unused`
- 部署：`/data/product_test/backend/services/production/flow_manager.py`
  （备份 `.bak-20261223-1026`），`product-test.service` 已重启，health 2.2.1

## main v2.2.1 同步（ef70564）

- [x] 导航「SN 抓拍」改名「外观检测」，页面标题、调机预览按钮/帮助同步
- [x] 配置管理新增「软件升级」tab：`GET/POST /system/update/config`、
      `GET /system/update/status`、`POST /system/update/check`、
      `POST /system/update/start`；显示当前版本、新版本说明、进度/状态/错误，
      升级中 1.5s 轮询，有测试运行时禁用“立即更新”
- [x] 上游 TFTP 自检修复（f32f780/9cdaabd）合并时以 main 版本为准
      （错误信息带文件名、UTF-8 解码），本地等价修复被覆盖
- [x] 其余同步：eth1 netplan、SN 监控/OCR、失败 SN 原工位重测、
      IDH 失败项去重、OTA/kiosk 离线包、VERSION 2.2.1（后端/脚本/资源）
- [x] 板上验证：`/system/version` = 2.2.1；`/system/update/config/status`
      正常；Qt 配置页实际请求 config/status 均 200；当前无新版本
- [ ] 未执行真实 OTA 升级（会重启产测服务），仅验证配置/状态/检查接口

## 后端契约（只读）

| 接口 | 状态 |
|---|---|
| `production/config` / `production/firmware` / `production/loop/tasks` | 200 |
| `test-types` / `test-types/sm13_interface_test/cases` / `show-config` | 200 |
| `config/profiles` / `config/network` / `config/storage` / `ai/config` | 200 |
| `devices/serials` / `resource-pool/status` | 200 |
| `results` / `results/statistics` / `result-batches` | 200 |
| `oem/rules` / `oem/pool/{sn,mac}` / `oem/bindings` | 200 |
| `captures` / `idh/config` / `idh/outbox` | 200 |
| `product-models` / `product-models/templates` | 200 |
| `camera/status` / `camera/latest-capture` / `camera/screen` | 200 |
| `ai/summary/report/<不存在>` | 404（页面显示“报告不存在或已过期”） |

没有出现 405/500；后端业务逻辑未修改。

## UI 对照

11 个主页面用 `--screenshot` 在 1920×1080 offscreen 渲染并逐张检查：
导航宽度、状态栏高度、卡片/表格/按钮/tag 颜色与 main token 一致；
无横向滚动、无重叠。已修复：
- 生产工位单元格 item 文本与 cell widget 重复绘制；
- OEM SN0/SN1 列过窄被省略；
- 生产任务表行高与工位列宽。

## 已知偏差（平台限制 / 范围裁剪）

1. main 的 WebRTC 预览在 Qt 中改为 MJPEG 流 + 快照回退；前/后相机后端未暴露 RTSP，DRM 全屏只对屏幕相机可用。
2. ECharts 图表改为 QPainter 折线（温度、轮耗时）。
3. 接口测试采用扁平 `tests` 队列，未复刻 main 的接口集群卡片、节点详情、syslog 弹窗与 OEM 烧录前置流程。
4. 老化页未实现节点详情弹窗、模块日志、AI 分析 tab；终态集群保留在页面供查看。
5. 生产详情用页面下方卡片（流程/进度/日志），未复刻 main 的宽幅模态框、用例明细表和 runs 表。
6. OEM“导入所选（目录文件列表）”未实现；上传 CSV 与固定名导入已实现。
7. 设备资源池接口只返回串口资源，没有 TPU/内存/磁盘字段，页面按真实结构展示并注明。
8. 配置管理：后端无 `GET .../test-options`、无 DTS 读取接口，页面从 profile 详情与 `oem/rules` 读取；AI 开关映射到 `auto_analyze_on_complete/error`。

## 构建与部署

- aarch64 构建：`pt-qtbuilder:arm64`（Ubuntu 22.04 + Qt 5.15 + libdrm + SDK
  libsophon 0.4.16 / sophon-ffmpeg），`PT_WITH_BMCV=ON`，最终产物 1,933,336 字节，
  md5 `3e51400c30826dfe6a89199d3c6cdc9d`（FFmpeg JPEG 解码 + 无键盘 soak hook）。
- 部署：2026-12-22 18:17 覆盖 `/data/product_test/qt_console/build/product-test-console`
  （md5 `3e51400c30826dfe6a89199d3c6cdc9d`）；中间构建
  `c9bc6fcdbeae641efdad488b40286053`（18:01）与首版
  `84372b62ba4e0614114e63d4b12e71ed`（17:46）。
- 回滚文件：
  - 对齐前 MVP（256,072 字节，md5 `4c26746f1d67b4cb9418126710cae29d`）：
    `product-test-console.rollback-mvp`、`product-test-console.bak-20261222-1746`；
  - 首版对齐构建、无 JPEG 修复（1,923,872 字节，md5
    `84372b62ba4e0614114e63d4b12e71ed`）：`product-test-console.bak-20261222-1801`；
  - 第二版（FFmpeg JPEG 修复、无 soak hook，1,924,760 字节，md5
    `c9bc6fcdbeae641efdad488b40286053`）：`product-test-console.bak-20261222-1808`。
- 服务：`product-test-console.service` `active`，`NRestarts=0`，内存 ~7%；
  `~/.config/product-test/qt-console.conf` 为 `last_route=production /
  product_line=SM13`，后端日志可见新壳层每 2–3s 请求
  `production/loop/tasks` 与 `tests/interactions/pending`，说明新 MainWindow
  与 ProductionPage 已实际运行。
- SE9 libjpeg 兼容问题与修复：
  1. 现象：首次进入调机预览/SN 抓拍（任何 Qt JPEG 解码）时进程 exit(1)，
     日志 `Wrong JPEG library version: library is 62, caller expects 80`，
     服务进入重启循环（`last_route=camera` 会把整个控制台拖进循环）。
  2. 原因：libsophon `libbmjpeg.so` 导出的 libjpeg62 符号覆盖了 Qt qjpeg
     插件编译时使用的 libjpeg8 ABI，版本检查直接退出。
  3. 代码修复：新增 `ui/image_decode.*`，`PT_WITH_BMCV` 构建改用 FFmpeg
     解码 JPEG/PNG，并缓存解码器与 sws；调机预览和 SN 抓拍不再调用
     `QImage::fromData`。已在板上用 arm64 测试程序连续解码 3 帧成功，并在
     调机预览页真实解码 `/camera/screen/snapshot` 的 JPEG（HTTP 200）。
  4. 环境兜底：unit 增加
     `Environment=LD_PRELOAD=/lib/aarch64-linux-gnu/libjpeg.so.8`，
     保护其他仍走 Qt qjpeg 的路径。
  5. 回归：`last_route=camera` 启动 12s，服务 `active`、`NRestarts=0`，
     日志无 JPEG 错误；恢复 `last_route=production` 后持续稳定。

## 5 分钟无闪烁验证步骤

1. 接好前/后相机，确认 `curl http://<board>:8099/api/v1/camera/snapshot?cam=front&res=720p` 返回 JPEG。
2. 打开“调机预览 → DRM 全屏”，保持 5 分钟，观察画面无黑闪/撕裂/斜切。
3. 同时 `tail -f /data/product_test/log/product-test-console.log`，不应出现
   `bm_memcpy_s2d_partial failed` / `present failed` / `double-buffer presenters`。
4. `Esc` 停止后再启动一次，确认 overlay 正常释放并重新显示。
