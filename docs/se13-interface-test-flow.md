# SE13 接口测试全流程（从拉产测码到 IDH 回填）

- 版本：**v1.0**
- 日期：2026-12-26
- 适用：产测平台 **2.2.27**，产品线 **SE13（X2）**，测试类型 `se13_interface_test`
- 现场基线与实测：SE9 平台工位 1 `192.168.1.9`，产测码 `AATEKHP8`（工单 `HQSN20261226001-ZB`，100 行 Device SN，35 个工单测试项），任务 `03e1ef0f2239` 第 1 轮通过（12 个步骤，11 过 1 跳过，约 37 秒）
- 代码基线：`feature/qt-main-parity` @ `0025e4c`（VERSION 2.2.27）

> 一句话：SE13 接口测试 = **按产测码拉 IDH 工单 → 按工位建"接口循环任务" → 每轮领一个 Device SN 并通过 SSH 写进板端 OEM → 板端按脚本跑 12 个测试项 → 结果/身份/日志回填 IDH**。全程不刷固件、不重启、不动板端 SN0/MAC。

---

## 1. 角色与数据流

```
IDH 协同平台 (192.168.1.5:8081/api)
        │  GET  /public/test/AATEKHP8            （工单快照：Device SN 列表 + 测试项）
        │  POST /public/test/AATEKHP8/identity   （回传设备身份：SE13 只传 device_sn）
        │  POST /public/test/AATEKHP8/sn         （回填测试结果）
        │  POST /public/test/AATEKHP8/log        （上传 syslog/run 日志）
        ▼
产测平台 SE9 (/data/product_test, uvicorn :8099)
        │  ┌─────────────── 拉工单并缓存：idh_work_orders / idh_batches
        │  ├─────────────── 接口循环 worker：interface_loop_tasks / _runs / _sn_claims
        │  └─────────────── 测试执行：POST /api/v1/tests → 12 个步骤
        ▼
SE13 被测板 (工位 1 = 192.168.1.9, linaro/linaro)
        ├─ /factory/OEMconfig.ini      （DEVICE_SN / 产品字段 / INTERFACE_FLAG）
        ├─ /data/SE13_test_files/      （每轮上传的测试脚本）
        └─ /dev/mmcblk0boot1           （OEM 区：burn_oem.sh 写入）
```

角色分工：

| 对象 | 职责 |
|---|---|
| IDH | 工单与产测码的唯一来源；接收身份/结果/日志 |
| 产测平台（SE9） | 拉工单、建循环任务、领号、SSH 烧 DEVICE_SN、发起并监控测试、回填 |
| SE13 板 | 提供 SSH；执行测试脚本；保存 DEVICE_SN/INTERFACE_FLAG |
| 操作员 | 换板（断电→上电）、在平台点停止/暂停/恢复、异常时人工处置 |

---

## 2. 前置条件

### 2.1 平台配置（一次性）

| 项 | 值（现场） | 说明 |
|---|---|---|
| IDH 对接 | `enabled=true`，`base_url=http://192.168.1.5:8081/api` | 配置管理 → IDH 工单 |
| 自动回填 | `auto_fill=true` | 测试结束自动回填结果 + 日志 |
| 产品线 | `line=SE13` | 平台按产品线选配置/脚本 |
| 工位 | 工位 1：`192.168.1.9`（工位 1-SE13），启用 | 配置管理 → 工位 IP 配置 |
| Profile | `SE13 S64-A0-A3-10`（`test_type=se13_interface_test`，`product_model=SE13`） | 产品类型 0x01 / 模块 S64-A0-A3-10 / DTS `cv84x6_se13v1_32G` |
| 产测码 | `AATEKHP8`（SE13 专用测试码，非正式工单） | 禁止使用 `9JP3UBCN`（正式工单，`forbidden_test_codes` 黑名单） |
| 固件烧录 | SE13 **关闭**（`flash_enabled=false`） | 接口循环不刷固件；只写 DEVICE_SN/产品字段 |

### 2.2 SE13 板（每个工位）

- 已烧录可启动固件，SSH 打开：`linaro/linaro`，默认 22 端口；
- 固定 IP 由 SD 卡 `config.txt` 提供（工位 1 = `192.168.1.9`）。**不要删除/修改卡上 `config.txt`**；
- `/factory/OEMconfig.ini` 可读（`read_oem.sh` 可执行），`/dev/mmcblk0boot1` 可写（`burn_oem.sh` 需要）；
- 板端 `bm_version` 可执行（固件版本检查用）；
- 夹具/外设按测试项接好：USB、SD 卡、网线（eth0/eth1）、音频回环、凤凰端子等。

### 2.3 平台本地资产

| 资产 | 路径 | 用途 |
|---|---|---|
| 测试脚本 | `data/SE13_test_files/` | 每轮打包上传到板端 `/data/SE13_test_files/` |
| 脚本命令/判定 | `cfg/SE13_cfg/script_cmd_cfg.ini` | 每个 case 的 `exec_cmd`、`pass_flag`、`fail_flag`、超时 |
| 固件版本 manifest | `data/Firmware/SE13/fw_version.json` → 回退 `cfg/SE13_cfg/fw_version.json` | `bm_version` 精确比对（SDK/libsophon/U-Boot/Kernel） |
| 板端烧号脚本 | `data/SE13_test_files/burn_oem.sh` | 由平台上传到 `/tmp/burn_oem.sh` 执行 |

> 说明：`data/SE13_test_files/` 在平台侧是"源目录"，板端目录每轮会先 `rm -rf` 再解压，避免残留旧脚本。

---

## 3. 阶段一：拉产测码（工单）

### 3.1 界面操作

1. Web/Qt 进入 **工单任务**（`/idh`）；
2. 输入产测码 **`AATEKHP8`** → 点「获取工单」；
3. 平台拉取成功后显示：工单号 `HQSN20261226001-ZB`、待测 100 行、产品型号 `SE13(S64-A0-A3-10)`、测试项列表；
4. 平台同时把本工单的 SN/MAC 导入本地号池（生产测试用；接口测试不依赖号池）。

### 3.2 接口调用链

| 步骤 | 调用 | 说明 |
|---|---|---|
| 1 | 前端 `POST /api/v1/idh/work-order {test_code:"AATEKHP8"}` | 拉工单（不导入号池） |
| 2 | `idh_service.fetch_work_order()` → `GET {base_url}/public/test/AATEKHP8`（若带工单号则 `/public/test/{wo_no}/{code}`） | IDH 3.0 推荐接口 |
| 3 | `code != 0` 抛错；否则 `_normalize_order_data()` | 规范化并落库 |
| 4 | `save_batch_options()` + `save_work_order()` | 写 `idh_batches` / `idh_work_orders`（工单快照） |
| 5 | `_apply_identity_overlay()` | 用 `idh_device_identity` 里已回读的真实 SN/MAC 覆盖显示 |
| 6 | 前端随后 `POST /api/v1/idh/import` | 把 Device SN/SN/MAC 导入号池（接口测试可忽略） |

### 3.3 工单字段（AATEKHP8 实测）

```json
{
  "test_code": "AATEKHP8",
  "wo_no": "HQSN20261226001-ZB",
  "wo_id": "fcf41478-1c5c-421d-ae5e-3014f2187930",
  "product_model": "SE13(S64-A0-A3-10)",
  "sn_count": 100,
  "sn_required": false,
  "mac_required": false,
  "production_qty": 100,
  "test_items": "35 项（test_options 由此展开）",
  "oem_config": {
    "product_type": "0x01", "module_type": "S64-A0-A3-10",
    "dts_type": "cv84x6_se13v1_32G", "hw_version": "V1.0",
    "product": "SE13", "chip": "CV84X6", "vender": "SOPHGO"
  }
}
```

工单行（`items[]`）核心字段：

| 字段 | 含义 |
|---|---|
| `device_sn` | **本轮测试的唯一键**（SE13 板端 DEVICE_SN，平台按它领号/回填） |
| `sn` | SE13 工单为空（`sn_required=false`），设备回读后仅用于展示/本地留档 |
| `mac0/mac1` | 设备回读值，仅展示/留档；SE13 **不回传** IDH |
| `test_key` | 规范化时固定的内部键（SE13 = `device_sn`），保证回读后结果仍能匹配 |

关键规则（SE13）：

- **产测码唯一来源是工单平台**：建循环任务时会再拉一次工单，用最新 `test_options`/`oem_config` 覆盖本地缓存（避免平台已删的项被旧缓存带进任务）；
- **设备 SN only**：工单 `sn_required=false` / `mac_required=false`，平台只认 `device_sn`；
- 产测码格式：8 位字母数字，自动去空格/连字符并转大写；正式工单码禁止用于测试。

---

## 4. 阶段二：创建"接口循环任务"

### 4.1 界面操作

1. 工单拉取成功后，弹出「选择测试类型」；
2. 选择 **接口测试**；
3. 勾选 **循环任务（按工位）**（不勾选则是一次性集群测试）；
4. 选择工位：**工位 1-SE13（192.168.1.9）**；
5. 点「创建」→ 平台按工位建任务并立即启动；
6. 页面跳到 **接口测试**，顶部「接口循环任务」表出现该工位任务，可点「详情」看 case 进展/轮次。

### 4.2 创建接口

```http
POST /api/v1/interface/loop/tasks/batch
{
  "station_nos": [1],
  "test_code": "AATEKHP8",
  "wo_no": "HQSN20261226001-ZB",
  "test_type": "se13_interface_test",
  "product_model": "SE13",
  "profile": "SE13 S64-A0-A3-10",
  "test_options": { "chip_type_check": true, "...": true },
  "max_cycles": 0,
  "max_consecutive_failures": 3,
  "sn_same_wait_seconds": 30,
  "sn_same_retries": 3,
  "test_timeout": 3600
}
```

### 4.3 后端处理顺序（`interface_loop_api.create_batch`）

1. 校验工位号 1~10、`test_type` 非空；
2. **正式工单黑名单**：`test_code in forbidden_test_codes` → 400；
3. **重新拉一次工单**：`fetch_work_order(wo_no, test_code)`，用平台 `test_options`/`oem_config` 覆盖请求体；
4. Profile 兜底：产品型号与 profile 不匹配时按 `SE13` 找 `cfg/profiles/SE13 *`，避免 SE13 沿用 SM13 模板；
5. **同工位互斥**：该工位已有 `running/pausing/paused` 任务 → **409**，不静默替换；
6. `manager.create()`：
   - 生成 12 位任务 ID，写 `interface_loop_tasks`（`status=running`，`current_step=starting`）；
   - `pregenerate_oem()`：先领一个 Device SN、生成 `oem_<工位IP>.bin`、打开 TFTP（为兼容 SM13；SE13 不拉取）；
   - 启动 worker 线程。

> 一个工位只保留一个任务；重复创建会先停掉旧任务（无活动任务时）。完成后可删除任务记录（`DELETE /tasks/{id}`），历史轮次保留在 `interface_loop_runs`。

---

## 5. 阶段三：每轮循环（worker 主流程）

对应代码：`backend/services/interface_loop.py::InterfaceLoopTask._run()`。

```
while 未停止:
  1. 刷新工位配置（配置管理改 IP 下一轮生效）
  2. 续租工位（TTL 120s；冲突→停止）
  3. 预算检查（max_cycles）
  4. 从工单按顺序领 Device SN（claim）
  5. 生成 oem_<工位IP>.bin（TFTP 备用）
  6. [SE13] SSH 写板端 DEVICE_SN + 产品字段（不写 SN0/MAC）
  7. 读板端 OEM 并校验 DEVICE_SN
  8. 异步回传设备身份（只传 device_sn）
  9. 创建并启动接口测试 → 等待结果
 10. 记录轮次；通过→等换板；失败→任务停止
```

### 5.1 工位互斥（station lease）

- 资源键：`station:<工位IP>`，类型 `interface`，TTL 120 秒；
- 与生产循环共用 `station_leases` 表：同一工位不能同时跑生产测试和接口循环；
- 启动时若已被占用：任务置 `stopped` + `current_step=station_busy`，消息写明占用方；
- 暂停保留租约，停止/结束/异常释放；每轮续租，测试轮询期间每 30 秒续租一次。

### 5.2 领 Device SN（claim）

- 接口：`idh_service.claim_next_work_order_sn(test_code, wo_no, task_id)`；
- 表：`interface_loop_sn_claims(test_code, device_sn, task_id, status, seq)`，主键 `(test_code, device_sn)`；
- 按工单原始顺序遍历，跳过已有 claim 的 SN；
- **同一任务继续**：`in_progress/failed/burned` 的 claim 会被复用（`burned` 表示 OEM 已确认写进板，恢复时必须继续测同一块板，不能换号）；
- 状态流转：`in_progress → burned → passed / failed`；`defective` 表示人工判不良；
- 没有可用 SN：任务 `paused` + `waiting_sn`（语音提示"工单没有可用 SN"），不空转。

### 5.3 生成 OEM 文件（兼容/备用）

- `write_station_oem(line, station_ip, sn0, sn1, mac0, mac1, product_fields)` 写 `data/Firmware/SE13/oem_192_168_1_9.bin`（以及 OEM_TFTP_DIR）；
- SE13：`flash_enabled=false` → **不同步任何固件包**；即使目录里有包也会 `[ALERT]`；
- SE13 接口循环**不重启板子**，所以该 bin 只是备用，板端不会拉取。

### 5.4 SE13 写 DEVICE_SN（关键步骤）

`oem_service.burn_device_sn(..., line="SE13", force=True)`：

1. SSH 登录 `192.168.1.9`（linaro/linaro，10s 超时）；
2. 上传 `burn_oem.sh` 到 `/tmp/burn_oem.sh` 并赋可执行；
3. `read_oem.sh` 读当前 `DEVICE_SN`：
   - 已是本轮号 → **跳过烧写**（换板重测不重复烧）；
4. 依次写字段（每条 `sudo ./burn_oem.sh <字段> <值>`，输出必须含 `QA_PASS_OEM`）：

| 字段 | 值 | 说明 |
|---|---|---|
| PRODUCT | `SE13` | 产品名 |
| VENDER | `SOPHGO` | 固定 |
| CHIP | `CV84X6` | 芯片 |
| HW_VERSION | `V1.0` | 硬件版本 |
| PRODUCT_TYPE | `0x01` | 来自工单 `oem_config` |
| MODULE_TYPE | `S64-A0-A3-10` | 来自工单/profile |
| DTS_TYPE | `cv84x6_se13v1_32G` | 来自工单/profile |
| SN1 | `HQDZTE0BFABBF0007` | **本轮领到的 DEVICE_SN** |
| INTERFACE_FLAG | `0x00` | **先清接口标志**，测试通过后由 `set_interface_flag` 置 0x01 |

5. 再次 `read_oem.sh` 回读，`DEVICE_SN` 必须等于本轮号，否则失败；
6. **不写 SN0/MAC0/MAC1**：SE13 的 SN/MAC 是 SM13 组装时写入的，平台只改 DEVICE_SN 与产品字段。

失败处理：写号失败 → claim 置 `failed`、任务 `stopped` + `oem_failed`，语音播报，不继续测试。

### 5.5 校验设备（OEM 检查）

`_check_device()`：

- SSH 探测（5s 超时，5s 间隔，累计 5 分钟）→ 读 `/factory/OEMconfig.ini`；
- **读取失败 ≠ 内容不符**：
  - SSH 不通/文件读不到 → 重试，5 分钟后任务 `paused`（保留 claim，上电后恢复同一 SN）；
  - 内容不符 → 立即 `oem_failed` 停止（SE13 只校验 `DEVICE_SN`；SM13 额外校验 SN0/MAC0/MAC1）；
- 校验通过 → claim 置 `burned`（表示 OEM 已确认写入设备，停止任务时不能释放该 SN）。

### 5.6 回传设备身份（异步，不阻塞测试）

`_upload_identity_async()` → `idh_service.upload_device_identity()`：

- 读取板端 `SN0/DEVICE_SN/MAC0/MAC1`，本地 `idh_device_identity` **全量留档**；
- **SE13 只向 IDH 发送 `device_sn`**（不带 sn/mac0/mac1）：
  - 原因：SE13 的 SN/MAC 借用 SM13 号，IDH 里已存在，带上会被判「SN 已存在 / MAC 已存在」整条 blocked；
- 上传成功：日志记录 SN/Device/MAC0/MAC1（本地值）；
- 平台冲突（`SN/MAC 已存在`）：标记 `blocked`，需 IDH 侧解绑后人工重试（`POST /idh/outbox/retry-identity`）；
- 网络失败：进 `idh_outbox` 后台补传；
- 失败不影响本轮测试。

---

## 6. 阶段四：测试执行（SE13 板端 12 个步骤）

### 6.1 发起测试

`_start_test(device_sn)`：

```http
POST /api/v1/tests
{
  "test_type": "se13_interface_test",
  "product_model": "SE13",
  "device_ip": "192.168.1.9",
  "params": {
    "profile": "SE13 S64-A0-A3-10",
    "oem_profile": "SE13 S64-A0-A3-10",
    "test_options": { "全部 case 先置 false，再叠加工单勾选项": true },
    "wo_no": "HQSN20261226001-ZB",
    "test_code": "AATEKHP8",
    "source": "interface_loop",
    "serial_number": "HQDZTE0BFABBF0007"
  }
}
```

随后 `POST /api/v1/tests/{test_id}/start`。

测试项展开规则（`expand_test_options`）：

1. 以 `cfg/test_case_config.ini [SE13_interface_test]` 为底；
2. profile 的 `test_options` 覆盖；
3. 工单/任务 `test_options` 最高优先级；
4. **循环任务强制关闭人工确认项**：`led_check/hdmi_check/power_key_check/reset_key_check/rtc_cell_check`；
5. 其余 case 全部显式置 `false` 再按勾选打开，避免 profile 默认值把 `4g/wifi` 等重新打开。

### 6.2 平台执行器

- SSH 连接 SE13（linaro/linaro，5s 超时）；
- **串行步骤**：`upload_test_files` → 一组自动检查 → `set_interface_flag` → `remove_test_files`；
- **自动检查步骤并发执行**：芯片/DDR/固件/eMMC/音频/USB/SD/HDMI/以太网 等（不含上传、标志位、清理）按默认 2 个并发 worker 同时跑，因此步骤编号与实际完成先后可能不完全一致；
- 任一步骤失败 → 测试最终 `failed`（`required` 步骤失败会跳过后续测试项，但清理步骤仍执行）；
- 每步结果写 `web_test_step_results`，实时步骤名/进度通过 `/tests/{id}` 暴露给循环任务（`当前步骤（n/total）`）；
- 日志写 `log/syslog_{test_id}.log` 与 `log/run_{test_id}.jsonl`。

### 6.3 实际步骤序列（现场实测 12 步）

| # | case | 中文 | 做什么 | 判定 |
|---|---|---|---|---|
| 0 | `upload_test_files` | 上传测试文件 | 本地 `data/SE13_test_files` 打包 → 传 `/tmp` → `rm -rf /data/SE13_test_files` → 解压 → MD5 校验；进度分 prepare/transfer/extract/verify/done | 目录存在、包完整 |
| 1 | `chip_type_check` | 芯片型号检查 | `devmem 0x27102090`，值必须为 0（CV84X6） | `QA_PASS_CHIP` |
| 2 | `ddr_size_check` | DDR 容量检查 | `show_ddr` / `dmesg` DRAM 总量（回退 `/proc/meminfo`），与 `DTS_TYPE` 的 `_32G` 比对（允许 -2/+1GB） | 容量匹配 |
| 3 | `firmware_version_check` | 固件版本检查 | `bm_version`，与 manifest（`data/Firmware/SE13/fw_version.json` → `cfg/SE13_cfg/fw_version.json`）比对 SDK/libsophon/U-Boot/Kernel | 字段精确匹配（U-Boot/Kernel 到 commit） |
| 4 | `emmc_check` | eMMC 检查 | `./check_emmc.sh` | `QA_PASS_EMMC` |
| 5 | `audio_check` | 音频检查 | 音频回环脚本 | `QA_PASS_*` |
| 6 | `usb_check` | USB 检查 | `./test_usb.sh` | `QA_PASS_USB` |
| 7 | `sdcard_check` | SD 卡检测 | `./test_sdcard.sh` | `QA_PASS_SDCARD` |
| 8 | `hdmi_camera_check` | HDMI 自动识别 | **接口循环直接 SKIP**（无人值守，不 ping 相机/不抓帧） | 记 `skip`，不算失败 |
| 9 | `eth_check` | 以太网检查 | `./test_network.sh` | `QA_PASS_NETWORK` |
| 10 | `set_interface_flag` | 设置接口标志 | `./set_interface_flag.sh` 写 `INTERFACE_FLAG=0x01` 并回读 | `QA_PASS_INTERFACE_FLAG` |
| 11 | `remove_test_files` | 清理测试文件 | `rm -rf /data/SE13_test_files` | 执行成功 |

被构建器跳过的项（不会出现在步骤里）：

| case | 原因 |
|---|---|
| `burn_oem` | SE13/SM13 由循环 SSH 写号，旧 OEM 流程不走 |
| `burn_sn` / `burn_mac` | SE13 由 `burn_oem.sh` 一次性写 DEVICE_SN；独立执行会因缺参数误报 `QA_FAIL_OEM` |
| 人工检查项 | 循环无人值守，强制关闭 |

> 工单里 `rs232_check/rs485_check/can_check/5g_check/bluetooth_check/...` 即使为 true，只要 `cfg/test_case_config.ini [SE13_interface_test]` 没有定义该 case，就不会生成步骤。当前 SE13 定义 = 上表 12 项（含 `burn_*` 会被跳过，故最终 12 步）。

### 6.4 脚本执行细节

- 命令：`cd /data/SE13_test_files && <exec_cmd>`（脚本配置 `cfg/SE13_cfg/script_cmd_cfg.ini`）；
- 通过/失败：解析输出里的 `pass_flag` / `fail_flag`（如 `QA_PASS_USB` / `QA_FAIL_USB`）；
- 超时：按 `case_timeout`（如 ETH 120s、USB 180s、SD 120s）；
- SKIP：脚本输出 `[SKIP]` 行会作为备注写进步骤详情（不判失败）；
- 需要 root 的脚本自行 `sudo`（密码 linaro），平台以 linaro 用户执行。

### 6.5 等待测试结果

`_wait_test()`：

- 每 2 秒 `GET /api/v1/tests/{test_id}`；
- 步骤名变化时更新任务 `current_step`（如 `USB检查（7/12）`）；
- 每 30 秒续租工位；
- 超时（默认 3600 秒）→ 调 `/tests/{id}/stop?reason=timeout`，本轮失败；
- 任务被停止 → 调 `/tests/{id}/stop?reason=aborted`。

---

## 7. 阶段五：结果、身份与日志回填 IDH

测试进入 `completed/failed/stopped` 后，`test_manager` 调度 `idh_service.auto_fill_on_complete(task)`（异步，不阻塞资源释放）：

1. **身份补传**（独立于 `auto_fill` 开关）：读设备身份，SE13 只发 `device_sn`；
2. `auto_fill=false` → 到此结束；
3. 校验 SN 属于本工单（`idh_device_identity` / claims），工程调试测试不上报；
4. **上传日志**：`POST {base_url}/public/test/{wo}/{code}/log`，multipart：
   - 文件内容：`syslog_{test_id}.log` + `run_{test_id}.jsonl`（截断 20MB）；
   - 表单：`sn`、`test_id`、`reason=completed|failed|timeout`、`test_type=interface`；
   - 失败/429 → `idh_outbox` 后台补传；
5. **回填结果**：`POST {base_url}/public/test/{wo}/{code}/sn`
   ```json
   {
     "results": [
       {"sn": "HQDZTE0BFABBF0007", "passed": true, "result": {...}}
     ],
     "test_type": "interface"
   }
   ```
   - 失败时带 `fail_items`（步骤名 + 错误信息）；
   - 人工停止且无失败步骤时补 `"测试被人工停止，未完成"`；
6. 写 `idh_fill_history`（本地回填历史），失败进 outbox 按退避重试。

> SE13 的 `sn` 回填值 = 本轮 `device_sn`（测试任务 `serial_number`），与工单行 `device_sn` 一致。

---

## 8. 阶段六：换板、继续与停止

### 8.1 通过后

1. claim → `passed`，任务 `total_pass+1`、`last_passed_sn=本轮号`；
2. 语音播报 PASS；
3. 若达到 `max_cycles` → 任务 `stopped + done`（"达到计划轮次"）；
4. 否则等待换板：
   - 先等 SSH **断开**（断电，最多若干秒）→ `waiting_unplug`；
   - 再等 SSH **恢复**（新板/重新上电）→ `waiting_plug`；
   - 同一块板不断电 → 不会自动开下一轮（避免同一 SN 重复测）。

### 8.2 失败后

- claim → `failed`，任务立即 `stopped + failed`，语音播报失败原因；
- **接口循环只跑一轮失败即停**，不自动重试；
- 人工处置：
  - `POST /tasks/{id}/failure-action {action:"retry"}`：恢复测试（同一 SN，可带 `max_cycles`）；
  - `POST /tasks/{id}/failure-action {action:"defective"}`：标记不良，建新任务；
  - `POST /tasks/{id}/release-claim`：任务已停止/暂停时，确认后强制释放 claim（设备损坏/空白板等无法证明未烧录的场景），写 `log/manual_release.log` 审计。

### 8.3 暂停/恢复/停止

| 操作 | 行为 |
|---|---|
| pause | worker 在安全点停住，保留工位租约与 claim；页面显示 `paused` |
| resume | 继续；若已完成计划轮次 → **409**（需显式提高 `max_cycles`，且必须 > 当前轮次） |
| stop | 停线程、释放工位租约、必要时关 TFTP；`passed/burned` 的 claim 保留，未完成的 claim 释放 |

> 预算守卫在领号之前：完成计划轮次后 resume 不会"多跑一轮"，也不会出现"领了号、烧了板、却没测"。

---

## 9. 状态字典（任务 `current_step`）

| 值 | 含义 | 后续 |
|---|---|---|
| `starting` | 任务刚创建 | 自动进入 claiming_sn |
| `claiming_sn` | 从工单领 Device SN | 有号→writing_oem；无号→waiting_sn(paused) |
| `writing_oem` | 生成 oem_<IP>.bin | burning_device_sn |
| `burning_device_sn` | SSH 写 DEVICE_SN+产品字段（仅 SE13） | checking_device |
| `checking_device` | 读 OEM 校验 | 通过→device_ready；SSH 不通→paused |
| `waiting_ssh` | OEM 读取失败重试中 | 5 分钟超时→paused |
| `device_ready` | 身份已回传，准备测试 | 进入步骤名 |
| `<中文步骤>（n/12）` | 测试进行中 | 直到 completed/failed |
| `waiting_next` | 本轮通过，等待换板 | 新板→claiming_sn |
| `waiting_unplug` / `waiting_plug` | 等断电 / 等上电 | 超时→暂停 |
| `waiting_sn` | 工单无可用 SN | paused |
| `paused` | 设备不可用等 | resume 继续 |
| `oem_failed` | 写号/校验失败 | stopped，需人工 |
| `failed` | 测试失败 | stopped，可 retry/defective |
| `done` | 达到计划轮次 | stopped |
| `station_busy` | 工位被其它任务占用 | stopped |

claim 状态：`in_progress` → `burned`（OEM 已确认写入）→ `passed` / `failed`；人工不良 `defective`。

---

## 10. 现场 SOP

### 10.1 开线前

1. 确认 SE13 板已插 SD 卡（`config.txt` 固定 `192.168.1.9`）、网线接测试网段、上电；
2. 平台「配置管理 → 工位 IP」确认工位 1 = `192.168.1.9`、启用；
3. 「配置管理 → IDH 工单」确认对接启用、`base_url` 正确；
4. 「配置管理 → 固件版本管理」确认 SE13 **未开启烧录**（接口测试不需要固件包）；
5. 板端 SSH 自检：`ssh linaro@192.168.1.9`（密码 linaro）可登录。

### 10.2 开始测试

1. 工单任务 → 输入 `AATEKHP8` → 获取工单（100 行、35 项）；
2. 选择 **接口测试** → 勾选 **循环任务（按工位）** → 选工位 1 → 创建；
3. 到 **接口测试** 页观察任务：`领号 → 写 DEVICE_SN → 校验 → 上传测试文件 → 各 case（n/12）→ 通过/失败`。

### 10.3 每块板

1. 放上待测板 → 上电；
2. 任务自动领下一个 Device SN 并写入板端（板上旧号会被覆盖，属正常）；
3. 测完：
   - PASS：语音提示，**断电**换下一块（不断电不会开下一轮）；
   - FAIL：语音提示，任务停止，按 8.2 处置。

### 10.4 收线

1. 点「停止」结束循环任务（释放工位租约）；
2. 需要时删除任务记录（历史轮次仍保留）；
3. 检查 IDH 回填：工单详情里对应 Device SN 的接口测试结果为 PASS/FAIL，日志 URL 可打开。

### 10.5 异常速查

| 现象 | 原因 | 处理 |
|---|---|---|
| `OEM 检查失败：DEVICE_SN 不一致` | 板端旧号未被覆盖/写号失败 | 看任务日志 `burning_device_sn`；确认 SSH/`burn_oem.sh`；必要时人工重跑 |
| `设备不可用` / `waiting_ssh` 5 分钟 | 板未上电/网线/SD 固定 IP 未生效 | 检查上电与网络；任务 `paused`，恢复后同一 SN 继续 |
| `工单没有可用 Device SN` | 100 行已全部 claim/passed/failed | 换产测码/工单，或人工释放 claim |
| 身份回传 `blocked`（SN/MAC 已存在） | SE13 板端 SN/MAC 借用了 SM13 号 | 等 IDH 解绑后 `POST /idh/outbox/retry-identity`；平台不再带 sn/mac 上传 |
| 测试失败 `QA_FAIL_*` | 对应外设/夹具/脚本失败 | 看步骤详情与 `syslog_{test_id}.log`；修夹具后 `failure-action=retry` |
| 同工位创建 409 | 已有 running/paused 任务 | 先停止旧任务或等待 |
| TFTP 绑定 69 失败 | 端口被占用 | 查 `pgrep -af tftp`/服务，释放后重启任务（SE13 本身不依赖刷机） |
| HDMI 自动识别 `skip` | 接口循环无人值守 | 正常；需要判屏时用单次测试/人工确认 |

---

## 11. 实测证据（2026-12-26 现场）

**任务** `03e1ef0f2239`（工位 1 / 192.168.1.9 / AATEKHP8 / profile SE13 S64-A0-A3-10）

| 项 | 值 |
|---|---|
| 轮次 | 1 / 1（max_cycles=1） |
| Device SN | `HQDZTE0BFABBF0007` |
| 测试 ID | `3102b555-a79` |
| 开始/结束 | 21:00:58 / 21:01:36（约 37 秒） |
| 步骤 | 12：11 passed / 0 failed / 1 skipped（hdmi_camera_check） |
| 结果 | `completed`，claim=`passed`，`last_result=pass` |
| 板端 | DEVICE_SN 写入并回读一致；`INTERFACE_FLAG=0x01`；`/data/SE13_test_files` 已清理 |

同批次其他轮次：

| 任务 | Device SN | 测试 ID | 结果 |
|---|---|---|---|
| `fb7d256e875a` | HQDZTE0BFABBF0005 | `6c1283ab-10f` | completed（11 过 1 跳过） |
| `fddf254d5dca` | HQDZTE0BFABBF0004 | `98f18bdf-7b2` | completed |

工单 claim 统计（AATEKHP8）：`passed=4`、`failed=3`、`burned=1`。

---

## 12. API 一览

### 12.1 产测平台（SE9）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/idh/work-order` | 按产测码拉工单（`{test_code}`） |
| POST | `/api/v1/idh/task` | IDH 3.0.1 创建/复用测试任务，取快照 |
| GET | `/api/v1/idh/work-orders/{code}` | 工单快照 + 每个 Device SN 最近结果 |
| POST | `/api/v1/idh/import` | 工单 SN/MAC 导入本地号池 |
| POST | `/api/v1/interface/loop/tasks/batch` | 按工位建接口循环任务 |
| GET | `/api/v1/interface/loop/tasks` | 任务列表 |
| GET | `/api/v1/interface/loop/tasks/{id}` | 任务详情（含 runs） |
| POST | `/api/v1/interface/loop/tasks/{id}/start` | 启动（预算已满→409） |
| POST | `/api/v1/interface/loop/tasks/{id}/pause` | 暂停 |
| POST | `/api/v1/interface/loop/tasks/{id}/resume` | 恢复（可提高 max_cycles） |
| POST | `/api/v1/interface/loop/tasks/{id}/stop` | 停止 |
| POST | `/api/v1/interface/loop/tasks/{id}/failure-action` | retry / defective |
| POST | `/api/v1/interface/loop/tasks/{id}/release-claim` | 人工释放 claim（需 confirm+reason） |
| DELETE | `/api/v1/interface/loop/tasks/{id}` | 删除任务记录 |
| POST | `/api/v1/tests` + `/tests/{id}/start` | 创建/启动单次接口测试 |
| GET | `/api/v1/tests/{id}` | 步骤/状态/进度 |

### 12.2 IDH 公有接口（`{base_url}=http://192.168.1.5:8081/api`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/public/test/{test_code}` | 拉工单（3.0） |
| GET | `/public/test/{wo_no}/{test_code}` | 拉工单（旧接口兼容） |
| POST | `/public/test/{test_code}/task` | 创建/复用测试任务（3.0.1） |
| POST | `/public/test/{test_code}/identity` | 回传设备身份（SE13 只传 `device_sn`） |
| POST | `/public/test/{test_code}/sn` | 回填测试结果 |
| POST | `/public/test/{test_code}/log` | 上传测试日志（multipart） |

---

## 13. 代码与配置索引

| 功能 | 文件 |
|---|---|
| 接口循环任务/worker | `backend/services/interface_loop.py`（`_run` 1584、`_burn_device_sn_on_board` 1330、`_check_device` 1187、`_start_test` 1441、`_wait_test` 1488） |
| 循环任务 API | `backend/api/interface_loop_api.py` |
| 工单拉取/规范化 | `backend/services/idh_service.py`（`fetch_work_order` 1268、`claim_next_work_order_sn` 970、`upload_identity` 1419、`auto_fill_on_complete` 2296） |
| SE13 写号/读 OEM | `backend/services/oem_service.py`（`burn_device_sn` 1001、`read_device_oem` 1099） |
| 测试步骤构建 | `backend/services/config_service.py`（`build_test_steps` 550） |
| 脚本执行/判定 | `backend/engine/script_runner.py` |
| 固件版本比对 | `backend/services/firmware_version.py` |
| 测试执行/回填触发 | `backend/services/test_manager.py`、`backend/services/test_executor.py` |
| 工位租约 | `backend/services/station_lease.py` |
| 工位配置 | `cfg/station_config.json`（运行时） |
| SE13 测试项定义 | `cfg/test_case_config.ini [SE13_interface_test]` |
| SE13 脚本命令 | `cfg/SE13_cfg/script_cmd_cfg.ini` |
| SE13 固件 manifest | `data/Firmware/SE13/fw_version.json`（优先）→ `cfg/SE13_cfg/fw_version.json` |
| SE13 测试脚本 | `data/SE13_test_files/`（含 `burn_oem.sh`、`set_interface_flag.sh`、`read_oem.sh` 由板端提供） |
| 任务表 | `results.db`：`interface_loop_tasks` / `interface_loop_runs` / `interface_loop_sn_claims` |
| IDH 表 | `idh_work_orders` / `idh_batches` / `idh_device_identity` / `idh_fill_history` / `idh_outbox` |

---

## 附录 A：关键口径

1. **SE13 不刷固件**：接口循环只写 DEVICE_SN + 产品字段；`flash_enabled=false` 时不向 TFTP 目录同步任何固件包。
2. **不动板端 SN0/MAC**：SE13 的 SN/MAC 由 SM13 组装时写入，接口测试只改 DEVICE_SN；身份回传 IDH 只传 `device_sn`，本地全量留档。
3. **SD `config.txt` 必须保留**：SE13 上电固定 IP 依赖它；U-Boot 卡住与它无关。
4. **产测码**：SE13 用 `AATEKHP8`；正式工单码（`9JP3UBCN` 等）禁止用于测试。
5. **换板靠断电**：同一块板 SSH 不断开时不会自动开下一轮；循环通过"SSH 断开→恢复"识别换板。
6. **失败即停**：接口循环一轮失败立即停止，需人工 retry/判不良，不自动重试。
7. **无人值守**：人工确认项与 HDMI 相机检查在循环里跳过（记 skip），不阻塞整轮。
