# SE13 接口测试全流程（从拉产测码到 IDH 回填）

- 版本：**v1.0**
- 日期：2026-12-26
- 作者：VO_product2（PM）
- 适用：产测平台 **2.2.27**、SE13（CV84X6）接口循环测试
- 实机基线：`AATEKHP8` / `HQSN20261226001-ZB`，工位 `192.168.1.9`，一轮 12 步、11 通过 1 跳过、约 37 秒

---

## 0. 一句话概括

> **工单任务页输入产测码 → 平台从 IDH 拉工单和测试项 → 勾"循环任务"选工位 → 每轮自动领 Device SN、SSH 写进板端 OEM（只写 DEVICE_SN+产品字段，不刷机）→ 跑 12 项接口用例 → 回填 IDH（身份 + 日志 + 结果）→ 等换板，继续下一轮。**

SE13 **不刷固件、不烧 SN0/MAC、不重启**；SN0/MAC 是设备出厂/组装时自带，平台只写 `DEVICE_SN`。这与 SM13「每轮自动 TFTP 刷机 + 烧 SN/MAC」是两条不同的路径。

---

## 1. 角色与数据流

```text
┌──────────┐   产测码 AATEKHP8      ┌──────────────────┐
│  IDH 平台 │ ◀──────────────────── │  产测平台 SE9     │
│ 192.168.1.5│  GET /public/test/... │  (FastAPI :8099)  │
│  :8081/api│  POST .../identity    │                   │
└──────────┘  POST .../log         └───────┬──────────┘
              POST .../sn                   │ SSH linaro/linaro
                                            ▼
                                   ┌──────────────────┐
                                   │  SE13 DUT         │
                                   │  192.168.1.9      │
                                   │  /data/SE13_test_files
                                   │  /factory/OEMconfig.ini
                                   └──────────────────┘
```

| 角色 | 位置 | 说明 |
|---|---|---|
| 产测平台 | SE9 `192.168.1.4`，服务 `product-test`（uvicorn :8099） | 工单、循环任务、测试执行、回填 |
| IDH 协同平台 | `http://192.168.1.5:8081/api` | 工单/测试项来源，身份/日志/结果接收方 |
| SE13 被测板 | 工位1 `192.168.1.9` | SSH `linaro/linaro`；上电固定 IP 来自 SD 卡 `config.txt`（**不要删/改**） |
| 工位2 SM13 | `192.168.1.10` | 另一产品线，与 SE13 并行互不干扰（工位租约互斥） |

---

## 2. 前置条件（缺一不可）

### 2.1 IDH 对接

- 「配置管理 → IDH 工单」打开**启用对接**，`base_url = http://192.168.1.5:8081/api`。
- 限流：本地默认 25 次/60s（平台上限 30），429 时按 `Retry-After` 冷却并经 outbox 重试。
- 工单要求 `sn_required=false` / `mac_required=false`（SE13 只下发 Device SN）。
- 测试用产测码：**SE13 = `AATEKHP8`**（`HQSN20261226001-ZB`）。
- 正式工单产测码黑名单在 `production_config.forbidden_test_codes`（当前 `9JP3UBCN`），**任何测试都不允许使用正式工单**。

### 2.2 工位配置

「配置管理 → 工位 IP 配置」：

| 工位 | 名称 | IP |
|---|---|---|
| 1 | 工位1-SE13 | 192.168.1.9 |
| 2 | 工位2-SM13 | 192.168.1.10 |

同一个工位同一时间只允许一个循环任务（`interface_loop_tasks` 唯一约束 + 409 保护）。

### 2.3 平台侧资产

| 资产 | 路径（SE9 `/data/product_test` 下） | 作用 |
|---|---|---|
| SE13 测试脚本 | `data/SE13_test_files/` | 上传到板端 `/data/SE13_test_files` 执行 |
| 脚本命令配置 | `cfg/SE13_cfg/script_cmd_cfg.ini` | 每个用例的 `exec_cmd` / `pass_flag` / `fail_flag` / `case_timeout` |
| 测试项开关 | `cfg/test_case_config.ini` 的 `[SE13_interface_test]` | profile 与任务 `test_options` 在此之上覆盖 |
| 产品模板 | `cfg/profiles/SE13 S64-A0-A3-10/` | `test_options`、`OEMconfig.ini`、`test_type=se13_interface_test` |
| 固件版本 manifest | `data/Firmware/SE13/fw_version.json` → 回退 `cfg/SE13_cfg/fw_version.json` | `firmware_version_check` 比对基准 |
| 固件 TFTP 根 | `data/Firmware/SE13/` | SE13 默认 `flash_enabled=false`，**不同步刷机包** |

### 2.4 板端条件

- 已上电、SSH 可达（`linaro/linaro`，端口 22）。
- SD 卡 `config.txt` 配好固定 IP（192.168.1.9），**平台不改、不删**。
- `/factory/OEMconfig.ini` 可读（通过 `read_oem.sh`）。
- 夹具/线缆：USB、网口、SD 卡、HDMI、音频等按用例需要接好；未接的用例应在工单侧关闭，否则会判失败。

---

## 3. 阶段一：拉产测码（工单）

### 3.1 操作路径

**Web**：左侧「工单任务」→ 输入产测码 `AATEKHP8` → 点「获取工单」。
**Qt 控制台**：左侧「工单任务」→ 同样输入产测码获取。

### 3.2 平台内部调用链

```text
POST /api/v1/idh/work-order  {test_code:"AATEKHP8"}
  └─ idh_service.fetch_work_order(wo_no="", test_code="AATEKHP8")
       ├─ 读 cfg/idh_config.json（enabled/base_url/...）
       ├─ 若页面填了工单号：GET {base_url}/public/test/{wo_no}/{code}
       │  否则：          GET {base_url}/public/test/{code}
       ├─ 校验 code==0，异常→502/400 给前端
       └─ _normalize_order_data()
            ├─ _canonical_items()          统一 devices/items/sn_list
            ├─ _canonical_test_options()   test_items → {case: bool}
            ├─ save_batch_options()        idh_batches
            └─ save_work_order()           idh_work_orders（payload_json 快照）
```

### 3.3 数据规范化规则（SE13 重点）

- `sn_required=false` / `mac_required=false` / 产品线含 SE13 → **Device-SN-only 工单**：
  - `device_sn` 必填，是工单行的主键（`test_key`）；
  - `sn` 只有设备回读后才有值（`sn_from_device=true`），不会用 Device SN 顶替；
  - MAC 可能是 SM13 组装时继承的，**IDH 全局唯一会冲突**，因此 SE13 身份回传只带 `device_sn`（板端 SN/MAC 只在平台本地留档）。
- 测试项：`test_items`（35 项）→ `test_options` 字典；工单里为 true 的项才启用。
- 工单快照会落库，后续领号、界面展示、回填都以快照为准；**创建循环任务时会再拉一次工单**，避免用旧缓存把已关闭的用例带进来。

### 3.4 实测工单（AATEKHP8）

| 字段 | 值 |
|---|---|
| `test_code` | AATEKHP8 |
| `wo_no` | HQSN20261226001-ZB |
| `wo_id` | fcf41478-1c5c-421d-ae5e-3014f2187930 |
| `product_model` | SE13(S64-A0-A3-10) |
| `sn_count` | 100 |
| `sn_required` / `mac_required` | false / false |
| `test_items` | 35 |
| `oem_config` | `product_type=0x01, module_type=S64-A0-A3-10, dts_type=cv84x6_se13v1_32G, product=SE13, chip=CV84X6, hw_version=V1.0, vender=SOPHGO` |

> 拉完成工单后，Web 还会自动 `POST /api/v1/idh/import` 把工单 SN 导入本机号池（供**生产测试**用）。接口循环**不用号池**，而是按工单顺序原子领取 Device SN（见 §5.2）。

---

## 4. 阶段二：创建接口循环任务

### 4.1 操作路径

工单拉取成功后，弹窗选择「**接口测试**」→ 勾选「**循环任务（按工位）**」→ 选择工位 → 创建。

- Web：`IdhWorkOrderView.vue` → `POST /api/v1/interface/loop/tasks/batch`
- Qt：`idh_page.cpp` → 同一个接口

### 4.2 请求体

```json
{
  "station_nos": [1],
  "test_code": "AATEKHP8",
  "wo_no": "HQSN20261226001-ZB",
  "test_type": "se13_interface_test",
  "product_model": "SE13",
  "profile": "SE13 S64-A0-A3-10",
  "test_options": {"chip_type_check": true, "...": true},
  "max_cycles": 0,
  "max_consecutive_failures": 3,
  "sn_same_wait_seconds": 30,
  "sn_same_retries": 3,
  "test_timeout": 3600
}
```

> `max_cycles=0` 表示不限制轮次，直到手动停止/号用完；做单轮验收时填 1。

### 4.3 后端处理（`interface_loop_api.create_batch`）

1. 校验工位号 1–10、工位已配置且 enabled；
2. 校验产测码 **不在黑名单**（`9JP3UBCN` 等正式工单直接 400）；
3. **重新拉一次工单**刷新 `test_options` / `oem_config`（工单平台是测试项唯一来源）；
4. `_profile_for_product()` 校正 profile（避免 SE13 工单沿用 SM13 模板）；
5. 同工位已有 `running/pausing/paused` 任务 → **409**（不允许静默替换正在跑的测试）；
6. 逐工位 `manager.create()`：
   - 写 `interface_loop_tasks`（12 位十六进制任务 id，status=running）；
   - `pregenerate_oem()`：先领一个 Device SN、生成 `oem_<工位IP>.bin`、打开 TFTP 端口；
   - 启动 worker 线程。

### 4.4 创建后界面

- Web/Qt「接口测试」页顶部出现「接口循环任务（按工位）」表；
- 显示：工位、产测码、当前轮次、当前 Device SN、当前步骤（如「USB检查（7/12）」）、通过/失败累计；
- 每 3 秒刷新；点「详情」看 case 列表和历史轮次。

---

## 5. 阶段三：每轮循环（worker 详细步骤）

源码：`backend/services/interface_loop.py::_run()`。每轮顺序如下：

### 5.1 工位租约与预算

1. 刷新工位 IP（配置管理改过地址，下一轮即生效）；
2. 续租 `station:<ip>`（TTL 120s，kind=interface）；冲突则任务停止并显示 `station_busy`；
3. **预算守卫**：先判断 `current_cycle >= max_cycles` 再领号，任何状态错乱都不允许"领了号、烧了板却没跑测试"；`resume` 达到预算时 API 直接 409。

### 5.2 领 Device SN（按工单顺序）

`idh_service.claim_next_work_order_sn(test_code, wo_no, task_id)`：

- 按工单快照的原始顺序找第一个可领行；
- 表 `interface_loop_sn_claims`，主键 `(test_code, device_sn)`，状态流转：

| 状态 | 含义 | 可否再领 |
|---|---|---|
| `in_progress` | 本轮正在处理 | 同任务可复用；其他任务不行 |
| `burned` | OEM 已确认写入板端 | 同任务可复用（继续测同一块板），**不换下一个 SN** |
| `passed` | 已通过 | 不再领 |
| `failed` | 失败 | 可复测（旧任务不在跑时） |
| `defective` | 判不良 | 不再领 |

- 没有可用号 → 任务 **暂停**（`waiting_sn`），语音提示"工单没有可用 SN"。

### 5.3 生成 OEM 文件（备用）

`_write_oem_item()` → `write_station_oem()`：

- 生成本工位 `oem_<IP>.bin`（如 `oem_192_168_1_9.bin`），字段取工单 `oem_config` + profile + 型号默认值；
- 同步到 `data/Firmware/SE13/` 等 TFTP 目录；
- 打开 TFTP 服务（root=本产品线目录）；**SE13 默认 `flash_enabled=false`，不会把刷机包同步进来**；
- 该 OEM 文件主要是给 SM13/U-Boot 自动拉取的路径用；**SE13 接口循环不重启、不触发 TFTP 拉取**。

### 5.4 写板端 DEVICE_SN（SE13 核心步骤）

`_burn_device_sn_on_board()` → `oem_service.burn_device_sn()`：

1. SSH 连接工位 IP（`linaro/linaro`，5s 超时）；
2. 上传 `burn_oem.sh` 到 `/tmp`，读取板端当前 `DEVICE_SN`；
3. 已一致 → **跳过烧写**（`skipped=true`），不重复写；
4. 不一致 → 依次执行：

   ```text
   ./burn_oem.sh PRODUCT      SE13
   ./burn_oem.sh VENDER       SOPHGO
   ./burn_oem.sh CHIP         CV84X6
   ./burn_oem.sh HW_VERSION   V1.0
   ./burn_oem.sh PRODUCT_TYPE 0x01
   ./burn_oem.sh MODULE_TYPE  S64-A0-A3-10
   ./burn_oem.sh DTS_TYPE     cv84x6_se13v1_32G
   ./burn_oem.sh SN1          <本轮 Device SN>
   ./burn_oem.sh INTERFACE_FLAG 0x00   ← 测试前先清旧标志
   ```

   每个字段要求输出 `QA_PASS_OEM`，否则本轮失败；
5. **回读校验**：再次读 `DEVICE_SN`，必须等于本轮领到的号；
6. 失败 → claim 置 `failed`，任务停止 `oem_failed`，语音报错，不进入测试。

> 只写 `DEVICE_SN` + 产品字段，**不动 SN0/MAC0/MAC1**，不刷机、不重启。这是 SE13 与 SM13 最大的区别。

### 5.5 检查设备 OEM

`_check_device()`：

1. SSH 读取 `/factory/OEMconfig.ini`（`read_oem.sh`）；
2. **SE13 只校验 DEVICE_SN**（SM13 才校验 SN/MAC）；
3. 读取失败（SSH 不通/文件空）→ 每 5s 重试，累计 **300s** 后任务暂停（保留 claim，等设备恢复）；
4. **内容不一致 → 立即 `OemCheckError`**，任务停止 `oem_failed`（不把"号写错"当网络问题重试）；
5. 校验通过 → claim 置 `burned`（已确认烧入，停止/换任务也不能释放这个号）。

### 5.6 回传设备身份（异步，不等测试）

`_upload_identity_async()` → `idh_service.upload_device_identity()`：

- 读取板端 SN0/DEVICE_SN/MAC0/MAC1；
- **SE13/Device-SN-only 工单只向 IDH 发 `device_sn`**（带 SN/MAC 会被判"SN 已存在/MAC 已存在"而 blocked）；
- 板端实际 SN/MAC **本地留档**到 `idh_device_identity`，工单详情可显示；
- 失败：普通错误进 outbox 待补传；"SN 已存在/MAC 地址已存在"类冲突标记 `blocked`，需人工解绑后 `POST /idh/outbox/retry-identity`。

### 5.7 创建并启动接口测试

`_start_test()`：

```http
POST http://127.0.0.1:8099/api/v1/tests
{
  "test_type": "se13_interface_test",
  "product_model": "SE13",
  "device_ip": "192.168.1.9",
  "params": {
    "profile": "SE13 S64-A0-A3-10",
    "oem_profile": "SE13 S64-A0-A3-10",
    "test_options": {...},            // 全部用例先置 false，再叠加任务勾选
    "wo_no": "HQSN20261226001-ZB",
    "test_code": "AATEKHP8",
    "source": "interface_loop",
    "serial_number": "<Device SN>"
  }
}
→ POST /api/v1/tests/{test_id}/start
```

测试项合并优先级：**ini 默认 → profile → 任务 `test_options`（最高）**。
循环任务额外强制：

- 人工确认项 `led_check/hdmi_check/power_key_check/reset_key_check/rtc_cell_check` 一律关闭（否则会卡 interaction 900s）；
- `source=interface_loop` 时 `hdmi_camera_check` 直接记 **SKIP**（无人值守，不 ping 相机、不弹人工确认）；
- SE13 的 `burn_oem` / `burn_sn` / `burn_mac` 由循环的 SSH 烧号承担，**测试步骤里跳过**。

---

## 6. 阶段四：测试在 SE13 上实际执行（12 步）

测试执行器通过 SSH（`linaro/linaro`）连 192.168.1.9，按步骤执行。2026-12-26 实测一轮（test `3102b555-a79`）：

| # | 步骤名 | 中文 | 结果 | 说明 |
|---|---|---|---|---|
| 0 | upload_test_files | 上传测试文件 | PASS | 打包 `data/SE13_test_files` → `/tmp/*.tar.gz` → 解压到 `/data/SE13_test_files`，校验 MD5 |
| 1 | chip_type_check | 芯片型号检查 | PASS | `devmem 0x27102090` == 0 → CV84X6 |
| 2 | ddr_size_check | DDR 容量检查 | PASS | `show_ddr`/`dmesg` 总量 vs `DTS_TYPE` 的 `_32G`，允许 -2/+1GB |
| 3 | firmware_version_check | 固件版本检查 | PASS | `bm_version` 与 manifest（sdk/libsophon/uboot/kernel）精确比对 |
| 4 | emmc_check | eMMC 检查 | PASS | `./check_emmc.sh`（`QA_PASS_EMMC`） |
| 5 | audio_check | 音频检查 | PASS | 音频回环脚本 |
| 6 | usb_check | USB 检查 | PASS | `./test_usb.sh`（`QA_PASS_USB`） |
| 7 | sdcard_check | SD 卡检测 | PASS | `./test_sdcard.sh`（`QA_PASS_SDCARD`） |
| 8 | hdmi_camera_check | HDMI 自动识别 | **SKIP** | 接口循环无人值守，跳过（不判失败） |
| 9 | eth_check | 以太网检查 | PASS | `./test_network.sh`（`QA_PASS_NETWORK`） |
| 10 | set_interface_flag | 设置接口标志 | PASS | `./set_interface_flag.sh` 写 `INTERFACE_FLAG=0x01` 并回读 |
| 11 | remove_test_files | 清理测试文件 | PASS | `rm -rf /data/SE13_test_files` |

结果：`total_steps=12, passed=11, failed=0, skipped=1`，耗时约 **37 秒**（21:00:58 → 21:01:36）。

### 6.1 上传测试文件细节

- 本地目录：`data/SE13_test_files/`；
- 先 `rm -rf /data/SE13_test_files && mkdir -p && chown linaro:linaro`；
- 打成 `tar.gz` 传到 `/tmp/pt_test_files_<test_id>.tar.gz`，设备端解压；
- 传完做 MD5 校验；失败重试整包；
- 进度阶段：prepare → pack → transfer → extract → verify → done（Web/Qt 显示进度）。

### 6.2 用例脚本执行细节

每个用例在 `cfg/SE13_cfg/script_cmd_cfg.ini` 有独立配置，例如：

```ini
[USB]
exec_cmd = "./test_usb.sh"
pass_flag = QA_PASS_USB
fail_flag = QA_FAIL_USB
case_timeout = 180
```

执行方式：

```bash
cd /data/SE13_test_files && ./test_usb.sh
```

- 输出含 `pass_flag` → PASS；含 `fail_flag` → FAIL；
- 输出里的 `[SKIP]` 行会作为备注写进步骤详情（不判失败，但可见）；
- 超时按 `case_timeout`（SD 120s、USB 180s 等），不统一写死 30s；
- 任一步骤失败 → 该测试最终状态 `failed`；非 required 步骤失败会继续跑后续，但整轮记失败。

### 6.3 固件版本检查

- `bm_version` 输出解析 `sdk/libsophon/uboot/kernel`；
- manifest 查找顺序：任务参数 → `data/Firmware/SE13/fw_version.json`（已 apply 固件包）→ `cfg/SE13_cfg/fw_version.json`；
- U-Boot/Kernel 精确到 commit；BL2/BL31 不判断。

### 6.4 接口标志

- 循环烧 DEVICE_SN 时先把 `INTERFACE_FLAG` 清 `0x00`；
- 测试最后一步 `set_interface_flag.sh` 写 `0x01` 并回读验证，表示"本板已过接口测试"。

---

## 7. 阶段五：结果与身份回填 IDH

测试到达终态（completed/failed/stopped）后，`test_manager` 后台调度 `idh_service.auto_fill_on_complete(task)`：

1. **身份回传**（独立于自动回填开关）：SE13 只发 `device_sn`；
2. **日志上传**：`syslog_<test_id>.log` + `run_<test_id>.jsonl` 打包，`POST /public/test/{...}/log`（multipart，≤20MB，超限截断）；
3. **结果回填**：`POST /public/test/{...}/sn`

   ```json
   {"test_type":"interface","results":[{"sn":"<Device SN>","passed":true,"result":{...}}]}
   ```

   失败时附 `fail_items`（如 `"USB检查: QA_FAIL_USB"`）；人工停止且无失败步骤时写 `"测试被人工停止，未完成"`；
4. **outbox**：429/断网/超时 → 写 `idh_outbox`，后台按退避重试；冲突类错误标记 `blocked` 等人工处理；
5. 平台本地历史：`idh_fill_history`、`web_test_records`、`web_test_step_results`。

> 回填只对"本工单批次/本任务 claim 过的 SN"生效，工程调试的测试不会被当作正式结果上报。

---

## 8. 阶段六：换板与继续

### 8.1 通过后

1. claim → `passed`，`total_pass+1`，语音播报 PASS；
2. 达到 `max_cycles` → 任务停止 `done`，释放工位租约/TFTP；
3. 否则**等待换板**：
   - 先等 SSH **断开**（旧板断电）——`waiting_unplug`；
   - 再等 SSH **上线**（新板上电）——`waiting_plug`；
   - 同一块板不断开时**绝不自动开下一轮**，避免重复测同一台；
4. 新板上线 → 下一轮从 §5.2 领下一个 Device SN。

### 8.2 失败后

- claim → `failed`，任务**立即停止**（接口循环不自动重试同一 SN）；
- 语音播报失败项；
- 人工处置：
  - `POST /tasks/{id}/failure-action {action:"retry"}` → 恢复测试（同一 SN，可提高 `max_cycles`）；
  - `{action:"defective"}` → 判不良，新建任务继续下一块板（旧任务标记 defective）。

### 8.3 暂停/恢复/停止

| 操作 | 行为 |
|---|---|
| pause | 当前轮跑完后暂停，保留 claim 与工位租约 |
| resume | 继续；达到计划轮次时 409；可显式提高 `max_cycles` |
| stop | 立即中断 SSH/测试；未通过且未烧入的 claim 释放，`passed/burned` 保留；释放工位与 TFTP |
| delete | 删除任务记录（运行中先 stop） |
| release-claim | 设备损坏/确认空板等无法证明未烧录时，人工 `confirm=true` + 原因强制释放，写审计日志 |

### 8.4 语音提示

所有异常退出（无 SN、OEM 失败、设备不可用、换板超时、测试失败）都会调用 `audio_prompt.play_result()` 播报，USB 声卡自动识别。

---

## 9. 状态字典（`current_step`）

| 值 | 含义 |
|---|---|
| `starting` | 任务刚创建 |
| `claiming_sn` | 正在领 Device SN |
| `waiting_sn` | 工单没有可用 SN，任务暂停 |
| `writing_oem` | 生成/写入 OEM 文件 |
| `burning_device_sn` | SSH 写板端 DEVICE_SN |
| `checking_device` / `waiting_ssh` | 读取 OEM、等待 SSH |
| `device_ready` | OEM 校验通过，准备测试 |
| `<用例名>（n/12）` | 测试执行到第 n 步 |
| `waiting_next` | 等下一块板 |
| `waiting_unplug` / `waiting_plug` | 等断电 / 等上电 |
| `paused` / `paused(error)` | 暂停 |
| `oem_failed` | OEM 写入/校验失败，任务停止 |
| `failed` | 测试失败，任务停止 |
| `done` | 达到计划轮次，正常结束 |
| `station_busy` | 工位被其他任务占用 |

---

## 10. 现场 SOP（操作员视角）

### 10.1 开线准备

1. 确认 SE13 已上电、网线接好、SD 卡插好（`config.txt` 固定 IP）；
2. 平台确认 IDH 对接正常（工单任务页能拉出 AATEKHP8）；
3. 夹具按工单测试项接好：USB、网口、SD、HDMI、音频、凤凰端子等；
4. 清理工位上的旧板，避免上一块板还占着 SSH/租约。

### 10.2 创建任务

1. 工单任务 → 输入 `AATEKHP8` → 获取工单；
2. 选择「接口测试」→ 勾选「循环任务（按工位）」；
3. 选择工位 1（192.168.1.9）→ 创建；
4. 打开「接口测试」页确认任务状态为 running。

### 10.3 量产循环

1. 放板 → 板上电；
2. 观察当前步骤（领号 → 写 DEVICE_SN → 检查 → 上传 → 各用例 → 设置标志 → 清理）；
3. 听到 PASS 播报后**断电换板**；听到 FAIL 播报按 §8.2 处置：
   - 先看「详情」里的失败项与日志；
   - 能复测 → retry；确认不良 → defective；
4. 任务表里核对 `current_device_sn` 与板上实际 `DEVICE_SN` 一致。

### 10.4 收线

1. 停止任务（stop），确认工位租约释放；
2. 导出/查看结果（测试结果页、工单详情）；
3. 确认 IDH 回填成功（工单详情 `interface` 为 PASS；outbox 无 blocked）。

---

## 11. 实测证据（2026-12-26）

| 项目 | 值 |
|---|---|
| 平台版本 | 2.2.27 |
| 任务 | `03e1ef0f2239`（工位1-SE13） |
| 产测码 / 工单 | AATEKHP8 / HQSN20261226001-ZB |
| 轮次 / 结果 | 1/1，PASS |
| Device SN | HQDZTE0BFABBF0007 |
| test_id | `3102b555-a79` |
| 步骤 | 12 步，11 PASS / 0 FAIL / 1 SKIP（hdmi_camera_check） |
| 耗时 | 21:00:58 → 21:01:36（约 37s） |
| claim 状态 | `passed` |
| 历史任务 | `fb7d256e875a`（0005 PASS）、`fddf254d5dca`（0004 PASS） |

---

## 12. 常见问题与处理

| 现象 | 根因 | 处理 |
|---|---|---|
| 任务停 `oem_failed：DEVICE_SN 不一致` | 板端还是旧号（如人工烧过），或工单换了号 | 循环会先写入再校验；若写入失败看 `burn_oem.sh` 权限/脚本；确认后 retry |
| 身份回传 blocked「SN 已存在 / MAC 地址已存在」 | SE13 板端 SN0/MAC 是借 SM13 的号 | 确认走 Device-SN-only 路径（只发 device_sn）；平台解绑旧 Device SN 后 `retry-identity` |
| 设备不可用，任务暂停 | 板未上电/SSH 不通 | 上电后 resume；claim 保留，仍测同一 SN |
| 换板超时 | 旧板没断电，或新板没上电 | 按提示断电/上电；任务会暂停而不是重复测旧板 |
| 测试卡在某用例 | 夹具未接、脚本超时 | 看 syslog 具体 `QA_FAIL`；修夹具后 retry；禁用未接用例应改工单测试项 |
| 固件版本检查失败 | 板上固件与 manifest 不一致 | 核对 `bm_version` 与 `data/Firmware/SE13/fw_version.json`；SE13 默认不刷机，需人工升级或调整 manifest |
| TFTP 69 端口占用 | 其它任务/手工 tftp 占用 | 停掉占用进程；平台只会用本产品线目录 |
| 接口标志未置位 | 最后一步失败/被跳过 | 查 `set_interface_flag.sh` 输出；复测会从清标志开始 |

---

## 13. 代码与配置索引

| 功能 | 文件 |
|---|---|
| 循环 API | `backend/api/interface_loop_api.py` |
| 循环 worker / 领号 / 烧号 / 等换板 | `backend/services/interface_loop.py` |
| 工单拉取 / 规范化 / claim / 回填 / outbox | `backend/services/idh_service.py` |
| DEVICE_SN 烧写 / OEM 读取 / ATFT | `backend/services/oem_service.py` |
| 测试步骤构建 / 上传 / 用例执行 | `backend/services/config_service.py`、`backend/engine/script_runner.py` |
| 固件版本比对 | `backend/services/firmware_version.py` |
| 测试调度 / 自动回填触发 | `backend/services/test_manager.py` |
| SE13 脚本命令配置 | `cfg/SE13_cfg/script_cmd_cfg.ini` |
| SE13 测试项默认开关 | `cfg/test_case_config.ini` → `[SE13_interface_test]` |
| SE13 产品模板 | `cfg/profiles/SE13 S64-A0-A3-10/profile.json` |
| SE13 测试脚本 | `data/SE13_test_files/` |
| 固件版本 manifest | `data/Firmware/SE13/fw_version.json` / `cfg/SE13_cfg/fw_version.json` |
| Web 创建入口 | `frontend/src/views/IdhWorkOrderView.vue` |
| Qt 创建入口 | `qt_console/pages/idh_page.cpp` |

---

## 附录 A：平台 API 一览（接口循环相关）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/idh/work-order` | 拉工单（`test_code`，可选 `wo_no`） |
| GET | `/api/v1/idh/work-orders/{test_code}` | 工单快照 + 每 SN 的生产/接口/老化结果 |
| POST | `/api/v1/idh/task` | IDH 3.0.1 创建/复用测试任务 |
| POST | `/api/v1/idh/import` | 工单 SN 导入本地号池（生产测试用） |
| POST | `/api/v1/idh/identity` | 手动身份回传 |
| POST | `/api/v1/idh/outbox/retry-identity` | 重试 blocked 身份回传 |
| POST | `/api/v1/interface/loop/tasks/batch` | 按工位批量创建循环任务 |
| GET | `/api/v1/interface/loop/tasks` | 任务列表 |
| GET | `/api/v1/interface/loop/tasks/{id}` | 任务详情（含 runs） |
| POST | `/api/v1/interface/loop/tasks/{id}/{start\|pause\|resume\|stop}` | 任务控制 |
| POST | `/api/v1/interface/loop/tasks/{id}/failure-action` | retry / defective |
| POST | `/api/v1/interface/loop/tasks/{id}/release-claim` | 人工强制释放 SN |
| DELETE | `/api/v1/interface/loop/tasks/{id}` | 删除任务 |

## 附录 B：IDH 公有接口（平台侧调用）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/public/test/{test_code}` 或 `/public/test/{wo_no}/{test_code}` | 拉工单 |
| POST | `/public/test/{test_code}/task` | 创建/复用测试任务（3.0.1） |
| POST | `/public/test/{test_code}/identity` | 身份回传（SE13 只发 `device_sn`） |
| POST | `/public/test/{test_code}/log` | 测试日志上传（multipart） |
| POST | `/public/test/{test_code}/sn` | 接口测试结果回填 |
| POST | `/public/test/{test_code}/aging` | 老化结果回填 |

---

## 附录 A：关键口径

1. **SE13 不刷固件**：接口循环只写 DEVICE_SN + 产品字段；`flash_enabled=false` 时不向 TFTP 目录同步任何固件包。
2. **不动板端 SN0/MAC**：SE13 的 SN/MAC 由 SM13 组装时写入，接口测试只改 DEVICE_SN；身份回传 IDH 只传 `device_sn`，本地全量留档。
3. **SD `config.txt` 必须保留**：SE13 上电固定 IP 依赖它；U-Boot 卡住与它无关。
4. **产测码**：SE13 用 `AATEKHP8`；正式工单码（`9JP3UBCN` 等）禁止用于测试。
5. **换板靠断电**：同一块板 SSH 不断开时不会自动开下一轮；循环通过"SSH 断开→恢复"识别换板。
6. **失败即停**：接口循环一轮失败立即停止，需人工 retry/判不良，不自动重试。
7. **无人值守**：人工确认项与 HDMI 相机检查在循环里跳过（记 skip），不阻塞整轮。
