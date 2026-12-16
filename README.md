# Athena2 Web Product Test

> 嵌入式设备产测工具 — 从 QT 桌面应用迁移至 Web 网页方式，支持 SE9 / SE13 / SM13 / EVB 等 CVITEK 芯片平台。


[![Release](https://img.shields.io/badge/release-v2.1.3-blue)](https://github.com/Xuan-yangyi/product_test/releases)
[![Main](https://img.shields.io/badge/main-development-orange)](https://github.com/Xuan-yangyi/product_test)

> **生产部署（Release）**: `git clone https://github.com/Xuan-yangyi/product_test.git && cd product_test && git checkout v2.1.3 && ./init.sh`
>
> **开发调试（main）**: `git clone https://github.com/Xuan-yangyi/product_test.git && cd product_test && ./init.sh`

> ⚠️ **老化测试**: Release 不包含老化二进制（约 5.2GB），请从 [Wiki](https://wiki.sophgo.com/pages/viewpage.action?pageId=163064732) 下载并解压到 `data/AGING_test_files/soc_aging/`。

## v2.1.3 更新（三路预览 + HDMI 摄像头闭环）

- **三路预览**：调机预览新增「屏幕（HDMI）」窗口，与正面/背面同尺寸
- **HDMI 自动检测**：相机拍屏幕判有没有画面，替代人工点「HDMI 正常」，默认超时 60s
- **可配置**：屏幕相机地址、检测区域、阈值、超时都在 `cfg/camera_config.json`
- **相机地址约定**：正面 192.168.150.9 / 背面 192.168.150.8 / 屏幕 192.168.150.10

## v2.1.2 更新（SM13 产品线 + 生产批次隔离）

- **新增 SM13 产品线**：logo 下拉切换，与 SE13 并列；老化复用 SE13 的 cv84x6 老化包
- **SM13 接口测试（初版）**：烧录（OEM/SN/MAC）、基础检查（芯片/DDR/固件/eMMC）、以太网、USB
- **设备识别不区分**：SM13 与 SE13 同为 cv84x6，按当前选中的产品线执行
- **固定 DTS 按产品线隔离**：SE13 选 `cv84x6_se13v1_*`，SM13 只列 `cv84x6_sm13v1_*`
- **生产批次隔离**：号池批次筛选与展示，IDH 批次高亮；调试用本地批次，避免误消耗生产 SN
- **回填只认工单批次**：IDH 自动/手动回填只取本工单批次、烧录成功、已完成/失败的测试
- **结果页批次维度**：支持按批次筛选、展示与导出
- **DDR 检查回退**：`show_ddr` 返回 0GB 时读 /proc/meminfo，允许 2GB 预留偏差

## v2.1.1 更新（对接 IDH 协同平台）

- **工单对接**：左侧新增「IDH 工单」页，填平台地址 + 工单号 + 6 位产测码即可拉取工单生产信息与待测 SN
- **SN 导入号池**：工单待测 SN 一键导入 OEM 号池（批次 `IDH-{工单号}`），沿用现有选号烧录流程
- **结果回填**：测试完成后按开关自动回填，也可在页面手动批量回填；失败只记日志，不影响测试
- **凭证保护**：产测码落盘 0600，不写日志、不回显到前端；进程内限流 25 次/60s 避免触发平台限制
- **一并修复**：配置管理页 DTS_TYPE 编辑接口补齐到本版本（`PUT /config/profiles/{name}/dts`）

## v2.1.0 更新（兼容 SE9 盒子单机部署）

- **单机统一部署**：Web 产测、SN 抓拍、调机预览合并运行在同一台 SE9（BM1688）盒子；浏览器只访问盒子上的产测入口
- **DTS 配置弹窗**：进入 SE13 接口测试页自动弹窗固定 DTS；手动/自动流程逐台切换；未固定时拦截启动；DTS 已是目标值时跳过写 eMMC
- **静态连续测试默认化**：关闭 DHCP 即自动进入连续测试（不再需要单独的自动模式开关）；卡片显示「后台连续测试中 / 测试中止」，中止后可一键「恢复连续测试」
- **静态扫描优化**：静态模式默认只扫描 `.1`；自动扫描单 IP 使用 light 模式（只判活，跳过 SSH 设备信息），轮询间隔 3s
- **OEM 复测跳过**：板上 SN 已在当前号池绑定时，可「跳过烧录，仅做接口测试」，不占用/不修改号池
- **号池筛选**：SN/MAC 池默认只显示「未使用」，可切换未使用/已预留/已使用/全部
- **健壮性专项**：串口锁、SSH 超时与重连、任务生命周期、SQLite WAL、路径穿越、命令注入、日志轮转、健康检查等 20+ 项
- **配置对齐**：SE13 模板统一为 `SE13 S64-A0-A3-10`（含 `OEMconfig.ini`），同步 `burn_oem.sh` / `test_phoenix.sh`

---

## v2.0.8 更新

- **静态产线自动测试（非 DHCP）**：关闭 DHCP 后出现「静态产线自动测试」卡片
  - 选择配置模板后开启「自动模式」：持续扫描静态网段 → 发现 SE13 → 按模板 `DTS_TYPE` 自动切换 → 弹窗选号烧录 OEM → 自动执行接口测试 → 结果窗口确认后继续
  - 一次只处理一台设备；已测设备离线前不重复测试，支持「重置已测记录」
  - 烧录弹窗取消、DTS 切换失败、测试启动失败均有明确提示并继续/暂停
- **配置模板补充说明**：静态扫描区提示「自动测试默认按照配置模板执行」
- **烧录防重复**：烧录前读取板上已有 SN，非空则默认拦截并提示「该设备已烧录过 SN」；确需重烧需勾选「允许重新烧录」
- **结果弹窗**：测试完成显示成功/失败（失败原因），提示更换设备，按钮为「已换板，继续扫描」
- 卡片标题改为「静态产线连续测试」
- `GET /config/profiles/{name}` 增加 `dts_type`（从 OEMconfig.ini 解析），供自动流程使用

---

## v2.0.7 更新

- **OEM 烧录绑定「烧录OEM」**：「烧录OEM」默认勾选，点击「开始接口测试」时自动弹出 SN/MAC 选号窗口；烧录成功后自动启动测试，取消则测试不启动
- **单台限制**：OEM 烧录一次仅支持 1 台设备；批量测试请取消勾选「烧录OEM」
- **移除独立入口**：删除测试参数区单独的「OEM 烧录（选 SN/MAC）」按钮，避免两个入口
- **移除无效开关**：删除「烧录SN」「烧录MAC」复选框（后端本就跳过，由 `burn_oem.sh` 统一写入）
- **DTS 统一配置**（参考内部实现逻辑）：接口测试页扫描框右侧新增「DTS 配置」按钮
  - 扫描前固定 DTS（记忆在浏览器），开始测试时逐台切换到本次所有设备
  - 每次进入/刷新接口测试页都会弹出 DTS 配置窗（keep-alive 切回同样触发）；未固定 DTS 时阻止手动/连续测试
  - 配置管理页仍可编辑 Profile 的 DTS_TYPE 作为回退
- **已有 SN 可跳过烧录**：OEM 弹窗检测到板上已有 SN 时，提供「跳过烧录，直接测试」（按配置切 DTS 后直接开测）
- **配置管理页**：新增 DTS_TYPE 编辑与保存（写入 Profile 的 OEMconfig.ini）
- **开始按钮右侧**显示当前设备 DTS

---

## v2.0.6 更新（健壮性专项）

修复:
- **配置页测试选项刷新后回退**：保存此前只写 `index.json`，读取却优先 `profile.json`；现双写两处并按 `updated_at` 取较新值，`profile.json` 改为原子写入
- **删除运行中的集群无效**：`delete_cluster` 调用 `stop_test` 未 `await`，协程从未执行，子测试继续跑
- **串口并发未互斥**：锁在 `open()` 后立即释放；现持有到 `release_serial`，同一串口不会被两个任务同时占用；启动失败/取消时也会释放
- **SSH 命令卡死不释放线程**：`recv_exit_status` 本身无超时；现等待 `status_event` 超时后关闭 channel
- **前端未构建完整时后端起不来**：`assets/` 不存在不再 mount `StaticFiles`，服务可正常启动
- **OEM 烧录空选择 500**：增加 SN/MAC 非空且各 1 个的校验，避免 `IN ()` / `IndexError`
- **老化 SSH 重连永久等待**：设备离线等待增加 30 分钟上限，避免线程池被占满
- **结果查询重复建库连接**：`ResultService` 改为单例，避免每请求 `create_all`
- **上传文件名路径穿越**：OEM 配置上传取 `basename`，避免 `../` 覆盖配置
- **profiles/index.json 损坏导致全接口 500**：原子写；损坏时从各 profile 目录自动重建

健壮性:
- `start_test` 的 SSH 连接与设备信息采集移入线程池，避免阻塞 uvicorn 事件循环（多设备启动不再“假死”）

---

## v2.0.5 更新

- **AI 配置**：并入「配置管理」页右侧 Tab，可在 Web 端填写端点 / 模型 / API Key / 引擎偏好，保存后热加载；支持一键「测试连接」；Key 不回显（仅显示尾号）
- **接口测试 DHCP 开关**：默认关闭（静态 LAN 口，默认只扫描网关地址）；开启后使用动态网段
- **SE13 配置命名**：通用配置更名为 `SE13 S64-A0-A3-10`
- **SE13 OEMconfig 模板**：Profile 内置 `OEMconfig.ini` 固定字段模板（PRODUCT_TYPE/MODULE_TYPE/VENDER/DTS_TYPE/HW_VERSION/PRODUCT/CHIP）；SE13 下旧「写入OEM」开关隐藏并在后端跳过，SN/MAC 统一由 OEM 烧录弹窗处理，配置页按 profile 的 test_type 加载对应测试项（不再固定 SE9 用例）
- 老化测试保持不变（动态网段批量）

---

## v2.0.4 更新

- **音频回环自动测试**：新增 `check_audio_all.sh`，依次验证 case_a（group1 片内 mux）与 case_b（group2 直连）
  - 参考音频 8ch/16k/32bit/12s（`data/SE13_test_files/audio_test/ref/`），随平台自动上传
  - 判据：零样本 <5% 且样本成员匹配率 ≥0.90；输出 `QA_PASS_AUDIO` / `QA_FAIL_AUDIO`
  - 脚本自动提权（录音设备 root:audio），单次约 30s
- **上传增强**：测试文件上传支持子目录递归（`audio_test/ref/`），远端自动建目录授权
- **凤凰端子检查**：`test_phoenix.sh` 合并 CAN/RS232/RS485 双向校验（约 10s，`QA_PASS_PHOENIX`）；UI 已并入「外设自动检查」，CAN/RS232/RS485 任一勾选只执行一次（去重）
  - 默认勾选 16 项（CAN/RS232/RS485 合并为 1 个凤凰端子步骤，实际执行 13 步）：烧录OEM、芯片/固件/eMMC、音频/USB/CAN/RS232/RS485/IO、以太网/4G/WiFi、硬盘/上传/清理
  - 取消默认：设置接口标志、DDR 检查、人工检查项；RS232/RS485/CAN 合并到凤凰端子脚本
- **OEM 烧录（SE13）**：SN/MAC 号池（CSV 导入、`unused→reserved→used` 状态机、防抢号）+ 选号弹窗（左 SN 右 MAC，已用置灰）
  - 逐字段调用 `burn_oem.sh` 并回读校验；成功后写 **SN↔MAC 绑定总表**（SQLite，可导出 CSV）
  - 号池导入两种方式：固定文件名 `sn_pool.csv/mac_pool.csv` 一键导入，或目录内任选 CSV（记忆上次选择，记录文件名+MD5+批次）
  - DTS_TYPE 下拉 11 项 + 自定义，支持「仅切换 DTS」快速操作
  - 规则配置 `cfg/oem_rules.yaml`；接口 `/api/v1/oem/*`；新增「OEM 数据」管理页
- 接口测试模板默认启用音频检查

---

## v2.0.3 更新

- **测试结果页 AI 汇总分析**（右侧面板）：支持「勾选设备（跨页）/ 按测试批次 / 当前筛选」三种范围
- **产品线区分**：分析前勾选 SE13 / Athena2，报告内按产品线分节输出
- **页内大弹窗报告**：在当前页面弹窗全宽展示（不跳转新标签），支持打印 / 另存 PDF / 导出 HTML；落盘保留 30 分钟
- **人工确认逐项弹窗**：LED/HDMI/电源键/复位键/RTC 每项单独确认；接口标志仅在所有项通过后设置
- **执行阶段排序**：上传 → 烧录 → 自动测试 → 人工确认 → 接口标志 → 清理
- **详情页 AI 分析 Tab**：系统日志 / 老化日志 / AI 分析
- **AI 引擎优先级**：本地 Claude CLI 优先，失败自动回退 API Key；`provider: auto|claude|api`
- **AI 配置脚本**：`./setup_ai.sh` 一键配置端点/模型/Key 并热加载

---

## 架构

```
product_test/
├── backend/          # FastAPI 后端 (Python)
│   ├── api/          # REST API 路由
│   ├── engine/       # SSH/串口/SCP 设备通信层
│   ├── models/       # SQLAlchemy 数据模型
│   ├── services/     # 业务逻辑层
│   └── tests/        # 后端测试
├── frontend/         # Vue 3 + Element Plus 前端
│   └── src/
│       ├── api/      # HTTP 客户端
│       ├── components/ # 公共组件
│       ├── views/    # 页面视图
│       └── stores/   # Pinia 状态管理
├── cfg/              # 测试配置（产品型号、测试用例）
├── data/             # 运行时数据（SQLite 数据库、SN 抓拍图）
├── mediamtx.yml      # MediaMTX 配置（WebRTC 预览中继）
└── start.sh          # 一键启动脚本（前端构建 + MediaMTX + 后端）
```

## 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | Vue 3, Element Plus, Pinia, ECharts, Vite |
| 后端 | Python 3.10+, FastAPI, uvicorn |
| 数据库 | SQLite (SQLAlchemy ORM) |
| 设备通信 | paramiko (SSH), pyserial (串口) |
| 实时推送 | WebSocket |
| 预览中继 | MediaMTX (RTMP → WebRTC) |
| AI 分析 | 单测分析 + 批量汇总；Claude CLI 优先，API Key 兜底 |

## 功能特性

- **多平台支持**：SE9 (linaro)、SE13 (CV84X6)、EVB 等 CVITEK 芯片平台
- **测试类型**：老化测试、reboot 测试、CPU/DPU/JPU/TPU/VPU 模块测试
- **集群老化**：多设备并行老化测试，统一管理
- **实时监控**：WebSocket 实时推送测试步骤、日志、状态
- **系统日志**：通过 SSH + journalctl 实时采集设备系统日志
- **AI 分析**：详情页单测 AI 分析（系统日志/老化日志）+ 结果页批量汇总（自动定位失败设备 SN/IP）；引擎 **Claude CLI 优先，API Key 兜底**
- **SE13 产测**：/data/SE13_test_files/ + 2.4GB 老化包，产品线一键切换
- **历史数据**：SQLite 存储全部测试结果，支持多条件查询和统计
- **SN 抓拍**：SE9 识别到 SN 时抓取设备图入库，前端按 SN / 日期查询查看（详见下方「SN 抓拍」节）
- **调机预览**：板子双路相机实时画面中继到网页，调镜头时用（详见下方「调机预览」节）
- **暗色主题**：亮色/暗色主题切换

---

## 环境部署

### 环境要求

- Python 3.10+
- Node.js 18+ / npm 9+
- MediaMTX（WebRTC 预览用，见下方 §MediaMTX 部署）

### 1. 克隆 + 安装依赖

```bash
git clone git@github.com:Xuan-yangyi/product_test.git
cd product_test

# 后端依赖
cd backend && pip install -r requirements.txt && cd ..

# 前端依赖
cd frontend && npm install && cd ..

# AI 分析配置（可选，二选一）
./setup_ai.sh                    # 交互式：回车用默认端点/模型，再输入 Key
# 或非交互（推荐 CI/批量部署，Key 走环境变量，避免出现在 ps 命令行）
AI_API_KEY=sk-xxx ./setup_ai.sh --endpoint https://www.sophnet.com/api/open-apis/v1/chat/completions \
    --model DeepSeek-V4.1-Flash-1017 --test
```

### 2. MediaMTX 部署

调机预览链路是：**板子 ffmpeg 推 RTMP → 本机 MediaMTX 转 WebRTC → 浏览器 `<video>`**。MediaMTX 做纯协议转换（零编码），由 `start.sh` 自动拉起。

**安装（仅首次，本机 x86_64）**：

```bash
cd /tmp && wget https://github.com/bluenviron/mediamtx/releases/download/v1.8.0/mediamtx_v1.8.0_linux_amd64.tar.gz
sudo mkdir -p /opt/mediamtx && sudo tar xzf mediamtx_v1.8.0_linux_amd64.tar.gz -C /opt/mediamtx/
```

**配置 `mediamtx.yml`（可修改说明）**：

```yaml
rtmp: yes
rtmpAddress: :1935          # 板子推流入口；改端口要同步改板子侧 deploy/preview_supervisor.sh 的 RTMP 目标
webrtc: yes
webrtcAddress: :8889        # 浏览器 WHEP 端点；改端口要同步改 backend/api/camera.py 的 WHEP 代理目标
api: yes                    # :9997，查流状态：curl 127.0.0.1:9997/v3/paths/list
srt: no                     # 故意关掉，避端口 8000 冲突
logLevel: info
paths:
  cam_front:                # 增加相机就加一个 path
    source: publisher
    sourceOnDemand: no      # 常驻等推流（no = 不按需启动）
  cam_back:
    source: publisher
    sourceOnDemand: no
```

> 改任意端口/path 后，板子侧推流地址与后端 WHEP 代理目标要对应改。板子侧部署见 SN 抓拍板子仓库（链接见下方「SN 抓拍」节）。

### 3. 启动

```bash
# 开发模式（前后端分离，热重载）
cd backend && python3 -m uvicorn main:app --host 0.0.0.0 --port 8080 --reload   # 终端1
cd frontend && npm run dev                                                       # 终端2，端口 5173

# 生产模式（一键：构建前端 + 起 MediaMTX + 起后端 :8099）
chmod +x start.sh && ./start.sh
```

`start.sh` 依次做：① `npm run build` 构建前端 → ② `pkill -f mediamtx` 后用 `mediamtx.yml` 起 MediaMTX（`trap` 随脚本退出清理）→ ③ `uvicorn backend.main:app --port 8099`。
日志：MediaMTX → `mediamtx_run.log`，后端 → `uvicorn_8099.log`。

---

## SN 抓拍

SE9 识别到设备 SN 时，把 **SN + 命中帧设备图**推送到本系统入库；前端「SN 抓拍」页按 **SN + 入库日期范围**查询查看。v2.1 起支持正/反两面（一次命中同时抓正、背两张图，前端一张卡片并排显示）。该特性加法式，独立于老化测试。

- **落盘**：图片 `data/sn_captures/<SN>/<时间戳>_<side>.<jpg|png>`；元数据入 `data/results.db` 的独立表 `sn_captures`。
- **上传接口**：`POST /api/v1/captures`（multipart：`sn` 必填、`score`、`ts`、`side`、`image`）。
- **查询接口**：`GET /api/v1/captures`（`sn` / `start` / `end` / `limit` / `offset`）、`GET /api/v1/captures/{id}/image`。

> **板子侧（抓拍来源）部署与原理**不在本仓库，见 SN 抓拍板子端项目：
> <https://github.com/jokerliu223/sn_monitor_bm1688>
> 该仓库 README 讲板子侧环境部署、相机接法、systemd 单元、IP 改动对照；DB 表字段、`side` 列升级（`ALTER TABLE`）等细节见其 `docs/features/dual-camera.md`。

---

## 调机预览

前端「调机预览」页把板子两路相机的实时画面中继到网页，用来**调镜头位置/焦距**。链路：

```
浏览器 <video>  ←WebRTC←  本机 MediaMTX :8889  ←RTMP←  板子 ffmpeg(h264_bm)  ←RTSP←  相机
```

后端只做 WHEP 代理（`/api/v1/camera/webrtc/*` → `127.0.0.1:8889`），不让浏览器直连板子——板子网段对办公网不直接暴露，中继后换调机电脑零配置。板子地址默认 `http://10.80.40.68:8090`（环境变量 `PREVIEW_BOARD_BASE` 可覆盖，见下方 IP 表）。

### 相关 API

| 路径 | 方法 | 说明 |
|------|------|------|
| `/api/v1/camera/webrtc/config` | GET | 返回 WebRTC 配置 |
| `/api/v1/camera/webrtc/whep/{cam}` | POST | WHEP 代理：转发浏览器 SDP offer 到本地 MediaMTX |
| `/api/v1/camera/status` | GET | 双路相机状态 |
| `/api/v1/camera/latest-capture` | GET | 板子最近一次抓拍元信息（只读回显） |

> ⚠️ **中继路由必须用异步生成器**：`backend/api/camera.py` 的 MJPEG 中继路由与内部生成器必须 `async def` + `httpx.AsyncClient`，关闭上游用 `anyio.CancelScope(shield=True)`。写成同步生成器会在浏览器断开时泄漏上游连接，实测可把服务器拖死（soft lockup）。改这块时不要退回同步写法。

---

## API 概览

| 路径 | 方法 | 说明 |
|------|------|------|
| `/api/v1/tests` | GET/POST | 测试任务管理 |
| `/api/v1/tests/{id}/start` | POST | 启动测试 |
| `/api/v1/tests/{id}/stop` | POST | 停止测试 |
| `/api/v1/results` | GET | 查询历史结果 |
| `/api/v1/results/statistics` | GET | 结果统计 |
| `/api/v1/results/{id}/logs` | GET | 获取老化日志 |
| `/api/v1/results/{id}/syslog` | GET | 获取系统日志 |
| `/api/v1/ai/chat` | POST | AI 对话 |
| `/api/v1/ai/analyze/{id}` | POST | AI 快速分析 |
| `/api/v1/ai/claude-analyze/{id}` | POST | Claude 深度分析 |
| `/api/v1/cluster` | GET/POST | 集群管理 |
| `/api/v1/captures` | GET/POST | SN 抓拍（见上） |
| `/api/v1/camera/*` | GET/POST | 调机预览（见上） |
| `/api/v1/ws/{test_id}` | WebSocket | 实时推送 |

## 配置说明

测试配置位于 `cfg/` 目录：

- `test_case_config.ini` — 测试用例定义（步骤、参数、超时）
- `ui_config.ini` — 前端页面配置（步骤标签、分组）
- `show_config.ini` — 显示控制（哪些步骤需要展示）
- `SE9_cfg/` / `SE12_cfg/` / `EVB_cfg/` — 各平台配置文件
- `ai_config.json` — AI 分析配置（API 地址、密钥、模型）
- `network_config.yaml` — 产测网段

详细配置格式见各文件注释。

---

## IP / 配置改动对照表

| 改什么 | 文件 : 位置 | 现默认值 | 备注 |
|--------|-------------|----------|------|
| **板子 IP（预览中继源）** | `backend/api/camera.py:35` | `http://10.80.40.68:8090` | 环境变量 `PREVIEW_BOARD_BASE` 可覆盖；**此值为预览链路实际连的板子** |
| **后端监听端口** | `start.sh` 末行（生产）/ uvicorn 命令（开发） | `8099`（开发 `8080`） | |
| **前端开发端口** | Vite 默认 `5173`（未在 `vite.config.ts` 显式设置） | `5173` | 仅开发模式 |
| **前端→后端代理目标（开发）** | `frontend/vite.config.ts`（`server.proxy` 的 `/api`、`/ws`） | `http://localhost:8080` | 改开发后端端口要同步改这里 |
| **MediaMTX 端口** | `mediamtx.yml` | RTMP `:1935` / WebRTC `:8889` / API `:9997` | 改端口要同步改板子侧推流 + 后端 WHEP 代理 |
| **集群 / 接口测试扫描网段** | `frontend/src/views/ClusterAgingView.vue`<br>`frontend/src/views/InterfaceTestView.vue` | `10.80.40.1` ~ `10.80.40.254` | 扫描表单默认值 |
| **产测网段** | `cfg/network_config.yaml` | `192.168.1.0` | |

> **换 MediaMTX / 本服务器 IP**：本机 IP（`.57`）本身不写在本仓库，而写在**板子侧**仓库：RTMP 推流目标在 `deploy/preview_supervisor.sh`，上传目标在 `deploy/sn-uploader.service` / `tools/sn_uploader.py`。换服务器要改板子那边。

## License

Internal use — CVITEK.
