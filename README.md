# Athena2 Web Product Test

> 嵌入式设备产测平台 —— 从 Qt 桌面程序迁移到 Web，支持 **SE9 / SE13 / SM13 / EVB** 等 CVITEK 平台。
> 一台 SE9 盒子即可同时跑 Web 产测 + SN 抓拍 + 调机预览，浏览器访问 `http://<盒子IP>:8099`。

[![Version](https://img.shields.io/badge/version-v2.2.1-blue)](VERSION)
[![Main](https://img.shields.io/badge/main-development-orange)](https://github.com/Xuan-yangyi/product_test)

---

## 产品线

| 产品线 | 芯片 | 说明 |
|--------|------|------|
| SE9 | BM1688 | 盒子主控，产测 + 老化 |
| SE13 | cv84x6 | 接口测试、OEM 烧录、老化 |
| SM13 | cv84x6 | 接口测试（含 I2C/UART/风扇/PCIe/音频数字回环）、**生产测试流程** |
| EVB | BM1688 | EVB 板基础接口测试 |

---

## 一键安装（生产推荐）

```bash
git clone git@github.com:Xuan-yangyi/product_test.git /data/product_test
cd /data/product_test
sudo ./install.sh
```

默认会：

- 安装系统依赖（python3/venv/alsa-utils 等），创建 `.venv` 并安装 `backend/requirements.txt`；
- 使用仓库内 `frontend/dist`，不需要在盒子上装 node；
- 按架构（arm64v8/amd64）安装 MediaMTX v1.8.0 到 `/opt/mediamtx`，并自动把 `mediamtx.yml` 的 ffmpeg 路径改成 Sophon 实际路径；
- 停用系统 `tftpd-hpa`（以及仅用于 TFTP 的 `dnsmasq`），把 UDP 69 留给内置 TFTP；
- 安装并启动 `product-test.service`、`product-test-mediamtx.service`；
- 创建 `/data/tftp`、`data/Firmware/cv84x6/tftp`、`data/production`、`log/production`、`data/audio`。

常用参数：

| 参数 | 说明 |
|---|---|
| `--prefix /data/product_test` | 安装目录（默认） |
| `--no-mediamtx` | 不安装/不启动预览中继 |
| `--with-kiosk` | 同时启用 HDMI Qt kiosk（需要 `qt_kiosk/build/product-test-ui`） |
| `--system-python` | 不用 venv，使用系统 python3 |
| `--skip-apt` | 跳过 apt（离线/已装依赖） |
| `--skip-pip` | 跳过 pip（依赖已装） |
| `--offline` | 离线模式：使用 `deploy/wheels` + 本地 MediaMTX，不访问 apt/PyPI/GitHub |
| `--check` | 只做前置检查（发行版/systemd/Python/端口/磁盘/离线资源），不安装 |
| `--force` | 跳过前置检查的失败项 |

### 离线一键包

构建机执行：

```bash
./package_offline.sh arm64v8
```

生成 `product_test_offline_<commit>_arm64v8.tar.gz`，包含：

- 当前代码 + `frontend/dist` + `data/audio`
- `deploy/wheels/`（Python 3.10 / aarch64 wheels）
- `deploy/mediamtx_v1.8.0_linux_arm64v8.tar.gz`
- `install.sh`（`--offline` 模式）

打包脚本会按架构和 Python ABI 解析 `deploy/wheels/`，缓存不足时联网补齐。默认目标是 CPython 3.10。制作部署包时请使用干净的检出目录，并按需补齐硬件测试资源。换架构复用同一缓存时，归档只包含目标依赖。数据库、抓拍、日志、AI 报告和 OTA 备份不随包分发。

目标机：

```bash
mkdir -p /data/product_test
tar -xzf product_test_offline_<commit>_arm64v8.tar.gz -C /data/product_test
cd /data/product_test
sudo ./install.sh --offline
```

离线包要求目标机已有 Python 3.10 + pip（无 venv 时自动回退系统 python）；固件包仍需单独放到 `data/Firmware/cv84x6/tftp/`。

联网环境也可以直接：

```bash
sudo ./install.sh
```

验证：

```bash
systemctl status product-test --no-pager
curl -s http://127.0.0.1:8099/api/health
```

> `install.sh` 是生产盒子的 systemd 部署入口；`init.sh`/`start.sh` 只适合有 node 的开发机源码目录，不要在产测盒子上用它们。

---

## 部署（SE9 单机）

```text
/data/product_test          # 平台目录（代码 + cfg + data + 前端 dist）
/data/soph_SN               # 可选：SN 抓拍/调机预览（同盒部署时）
```

| 端口 | 用途 |
|------|------|
| 8099 | Web 产测（FastAPI + 预构建 Vue dist） |
| 1935 / 8889 | MediaMTX：RTMP 推流 / WebRTC 预览 |
| 8091 | SN 抓拍内嵌预览（同盒部署时） |
| 69/udp | 生产流程 TFTP（`auto_tftp` 模式下由外部 dnsmasq 提供） |

运行环境：Python 3.10（aarch64 wheel，纯 SQLite），**盒子不需要 node**——前端 `dist` 在构建机产出后随包发布。

### 服务管理（systemd）

```bash
sudo systemctl restart product-test              # 后端 :8099
sudo systemctl restart product-test-mediamtx     # 预览中继（需要时）
systemctl status product-test --no-pager
curl -s http://127.0.0.1:8099/api/health         # version 与安装目录的 VERSION 一致
```

> ⚠️ **不要用仓库里的 `init.sh` / `start.sh` 在生产盒子上启动**：
> `init.sh` 下载的是 amd64 版 MediaMTX；`start.sh` 会执行 `npm run build`（盒子无 node）并按端口 kill 进程，
> 与 systemd 管理的服务争抢 1935/8889/8099。它们只适合有 node 的开发机源码目录。

### 升级

离线升级包（含 `upgrade.sh`）用法：

```bash
cd /data && tar -xzf product_test_upgrade_*.tgz
sudo bash /data/product_test_upgrade/upgrade.sh                # 备份 + 覆盖 + 校验 + 重启
sudo bash /data/product_test_upgrade/upgrade.sh --restart-only # 仅重启服务
```

手工升级时同样只用 systemd：`sudo systemctl restart product-test`。

---

## 功能

### 接口测试
- 扫描/静态网段一键测试：芯片、固件、DDR、eMMC、以太网、USB、音频、CAN/RS232/RS485（凤凰端子合并）、IO、4G、WiFi、HDMI、硬盘、存储等
- **步骤并行**：上传/烧录串行，自动检查最多 2 路并行，USB/网络/音频等独占项单独跑（`TEST_PARALLEL_WORKERS=1` 可退回全串行）
- **HDMI 检查**有两个独立开关。`hdmi_camera_check` 自动判屏，相机不可达或抓帧失败时记失败。`hdmi_check` 需要人工确认。
- 以太网测试使用**固定 IP 打产测网段**（SM13 `.2` / SE13 `.3`），不再依赖 DHCP 网关
- 人工确认项（LED/电源键/复位键/RTC 电池）逐项弹窗
- 人工跳过单独计入 `skipped`，后续步骤仍可执行。暂停在步骤边界生效。停止会取消排队中的命令，已发出的同步命令须等底层 I/O 返回后才会释放设备。

### 生产测试（SM13）
- **单工位流程**：上电 → u-boot 刷机 → 测试 → 结果 → 恢复 DTS；OEM 选号复用号池弹窗，结束时显示绑定 SN/MAC 并提示换板
- **多工位循环**：最多 10 个工位并行（`/api/v1/production/loop/*`），任务落 `results.db`，支持暂停/恢复/重启续跑；TFTP 共享根目录，OEM 按 IP 命名（`oem_192_168_1_4.bin`）
- **auto TFTP**：`uboot.auto_tftp=true` 时不再主动下发 u-boot 命令，由设备自行从 TFTP 拉 `boot.scr`；每轮自动清理 SD 上的 `auto_tftp.done` 标记
- 失败快判：uboot 错误、ping 失败、TFTP 异常等直接判失败，不再空等
- `scripts/selftest_production.py`（免板自检）、`scripts/soak_production.py`（压测）

### 老化测试
- 按芯片自动选包：SE13/SM13 用 `data/AGING_test_files/se13_aging/cv84x6_soc_aging.tgz`；SE9 用 `soc_aging/athena2_soc_aging_v1_2_5.tgz`
- 上传幂等（按 MD5 跳过）、实时日志、结果回传
- 服务中断后，老化集群只恢复有启动成功记录且无失败步骤的监控，不重复烧录或启动老化。缺少记录时先核对板端状态。接口集群的“重新测试”会对未结束节点重跑原配置，包括启用的写入步骤。

### IDH 工单
- 填平台地址 + 工单号 + 产测码拉取待测 SN → 导入号池（批次 `IDH-{工单号}`）→ 测试结果自动/手动回填
- 多台盒子按 SN 尾号分配号段，回传后释放未用号

### AI 分析
- `cfg/ai_config.json` 配端点/模型/Key，测试完成可自动或手动分析日志（Key 不回显，留空表示不启用）

### 调机预览
- 三路：正面 / 背面 / 屏幕（HDMI），WebRTC 推流经 MediaMTX；屏幕相机可用于 HDMI 自动判屏

---

## 目录结构

```text
backend/        FastAPI 后端（api / services / engine / models）
frontend/       Vue3 + Vite 前端（dist 随代码入库，供盒子直接部署）
cfg/            配置（profiles、*_cfg、test_case_config.ini、production_config.json…）
data/           测试脚本与运行数据（results.db、抓拍、固件包、老化包）
deploy/         systemd 单元、cp210x 驱动包（build.sh/install.sh）
scripts/        自检与压测工具
oem_cfg_data/   OEM 配置数据
```

## 关键配置

| 文件 | 作用 |
|------|------|
| `cfg/profiles/` | 产品配置模板（SE9/SE13/SM13/EVB），含 `OEMconfig.ini`、测试勾选项 |
| `cfg/test_case_config.ini` | 各测试类型的用例开关 |
| `cfg/*_cfg/script_cmd_cfg.ini` | 用例 → 脚本命令/超时/判据 |
| `cfg/production_config.json` | 生产流程：串口、u-boot 命令序列、TFTP、`auto_tftp`、就绪/异常正则 |
| `cfg/camera_config.json` | 屏幕相机地址、ROI、阈值、超时 |
| `cfg/storage_config.json` | 日志/抓拍/报告存储位置（可切 SSD） |
| `cfg/ai_config.json` | AI 分析端点与模型 |

## 测试脚本

> **仅在专用测试工装上运行磁盘用例。** 部分 SE9 / EVB 脚本会卸载、重新分区和格式化目标设备。设备数量相符无法证明盘符正确。操作前请断开无关存储并逐一核对专用空盘，避免丢失数据。

`data/<产品线>_test_files/`：接口测试脚本（上传到 DUT 执行），判据通过输出 `QA_PASS_*` / `QA_FAIL_*` 哨兵。
- 外设检测不到时按**失败**处理并写明「未检测到」，与功能失败区分
- `data/SE9_test_files/data.bin`、`EVB_test_files/data.bin`（USB/硬盘读写校验用，47MB，不在 git 中，随部署包提供）

## 开发机回归

在独立 Python 3.10 虚拟环境中，从仓库根目录执行以下命令。pytest 使用临时配置、模拟设备和临时 SQLite。生产自检使用本机回环 UDP，测试不需要连接工装。完整检查需要 Bash、pip、GNU tar、`xxd` 和 `od`。

```bash
python -m pip install -r backend/requirements-dev.txt
python -m pytest -q
python -I scripts/selftest_production.py
(cd frontend && npm ci && npm run typecheck && npm run build)
```

浏览器回归使用构建后的 `frontend/dist`，由 Playwright 拦截 HTTP 并模拟 WebSocket 和 WebRTC。首次使用前在开发机安装测试工具，已有 Chromium 可用 `CHROMIUM_PATH` 指定可执行文件。

```bash
python -m pip install playwright
python -m playwright install chromium
python frontend/tests/smoke.py
```

提交前端变更时同步提交 `frontend/dist`。离线回归不覆盖真实串口、刷机、OEM 写入、介质读写、相机画质或断电恢复。上述项目需要在隔离工位单独验收。

## 版本历史

完整版本记录见 **[git_version.md](git_version.md)**。最近：

| Tag | 主题 |
|-----|------|
| **v2.2.1** | 软件 OTA、工单任务、TFTP 进度、OEM 校验与多失败语音 |
| v2.1.17 | 合入 fan-pwm 分支：多工位并行产测、auto TFTP 刷机、SM13 风扇/PCIe/音频数字回环/SD 等新用例；保留 HDMI 合并检查 |
| v2.1.16 | 以太网测试改固定 IP；生产页显示接口测试进度；流程结束弹窗 |
| v2.1.15 | 接口测试按 `oem_profile` 应用配置模板 |
| v2.1.13 | 生产流稳定性专项 + 自检/压测工具 |
| v2.1.11 | 生产流程结果同步到结果页并落盘 |
| v2.1.8 | 数据保存位置可切 SSD |
| v2.1.4 | 生产测试真机链路 + cp210x 驱动包 |

## 常见问题

| 现象 | 处理 |
|------|------|
| 打开页面只显示 `{"detail":"Frontend not built"}` | 盒子上没有 `frontend/dist`：用部署包里的 dist，或构建机执行 `npm ci && npm run build` |
| 生产流程一直等设备上线 | 检查外部 TFTP：`ss -ulnp \| grep :69`、`/data/tftp`、`dnsmasq` 状态 |
| 串口设备 `/dev/ttyUSB*` 不存在 | 安装 cp210x：`deploy/cp210x/install.sh`（换了内核要先用 `build.sh` 重编） |
| 老化测试点就失败 | 缺老化包，见上文路径；校验 `md5sum -c *.MD5`（需在包所在子目录执行） |
| 取消 HDMI 人工检查后仍抓帧 | 检查工单、配置模板和用例中的独立“HDMI 自动识别”开关 |

## 许可

内部使用。
