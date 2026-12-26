# SE13 接口测试稳定性测试方案（压力 / 异常 / 长稳）

- 版本：**v1.0（待 review）**
- 日期：2026-12-27
- 作者：VO_product2（PM）
- 被测：SE13（CV84X6）接口循环测试（`se13_interface_test`）
- 平台：SE9 `2.2.27`（工位 1 = `192.168.1.9`）
- 数据：IDH `AATEKHP8 / HQSN20261226001-ZB`（测试码，非正式工单）
- 参考：`docs/se13-interface-test-flow.md`（流程）、`docs/sm13-test-plan-20261226.md`（结构对照）

> 本方案只回答"测什么、怎么注入、怎么判、留什么证据"。SE13 **不刷固件、不写 SN0/MAC、不重启**，所有用例围绕接口循环（领 Device SN → SSH 写号 → 12 步测试 → 回填 → 换板）展开。

---

## 0. 目的

1. 验证 SE13 接口循环在**连续多轮、长时间运行**下的稳定性：不卡状态、不漏号、不重号、不丢回填。
2. 用软件手段注入**异常**（断网、SSH 失联、IDH 不可达、平台重启、烧号失败、测试项失败），验证降级/暂停/恢复/重试行为符合设计。
3. 形成可重复执行的**回归清单 + 量化指标**，后续每版平台发布前跑一遍。
4. 重点回答四个问题：
   - **连续跑 100 轮，SN 会不会重复/漏领/被覆盖？**
   - **异常发生后，任务能否停在明确状态并正确恢复？**
   - **平台资源（内存/DB/日志/outbox）会不会随时间劣化？**
   - **每轮 DEVICE_SN / INTERFACE_FLAG / 回填是否 100% 一致？**

## 1. 当前基线（已实测）

| 项 | 值 |
|---|---|
| 平台版本 | 2.2.27 |
| 工位 / DUT | 工位 1-SE13，`192.168.1.9`，`linaro/linaro` |
| 产测码 / 工单 | `AATEKHP8` / `HQSN20261226001-ZB`（100 行 Device SN，`sn_required=false`、`mac_required=false`） |
| 单轮基线 | 任务 `03e1ef0f2239`：12 步（11 PASS / 0 FAIL / 1 SKIP），约 **37 秒**，claim=`passed` |
| 其他通过轮次 | `fb7d256e875a`（SN 0005）、`fddf254d5dca`（SN 0004） |
| 当前 claim 占用 | `passed=4`、`failed=3`、`burned=1`（截至 12-27 00:00） |

结论：正常流程已闭环；本方案补**压力与异常**覆盖。

## 2. 环境与前置

| 项 | 要求 |
|---|---|
| 平台 | SE9 `127.0.0.1:18024` → `:8099`；`VERSION=2.2.27`；执行前 `active=[]`、`leases=[]` |
| 工位 | 工位 1：`192.168.1.9`（enabled）。工位 2（SM13 `192.168.1.10`）**不参与**，避免 TFTP 单 root 冲突 |
| DUT | SE13 测试板（**非量产板**）；SSH 可达；`/factory/OEMconfig.ini` 可读；`bm_version` 可执行 |
| SD 卡 | `config.txt` 提供固定 IP；**不删除、不改写**（本方案只在运行时改 netplan 做多工位，见 M 组） |
| IDH | `http://192.168.1.5:8081/api`，enabled=true、auto_fill=true；**不修改 `idh_config`** |
| 夹具 | USB、SD、网口、音频、HDMI 等按需接入；未接项在工单侧关闭，避免把夹具问题算成平台问题 |
| 工具 | SE9 上 `iptables`（异常注入）、`sqlite3`、`curl`；`scripts/repeat_interface_test.py`（单测直跑） |
| 备份 | 执行前备份板端 OEM（`oem_clear.py backup`）与平台 `results.db`；记录恢复命令 |

## 3. claim 状态机（SE13 判据）

`interface_loop_sn_claims(test_code, device_sn, task_id, status, seq)`：

```
(无 claim) --claim--> in_progress
                         │ OEM 校验通过（DEVICE_SN 回读一致）
                         ▼
                      burned ──测试通过──> passed
                         │
                         └──测试失败──> failed（新任务不复用；可 retry/release）
                         └──判不良────> defective（永不复用）
```

SE13 特有：
- 每轮先 **SSH 写 DEVICE_SN**（只写 DEVICE_SN + 产品字段，`INTERFACE_FLAG` 先清 `0x00`），再读 OEM 校验；
- 身份回传 IDH **只带 `device_sn`**；板端 SN0/MAC 只在平台本地 `idh_device_identity` 留档；
- `stop` 只在"确认未烧录"时释放 claim；`burned/passed` 一律保留。

## 4. 三种执行模式

| 模式 | 方式 | 用途 | 单轮耗时 |
|---|---|---|---|
| **A 真换板** | 人工断电 → 换板 → 上电 | 验证真实换板节拍、不同板 DEVICE_SN 覆盖 | ~1 min + 人工 |
| **B 模拟换板** | 测试通过后，SE9 上 `iptables` DROP 到 `192.168.1.9` 全部流量 5–10s 再恢复 → 循环判定"SSH 断开→上线"，自动开下一轮 | **压力/长稳主力**，无需现场 | ~45–60 s/轮 |
| **C 单测直跑** | `scripts/repeat_interface_test.py --line SE13 --device-ip 192.168.1.9 --rounds N` | 只验证测试用例/脚本层稳定性（不走领号/烧号） | ~40 s/轮 |

约定：
- 涉及**领号/烧号/换板/claim** 的用例走 A/B；
- 涉及**用例本身、脚本、日志** 的压测走 C；
- 涉及**失败/暂停/停止/断网** 的用例优先走 B，避免反复人工换板。

## 5. 测试矩阵

| 组 | 主题 | 用例数 |
|---|---|---|
| N | 正常流程 | 6 |
| T | 压力 / 长稳 | 8 |
| X | 异常注入（断网/SSH/烧号/测试失败） | 10 |
| F | 失败与重测 | 5 |
| P | 暂停 / 恢复 | 4 |
| S | 停止 / 删除 / 不良 | 4 |
| D | 数据与身份一致性 | 8 |
| L | 日志完整性 | 5 |
| U | IDH 回填完整性 | 6 |
| C | 并发 / 工位互斥 | 4 |
| M | 多工位轮换（可选，运行时 netplan） | 4 |

---

## 6. 用例明细

### 6.1 N — 正常流程

**N-01 单轮通过（基线复测）**
- 步骤：建任务（工位 1、AATEKHP8、`max_cycles=1`）→ 上电 → 自动完成
- 预期：`claiming_sn → writing_oem → burning_device_sn → checking_device → 12 步 → done`；11 PASS/0 FAIL/1 SKIP；claim=`passed`
- 证据：task id、test id、`/tests/{id}` 全步骤、板端 `DEVICE_SN`、`INTERFACE_FLAG=0x01`

**N-02 连续 3 轮（模拟换板）**
- 步骤：`max_cycles=3`，每轮通过后用 §4-B 模拟换板
- 预期：SN 按工单顺序递增；每轮板端 DEVICE_SN 被覆盖为新号；无重复/跳号

**N-03 烧号幂等（板上已是目标 SN）**
- 步骤：release 当前 SN 后重建任务，使领到同一 SN
- 预期：`burn_device_sn` 返回 `skipped=true`，不重复写；测试正常执行

**N-04 测试项选择生效**
- 步骤：工单侧关闭 `eth_check` 后重建任务
- 预期：该步不执行；步骤数与工单一致；HDMI 相机项仍 skip

**N-05 同任务重入（stopped 后再 start）**
- 预期：预算已满时 409；未满时复用本轮 SN，不领新号

**N-06 换真板**
- 步骤：A 模式断电换另一块 SE13（板上 DEVICE_SN 任意）
- 预期：下一轮领新 SN 并覆盖烧写；回读一致；不因旧号不同而失败

### 6.2 T — 压力 / 长稳（重点）

**T-01 连续 30 轮（模拟换板）**
- 步骤：`max_cycles=30`；每轮通过后 iptables DROP 8s → 恢复
- 预期：30/30 通过；SN 连续；claim 全 `passed`；无人工干预
- 记录：每轮耗时、当前 SN、步骤数、内存

**T-02 连续 100 轮（需扩数据，见 §10）**
- 预期：成功率 100%（稳定夹具）；单轮耗时稳定在 37–60s；无卡死
- 监控：每 10 轮采样 `product-test` RSS、`results.db` 大小、`/data` 占用、日志目录大小

**T-03 8 小时长稳（≥300 轮或号用完）**
- 预期：无状态机卡死（任一任务停在非终态 >5 min 即失败）；RSS 增长 ≤20%；无 fd/线程泄漏；outbox 为空
- 每 30 min 记录：轮次、通过率、内存、DB、日志大小、磁盘

**T-04 快速建/停压力（10 次）**
- 步骤：建任务→运行 10s→stop→删除，重复 10 次（每两次之间等待租约释放）
- 预期：无残留租约、无残留 claim（未烧录的释放，已烧录保留）、无重复任务

**T-05 短时高频换板（模拟 2s 断电）**
- 步骤：每轮通过后 DROP 2s 即恢复
- 预期：循环能识别"断开→上线"并继续；若 2s 太短未识别，任务应等待而不是重复测同一 SN

**T-06 号池耗尽行为**
- 步骤：把剩余可领 SN 跑完（或强制 claim 到末尾）
- 预期：任务 `paused/waiting_sn`，语音提示；不重复领号、不报异常

**T-07 单测直跑 50 轮（C 模式）**
- 命令：`python3 scripts/repeat_interface_test.py --line SE13 --device-ip 192.168.1.9 --rounds 50 --profile stable`
- 预期：通过率 ≥98%（稳定子集）；失败项与 syslog 一致；报告写入 `reports/`

**T-08 平台重启 10 次（空窗）**
- 步骤：无任务时 `systemctl restart product-test` ×10
- 预期：`_recover` 不产生幽灵任务/租约；启动后 `active=[]`、`leases=[]`

### 6.3 X — 异常注入（全部软件手段，可逆）

注入命令（在 SE9 执行；**执行前记录原规则，结束立即删除**）：

```bash
# 等效拔网线（DUT 全部流量）
iptables -I INPUT  -s 192.168.1.9 -j DROP
iptables -I OUTPUT -d 192.168.1.9 -j DROP
# 恢复
iptables -D INPUT  -s 192.168.1.9 -j DROP
iptables -D OUTPUT -d 192.168.1.9 -j DROP

# 等效 IDH 不可达
iptables -I OUTPUT -d 192.168.1.5 -p tcp --dport 8081 -j DROP
iptables -D OUTPUT -d 192.168.1.5 -p tcp --dport 8081 -j DROP
```

**X-01 领号后、烧号前断网**
- 预期：`burn_device_sn` 失败 → claim `failed`、任务 `oem_failed` 停止；恢复后 retry 复用同 SN

**X-02 烧号过程中断网（写字段中途）**
- 预期：烧号失败停止；**不得把该 SN 标 passed**；恢复后 retry 重新写并回读校验

**X-03 测试执行中断网 10–20s**
- 预期：当前用例失败 → 测试 `failed` → 任务停止；claim `failed`；`INTERFACE_FLAG` 不被置 `0x01`；恢复后 retry

**X-04 断网持续到等待换板**
- 预期：任务停在 `waiting_unplug/waiting_plug` 或暂停；不重复测同一 SN；恢复后继续

**X-05 等待换板超时（板子一直在线）**
- 预期：不自动开下一轮；按超时提示（`waiting_plug`/`waiting_unplug` 超时）停止并播报

**X-06 平台服务重启（测试运行中）**
- 预期：`_recover` 自动恢复 running 任务；中断的测试重建；同一 claim/SN 不丢；不出现两个 worker 同测

**X-07 平台服务重启（烧号窗口）**
- 预期：重启后任务继续；若 OEM 已写入则校验通过进入测试；未写入则重写；SN 不重复

**X-08 IDH 不可达（建任务/测试中）**
- 预期：工单用本地快照；测试继续；身份/日志/结果进 `idh_outbox`；恢复后自动补传

**X-09 IDH 回填 429/断网后的补传去重**
- 预期：outbox 清空；IDH 侧无重复结果；本地 `idh_fill_history` 无重复

**X-10 身份冲突（SN/MAC 已存在）**
- 步骤：用一条板上 SN0/MAC 与 IDH 已有记录冲突的板（或请 IDH 侧构造）
- 预期：SE13 只传 `device_sn`，正常路径不应冲突；若构造出冲突，记录 `blocked`、不反复重试；人工解绑后 `POST /idh/outbox/retry-identity` 成功

> 说明：不真断电（无远程电源），用网络失联等价；真断电只在 M/A 模式人工执行。

### 6.4 F — 失败与重测

**F-01 用例失败（人工拔 SD/USB）**
- 步骤：跑到 `sdcard_check`/`usb_check` 时拔掉卡/设备
- 预期：对应步骤 FAIL，其他步骤继续；测试 `failed`；任务停止；失败项写入 claim/回填

**F-02 `failure-action=retry`**
- 预期：同一 SN 重测；claim 回 `in_progress`；OEM 重新写入并校验

**F-03 新任务重测**
- 预期：领**新 SN**；失败 SN 保持 `failed` 不再分配

**F-04 `release-claim`（人工确认未烧录/设备损坏）**
- 预期：需 `confirm=true` + 原因；写审计日志；释放后该 SN 可再领（可能领回同一号）

**F-05 判不良 `defective`**
- 预期：claim=`defective`；新任务永不复用；自动创建新任务继续下一块板

### 6.5 P — 暂停 / 恢复

**P-01 测试中暂停**：当前步骤结束/边界暂停，claim/租约保留
**P-02 暂停后恢复**：同一 SN、重新写 OEM、重跑测试
**P-03 暂停中删除**：保留已烧录 claim
**P-04 暂停 → 平台重启 → 恢复**：任务自动恢复或 resume 后继续，不丢号

### 6.6 S — 停止 / 删除

**S-01 测试中停止（已烧录）**：claim 保留；不置接口标志；租约释放
**S-02 烧录前停止（未烧录）**：claim 释放；日志明确"确认未烧录"
**S-03 删除任务**：passed/burned 保留；oem_failed 释放；runs 删除
**S-04 停止后立即建新任务**：旧租约已释放，新任务可启动；不出现同工位两任务

### 6.7 D — 数据与身份一致性（重点）

每条用例都在轮前/轮后做 SQL 快照对比：

```sql
SELECT device_sn, task_id, status, seq, updated_at
FROM interface_loop_sn_claims WHERE test_code='AATEKHP8' ORDER BY seq;
```

**D-01 DEVICE_SN 三方一致**：任务 `current_device_sn` = 板端 `/factory/OEMconfig.ini` DEVICE_SN
**D-02 SN 不复用**：passed/failed/burned/defective 不再被新任务领取（连续 5 轮验证）
**D-03 SN 不漏/不跳**：连续领取 `seq` 单调；无重复行
**D-04 板端 SN0/MAC 不变**：每轮前后 `SN0/MAC0/MAC1` 与基线一致（只允许 DEVICE_SN 变化）
**D-05 INTERFACE_FLAG 时序**：烧号后 0x00 → 测试最后 0x01；失败轮保持 0x00
**D-06 身份本地留档**：`idh_device_identity` 每块板有 SN/MAC 记录（即使 IDH 只收 device_sn）
**D-07 停止/释放后的 claim 行为**：未烧录释放后可再领；已烧录保留
**D-08 claim 与任务状态一致**：任务 stopped 时不存在 `in_progress` 悬挂行（人工停止未测试的除外）

### 6.8 L — 日志完整性

**L-01** 每轮步骤数=12，步骤含 result/message/duration
**L-02** 失败步骤 message 含具体原因（如 `QA_FAIL_USB`、`NO-CARRIER`）
**L-03** `syslog_{test_id}.log` 在步骤执行时实时落盘（时间戳对齐）
**L-04** `journalctl -u product-test` 有领号/烧号/校验/回填关键行
**L-05** 长稳后日志有轮转/清理策略，不撑爆 `/data`

### 6.9 U — IDH 回填完整性

**U-01** 身份回传：每轮 `device_sn` 成功（SE13 不带 SN/MAC）
**U-02** 结果回填：PASS/FAIL + 失败项写入工单行
**U-03** 日志上传：`syslog+run jsonl` 上传成功，`log_url` 返回
**U-04** 断网排队：outbox 补传成功、无丢失
**U-05** 无重复：同一 SN/测试不产生重复记录
**U-06** 数量对账：平台成功轮次 = IDH 新增结果条数（按 device_sn 对账）

### 6.10 C — 并发 / 工位互斥

**C-01 同工位重复建任务**：第二个请求 409；不静默替换
**C-02 同工位并发 start**：只产生一个测试
**C-03 SE13 + SM13 同时运行**：验证 TFTP 单 root 冲突行为（预期第二个任务报"TFTP 已被其它目录占用"，记为已知限制 P1；不得串固件/串 OEM）
**C-04 两个任务抢同一 SN**：新任务跳过已有 claim，不会重复领同号

### 6.11 M — 多工位轮换（可选）

**前提**：不改 SD `config.txt`；只在运行时改板端 netplan/`ip addr` 切 IP，测试后恢复。仅单板轮换。

**M-01** 板子在 `.9` 与临时 `.30` 各跑一轮：每轮不同 SN，租约按工位释放
**M-02** 运行中切 IP：原任务 SSH 失联 → 暂停/失败，claim 保留；新 IP 建任务可继续
**M-03** 暂停后换 IP 恢复：不得把新 IP 的板当成旧任务 SN 继续测
**M-04** 工位配置与实际 IP 不一致：任务 `waiting_ssh` 超时暂停，不误烧、不误标 passed

---

## 7. 证据规范（每个用例必须留）

1. 任务快照：`GET /api/v1/interface/loop/tasks/{id}`（含 current_step/message/计数/current_device_sn）
2. 测试详情：`GET /api/v1/tests/{test_id}`（全步骤 + 耗时）
3. 板端快照：`/factory/OEMconfig.ini`（DEVICE_SN/SN0/MAC0/MAC1/INTERFACE_FLAG）、`bm_version`
4. 号池快照：`interface_loop_sn_claims`（按 `seq` 排序）
5. IDH：工单行状态、identity/结果/log 记录、outbox 状态
6. 资源：`ps -o rss,pcpu -p $(pidof uvicorn)`、`du -sh results.db log data`、`df -h /data`
7. 时间戳：任务创建/开始/结束、烧号起止、步骤起止、回填时间

统一存 `docs/test-runs/SE13-<日期>-<用例号>.md`，并在本文件登记结论。

## 8. 判定标准（量化）

| 指标 | 通过线 |
|---|---|
| 正常轮通过率（稳定夹具） | 100%（压力组允许 ≤1% 环境性失败，且失败原因可归因） |
| 单轮耗时 | 37–60s（对比基线 37s，波动 ≤±60%） |
| SN 重复/漏号 | **0 次**（硬性） |
| claim 悬挂 | 任务终态后 `in_progress` 残留 = 0（人工停止未测除外） |
| 状态机卡死 | 非终态 >5 min = 0 次 |
| 服务 RSS 增长（8h） | ≤20% |
| outbox（网络恢复后） | ≤5 min 清空，无重复记录 |
| 换板识别 | 模拟断网 5–10s 后 ≤60s 进入下一轮 |
| 身份回传 | 每轮 device_sn 一致率 100% |

- **不通过**：出现 SN 重复/覆盖/漏号、回填丢失、状态机卡死、板端 SN0/MAC 被改。
- 任一"不通过"立即停止该组，修复后回归再继续。

## 9. 执行顺序与批次

| 批次 | 内容 | 预计 |
|---|---|---|
| B1 | N-01..N-06 基线复测 | 30 min |
| B2 | D 组一致性（含 5 轮连跑） | 40 min |
| B3 | X 组异常注入（iptables，无需现场） | 90 min |
| B4 | F/P/S 失败/暂停/停止 | 45 min |
| B5 | L/U 日志与回填 | 30 min |
| B6 | C 并发 | 20 min |
| B7 | T-01/T-04/T-05/T-07/T-08 压力项 | 2 h |
| B8 | T-02/T-03 长稳（100 轮 / 8h） | 1–2 天 |
| B9 | M 多工位（可选） | 40 min |

每批结束更新本文件"执行结果"并汇报 PM。

## 10. 数据预算与扩容

- 只用 **AATEKHP8**（100 行 Device SN）；当前已用 8 行（passed 4 / failed 3 / burned 1），**剩余 92 行**。
- T-02（100 轮）+ T-03（8h，≥300 轮）需要 ≥400 行，**必须先扩容**：
  - 由「代码开发」在 IDH 侧为 SE13 增加 **300–500 行** Device-SN-only 数据（`sn_required=false`、`mac_required=false`，连号、不与正式工单冲突）；
  - 或新建专用测试码（如 `SE13STR1`），保留 AATEKHP8 给日常验收；
  - 扩容后平台重新拉工单（`POST /idh/work-order`）并核对 `sn_count`。
- **禁止使用 `9JP3UBCN`**（正式工单，平台黑名单会 400）。

## 11. 已知限制（按预期处理）

| 级别 | 限制 | 处理 |
|---|---|---|
| P1 | TFTP 单 root：SE13 接口循环与 SM13 刷机/循环不能同时依赖同一 TFTP root | 压测期间停用工位 2；C-03 只验证"报错不串数据" |
| P1 | 无远程电源，真断电/真换板需人工 | 压力组用 iptables 模拟换板；真换板只在 N-06/A 模式 |
| P2 | `hdmi_camera_check` 在接口循环固定 SKIP | 属设计行为，不计失败 |
| P2 | DEVICE_SN 每轮被覆盖（同板压测） | 仅限测试板；量产板不得执行本压测 |
| P2 | IDH 身份冲突只能人工解绑 | blocked 不算平台缺陷；记录并走 `retry-identity` |

## 12. 风险与回退

- **只改 DEVICE_SN，不动 SN0/MAC**；每轮前后对比板端 OEM，发现 SN0/MAC 变化立即停测。
- **不删/不改 SD `config.txt`**（固定 IP 依赖）；多工位只改运行时 netplan，结束恢复。
- **不刷固件**；`flash_enabled=false`，压测期间不向 `data/Firmware/SE13/` 放刷机包。
- iptables 规则逐条记录并在用例结束/异常退出时删除；提供一键恢复脚本。
- 平台 `results.db` 执行前备份；长稳期间监控磁盘，低于 2GB 立即停测。
- 测试板如果曾被人工烧过号，先备份 OEM 再开始；所有破坏性操作记录时间与操作人。

## 13. 待确认 / 待办

1. **数据扩容**：是否由「代码开发」为 SE13 增 300–500 行测试 Device SN（或新建 `SE13STR1`）——决定 T-02/T-03 能否执行。
2. **测试板**：确认 `192.168.1.9` 这块板可用于反复改 DEVICE_SN（非量产/非送样板）。
3. **执行窗口**：长稳 8h 期间工位 2（SM13）是否停用（TFTP 单 root）。
4. **M 组多工位**：是否保留（SE13 目前只有工位 1；单板轮换需要运行时改 IP）。
5. **真换板用例**：人工换板节拍由谁配合（每轮约 1 min）。

（执行结果章节在每批完成后补充）
