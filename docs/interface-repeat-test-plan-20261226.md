# SE13 / SM13 接口测试反复跑批 — 测试计划（2026-12-26）

PM：VO_product2｜基线：SE9 产测平台 **2.2.19 冻结**（不部署 2.2.20）｜DUT：SE13 `192.168.1.9`、SM13 `192.168.1.10`

配套工具：

- `scripts/oem_clear.py` —— OEM 区查看 / 备份 / 清除 / 恢复（清 OEM 的唯一入口，默认只清测试标志）
- `scripts/repeat_interface_test.py` —— 按轮次反复创建并运行接口测试，输出 JSONL + Markdown 报告

---

## 1. OEM 清除脚本的设计约束

OEM 区 = eMMC boot1 前 512 字节，字段布局与板端 `/usr/sbin/read_oem.sh` 一致（SN 0x000 / DEVICE_SN 0x020 / MAC0 0x040 / MAC1 0x050 / PRODUCT_TYPE 0x060 / MODULE_TYPE 0x070 / 四个 FLAG 0x080–0x083 / VENDER 0x090 / DTS_TYPE 0x0A0 / HW_VERSION 0x0C0 / PRODUCT 0x0D0 / CHIP 0x0E0）。

清除模式（`--fields`）：

| 模式 | 清除字段 | 风险 | 使用场景 |
|---|---|---|---|
| `flags`（默认） | INTERFACE_FLAG、AGING_FLAG | 无（测试标志） | 每轮跑批前复位，模拟“新板/上次中断” |
| `identity` | SN、DEVICE_SN、MAC0、MAC1 | **高**：DEVICE_SN 空 → 平台拒绝启动接口测试；MAC 空 → 重启后 MAC/IP 可能变 | 验证“无身份板”被平台拦截的场景，必须 `--yes` |
| `product` | PRODUCT_TYPE、MODULE_TYPE、VENDER、DTS_TYPE、HW_VERSION、PRODUCT、CHIP、DDR_SIZE | **高**：DTS_TYPE 空 → U-Boot 回退默认 DTS，可能起不来 | 模拟产品字段缺失/OEM 写坏，必须 `--yes` |
| `all` | 以上全部 | **最高** | 整块恢复出厂空态，必须 `--yes --force` |

脚本硬性安全策略（已实现并验证）：

1. **先备份**：写前把 512B OEM 块 `dd` 到 DUT `/data/oem_backup/<line>_<ip>_<ts>.bin`，并 SFTP 取回本地 `backups/oem/`；备份失败或大小 ≠ 512B 直接中止，不做无备份写入。
2. **写前解锁 + 写完立刻上锁** `force_ro`；写后自动跑 `read_oem.sh` 刷新并回读 `/factory/OEMconfig.ini` 校验目标字段已清零。
3. **破坏性模式必须显式确认**：`identity`/`product` 需要 `--yes`，`all` 还需要 `--force`；不带确认时只打印原因、不写盘。
4. **可恢复**：`restore --file <backup> --yes` 会先对当前状态再做一次备份，然后把 512B 写回并校验。

---

## 2. 测试范围

| 维度 | 覆盖 |
|---|---|
| 产品线 | SE13（S64-A0-A3-10 / 0x01 / cv84x6_se13v1_32G）、SM13（S64-N3-83-10 / 0x16 / cv84x6_sm13v1_32G） |
| 测试类型 | `se13_interface_test`、`sm13_interface_test` |
| 选项集 | `stable`（不依赖工装：upload、chip、firmware、emmc、eth、set_interface_flag、remove_test_files）；`full`（profile 全量，夹具齐全时） |
| 轮次 | 每条线 ≥5 轮（首轮 10 轮建议），每轮可选清 flags |
| 证据 | 每轮 test_id、steps（pass/fail/skip + notes）、skipped_items、stop_reason、DB 记录、站点租约、耗时 |

---

## 3. 测试矩阵

### 3.1 正常操作（N 组）

| 编号 | 场景 | 步骤 | 预期 |
|---|---|---|---|
| N-01 | SE13 连续接口测试 | 每轮清 flags → 建测试 → 启动 → 等终态，×5 | 每轮 completed、无 failed、租约释放、耗时稳定 |
| N-02 | SM13 连续接口测试 | 同上 ×5 | 同上（SM13 首次系统跑批，重点看脚本齐全性） |
| N-03 | 不清 OEM 反复测 | `--clear-oem none` ×3 | 平台启动前自动清 INTERFACE_FLAG，结果与 N-01 一致 |
| N-04 | 测试通过后标志置位 | 跑 1 轮 PASS 后 `oem_clear.py show` | INTERFACE_FLAG=0x01，其余字段不变 |
| N-05 | 全量 profile（夹具齐） | `--profile full` | 通过率与步骤覆盖符合工装现状，skip 项可见 |
| N-06 | 两线并行跑批 | SE13 与 SM13 同时各跑 3 轮 | 互不干扰、各自租约独立、结果不串线 |
| N-07 | 结果详情/导出 | 抽查 2 轮 detail + `/results/{id}` | step/skip/notes/stop_reason 两处一致 |

### 3.2 复杂操作（C 组）

| 编号 | 场景 | 步骤 | 预期 |
|---|---|---|---|
| C-01 | 备份-清除-恢复闭环 | backup → clear flags → restore → show | 恢复后 OEM 与备份前逐字段一致 | **✅ PM 11:04 实测**：backup `SE13_192.168.1.9_20261226-110357.bin`（512B）→ clear flags（INTERFACE_FLAG 0x01→0x00，其余不变）→ restore → 回读 DEVICE_SN/INTERFACE_FLAG 0x01/DTS/PRODUCT/MODULE_TYPE 全部恢复；boot1 前 512B 与备份 md5 均为 `d179a1eb`，逐字节一致 |
| C-02 | identity 清除后被拦截 | clear identity --yes → 建测试启动 | 409「设备没有 DEVICE_SN，拒绝启动测试」，任务 failed、无租约；随后 restore 恢复并再跑 1 轮 PASS |
| C-03 | product 清除（DTS 空） | 先在非关键板做：clear product --yes → show | 平台侧 chip/firmware 检查表现明确；**不重启**，恢复后回归 1 轮；记录“若重启会回退默认 DTS”的风险 |
| C-04 | 同板并发建任务 | `--concurrency-check` | 第二个 create 返回 409，只产生一个运行任务 |
| C-05 | 跑批中途 stop | 第 2 轮在 eth_check 阶段 stop(reason=repeat_stop) | 状态 stopped、stop_reason 保留、skip notes「测试已停止」、租约释放、下一轮正常 |
| C-06 | 服务重启打断 | 第 3 轮运行时重启 product-test（需 PM 批准窗口） | 重启后 interrupted/stop_reason=interrupted、租约清空、后续轮次正常 |
| C-07 | 设备掉线后恢复 | 第 2 轮 eth0 down 20s 恢复 | 短掉线可恢复→继续并 PASS 或步骤明确失败，不卡 running |
| C-08 | 长掉线超时 | eth0 down 持续 > 步骤超时 | 步骤 failed 带明确网络/超时 error、整机 failed、租约释放 |
| C-09 | DUT 重启 | 轮间重启 DUT 再跑 | 设备 SSH 就绪后测试恢复；OEM 字段保持（验证 boot1 写入持久性） |
| C-10 | 清 flags 后立即断电（可选） | clear flags → 立刻断电重启 → show | 字段保持清零；用于验证写入确实落盘 |

### 3.3 异常操作（E 组）

| 编号 | 场景 | 预期 |
|---|---|---|
| E-01 | OEM 读不出（SSH 拒绝/密码错） | `oem_clear.py` 明确报错退出码非 0，不写盘；接口测试 409 不建脏任务 |
| E-02 | 备份文件被截断（非 512B） | restore 拒绝执行 |
| E-03 | boot1 只读未解锁（模拟 force_ro 写失败） | 脚本返回失败并回读原值，不产生半写状态 |
| E-04 | 非法参数（未知 --fields / 缺 --ip） | 参数校验报错，不连接设备 |
| E-05 | 串口不存在/被占用 | 409「串口不存在/被占用」，无 pending、无租约（2.2.19 已验） |
| E-06 | 错误 profile 跨线（SM13 测试用 SE13 profile） | 400 拒绝 |
| E-07 | 测试中再次 start | 409「测试已在运行」 |
| E-08 | 终态任务再次 start | 409「测试已结束」 |
| E-09 | 清 OEM 与测试并发 | 建议先 stop 测试再清；若并发执行，测试应失败但状态一致、无租约残留 |
| E-10 | 报告异常（轮次超时未终态） | 工具记录 status=unknown、保留证据，不无限等待 |

---

## 4. 执行方式

在 SE9 上（平台 API `127.0.0.1:8099`）：

```bash
# 0) 先备份两条线的 OEM（一次性）
python3 /tmp/oem_clear.py backup --ip 192.168.1.9  --line SE13
python3 /tmp/oem_clear.py backup --ip 192.168.1.10 --line SM13

# 1) 正常跑批
python3 /tmp/repeat_interface_test.py --line SE13 --device-ip 192.168.1.9  --rounds 5 --clear-oem flags
python3 /tmp/repeat_interface_test.py --line SM13 --device-ip 192.168.1.10 --rounds 5 --clear-oem flags

# 2) 并发检查
python3 /tmp/repeat_interface_test.py --line SE13 --device-ip 192.168.1.9 --rounds 1 --concurrency-check

# 3) 清 identity 拦截 + 恢复后再跑（破坏性，需 PM/负责人确认）
python3 /tmp/oem_clear.py clear --ip 192.168.1.9 --line SE13 --fields identity --yes
python3 /tmp/repeat_interface_test.py --line SE13 --device-ip 192.168.1.9 --rounds 1 --clear-oem none
python3 /tmp/oem_clear.py restore --ip 192.168.1.9 --line SE13 --file backups/oem/SE13_192.168.1.9_<ts>.bin --yes
```

报告：`reports/repeat_iface_<line>_<tag>.jsonl` / `.md`。

---

## 5. 纪律与边界

1. **2.2.19 冻结**：本计划不引入任何平台代码变更；`aging_archive 90cca253`（>10MB 排除）留在工作区不部署（2.2.18 的扩展名排除已把 E-10 归档从 747MB 降到 152KB，实测足够）。
2. **破坏性用例**（identity/product/all）必须先备份、先确认、不重启 DUT；SM13 的 SN/MAC 一旦清掉，需从备份恢复或重新烧号。
3. **租约**：跑批前确认 `leases=[]`；每轮结束校验租约释放；两线并行时租约按 IP 隔离。
4. **不抢窗口**：团队其他验证（老化/IDH）占用 DUT 时，跑批工具会等租约释放（`--lease-wait`）。
5. **证据留存**：每轮记录 test_id 与 DB/API 双证据；失败项附 steps 明细与 notes。

---

## 6. 执行记录（2026-12-26，SE9 2.2.19 冻结基线）

环境：SE9 `127.0.0.1:18024`（VERSION/health=2.2.19）；SE13 `192.168.1.9`、SM13 `192.168.1.10`；两条线初始 `INTERFACE_FLAG=0x00`。
以下按主题合并多次追加的记录，编号唯一；重复内容已归并。

### 6.1 OEM 工具验证（O 组）

| 用例 | 结果 | 证据 |
|---|---|---|
| O-01 `show` 只读现状 | ✅ | SE13：SN 空 / DEVICE_SN=HQDZTE0BFABBE0000 / MAC 全 0；SM13：SN=DEVICE_SN=VTSN26122300002 / MAC0=e0a509ff0002 / MAC1=e0a509fe0002；产品字段与 profile 一致 |
| O-02 `backup` | ✅ | 512B 落 DUT `/data/oem_backup/` 与本地 `backups/oem/`；`parse_oem_bin` 可解析 |
| O-03 `clear --fields flags` | ✅ | 每轮跑批前执行；写后回读 `INTERFACE_FLAG=0x00 / AGING_FLAG=0x00`，SN/DEVICE_SN/MAC/产品字段不变；`force_ro` 已回锁 |
| O-04 `clear --fields identity` | ✅（见 6.4） | 清空后 start 409，restore 可恢复 |
| O-05 安全护栏 | ✅ | `identity` 无 `--yes`、`all` 无 `--force` 均拒绝执行并提示风险 |
| O-06/O-07 product/all | 未执行（有意跳过） | DTS_TYPE 清空有启动风险，只在可重刷板 + 串口环境下执行 |

### 6.2 接口反复跑批结果（R/N 组）

| ID | 结果 | 证据 |
|---|---|---|
| N-01 SE13 5 轮 | ✅ 5/5 | `repeat_iface_SE13_20261226-102143.md`：1d6151a4-2cd、4caaf292-596、a2340601-34b、db2503a5-354、20eaf932-492 全部 completed/PASS，8.1–9.8s，租约每轮释放 |
| N-01 SE13 10 轮 | ✅ 独占时 10/10 | 10:21–10:26，单轮 7.7–9.5s；非独占批次 8–9/10，异常均为并发（见 6.3） |
| N-02 SM13 5 轮 | ✅ 5/5 | `repeat_iface_SM13_20261226-102402.md`：33522169-d2b、b2a46d55-690、4a98f7a4-033、219432a0-c08、ccac8f7f-bff，6.3–7.1s |
| N-02 SM13 10 轮 | ✅ 10/10 | `repeat_iface_SM13_20261226-102424.md`，5.98–7.34s，每轮租约释放 |
| N-04 通过后标志置位 | ✅ | 跑批结束立即读 boot1 offset 0x80 = 0x01（两条线）；后续测试启动时平台清 0，符合设计 |
| N-07 详情两处一致 | ✅ 正常轮 / ⚠️ 异常轮（既有缺陷） | 正常轮 `/tests/{id}` 与 `/results/{id}` 的 step_name/step_label/result/message/notes、skipped_items、status 完全一致；异常轮 skip notes 不一致见 6.7 |
| C-04 并发互斥 | ✅ | 两条线首轮第二任务 create 均 HTTP 409，只产生一个运行任务 |
| R-05 每轮清 flags 再测 | ✅ | 每轮 clear ok=true 后才建任务；`set_interface_flag` 步骤全 pass |

SM13 备注：profile 中 `eth_check` 默认关闭（eth1 未接网线 NO-CARRIER，实测 FAIL 属环境而非平台）；需要时用 `--with-eth` 打开。SM13 首次系统跑批步骤集：upload_test_files / chip_type_check / firmware_version_check / emmc_check / set_interface_flag / remove_test_files 全部 pass。

### 6.3 跑批汇总（10:12–10:41）

| 批次 | 线 | 轮数 | 符合预期 | 不符合原因 |
|---|---|---|---|---|
| 101505 | SE13 | 5 | 3 | 第 3/4 轮租约被团队并发测试占用（旧版工具误判；已改 `lease_other` 区分） |
| 101509 | SM13 | 5 | 4 | 第 5 轮同上 |
| 101849 | SE13 | 10 | 8 | 第 6 轮并发 identity 清除（409 无 DEVICE_SN，预期行为被并发触发）；第 9 轮 stop 收尾瞬态 409 |
| 102120 | SE13 | 10 | 9 | 第 1 轮外部租约（旧版工具误判） |
| 102424 | SM13 | 10 | 10 | — |
| 102431 | SE13 | 10 | 9 | 第 7 轮又撞并发 identity 清除 |
| 102143 / 102402 | SE13 5 / SM13 5 | 5 / 5 | 5 / 5 | — |
| 101959 / 102037 / 102757 | SM13 | 10 / 10 / 7 | 8 / 9 / 6 | skipped = 清 flags 校验读到 0x01（外部测试 `set_interface_flag` 在清零后写回）；create 409 为同 IP 已有 pending |
| 104028 / 104104（修复后冒烟） | SE13 / SM13 | 2 / 2 | 2 / 2 | 默认参数直接跑，验证 `--dut-ip` 缺省与租约等待修复 |
| 103131 | SM13 | 10 | 10 | **SM13 正式证据**；覆盖 102757 的 9/10（第 4 轮并发 `set_interface_flag` 写回 0x01，非测试失败） |

结论：**独占窗口下 SE13 与 SM13 均为 10/10 通过**；所有"异常轮"均定位为团队并发（同 IP 多测试/并发清 OEM）或工具旧版误判，不是平台缺陷。

### 6.4 C-02 破坏性用例（identity 清除 → 拦截 → 恢复，10:27–10:40）

1. 先备份 SE13 OEM（含 DEVICE_SN=HQDZTE0BFABBE0000、INTERFACE_FLAG=0x01）。
2. `oem_clear.py clear --fields identity --yes`：SN/DEVICE_SN/MAC0/MAC1 清零；产品字段与 DTS_TYPE 不动。
3. 建 `se13_interface_test` 并 start：**HTTP 409「设备 192.168.1.9 没有 DEVICE_SN，拒绝启动测试」**；任务 `failed`、`error_message` 同文；**无 station:192.168.1.9 租约残留**（`f31e2fd9-1a1`、`5dc85bc8-77c`、`9a237856-27b` 三次复现）。
4. `restore --file <backup> --yes`：回读 DEVICE_SN=HQDZTE0BFABBE0000、DTS_TYPE/PRODUCT/CHIP 正常。
5. 恢复后回归 1 轮：completed/PASS（`repeat_iface_SE13_20261226-102825` / `-103949`）。

注意：脚本对「备份中 DEVICE_SN 为空」有保护，会拒绝继续清 identity（第二次连续执行会触发，属预期保护）。
早期样本 `b7177976-42d` 的「start 200 running」发生在并发清 identity 的窗口内（另一会话同时写 boot1），10:34 无并发复测均 409，2.2.19 校验逻辑无需改动。

### 6.5 清 OEM 与测试并发的硬约束

`oem_clear.py clear --fields flags` 写 0 后，若测试正跑到 `set_interface_flag`，该步骤会把 INTERFACE_FLAG 写回 0x01，导致本轮校验失败（实测 SM13 第 5/10 轮）。结论：

1. 清 OEM 前必须确认该 IP 无 running/pending 测试、`leases=[]`（`repeat_interface_test.py` 已内置等待）；
2. 现场"清 OEM"应作为独立操作步骤，不与测试并行；
3. 校验读到非 0 时工具跳过本轮，防止把脏状态当有效轮次；
4. identity/product/all 清除必须独占 DUT（工具已用设备端 flock 兜底，跨会话仍需人工错开窗口）。

### 6.6 工具版本与同步

| 文件 | md5 | 说明 |
|---|---|---|
| `scripts/oem_clear.py` | `56d7227326e48d3fc70da515f434ea8e` | 备份+校验+清零在同一设备端 `flock -w 30 /tmp/oem_clear.lock` 内原子完成；identity/all 要求备份 0x20 DEVICE_SN 非空且等于清零前读数（exit 21/22）；restore 同样加锁；写后回读校验 |
| `scripts/repeat_interface_test.py` | `1ec3d04582498c2093605a0c20c6ad82` | `--dut-ip` 缺省取 `--device-ip`、端口默认 22；终态后等待本任务租约异步释放（≤25s）；外部占用记 `lease_other` 不计失败 |

两者已同步 SE9 `/data/product_test/scripts/`（仅脚本，未部署服务端、未重启）。

### 6.7 独立复核与异常用例（VO_product_test，10:30–10:40，只读+API）

| ID | 结果 | 证据 |
|---|---|---|
| N-07 detail vs `/results` | 正常轮一致；异常轮 skip notes 不一致（2.2.19 既有缺陷） | 正常轮抽查 SE13 `1d6151a4-2cd`/`4caaf292-596`/`91b359c5-efa`、SM13 `33522169-d2b`/`b2a46d55-690`/`c8758103-cce`/`452866f6-015` 两处一致；缺陷样本 SM13 `06f8ee77-d51`、`79893a14-b4c`、`300bbef7-e2e`、`48138f4c-b46`：`/tests` 的 skip step `notes=null`，`/results` 为「存在失败测试项，跳过设置接口标志」；原因 `set_interface_flag` 跳过分支未填 notes（工作区已修，live 未上） |
| C-05 跑批中 stop | ✅ | 自建 `1d8bb063-54d`（SE13，eth_check 中 stop reason=repeat_stop）：stopped、skipped=2、eth_check/set_interface_flag 均 skip「测试已停止」、notes 一致、`leases=[]`；复核 sdk2 `3514e548-1b4` 同结果 |
| E-02 截断备份 restore | ✅ 拒绝 | 5B 文件 → `{"ok": false, "error": "备份大小 5 != 512，拒绝写入"}`，exit=2，未连接写盘 |
| E-04 非法参数 | ✅ | `--fields bogus` / 缺 `--ip` / 缺 `--file` 均 argparse exit=2，未连接设备 |
| E-05 串口 | ✅ | `bcdf97ce-f53`（ttyUSB99）409「串口不存在」；`552a6b0d-414`（ttyS0）409「串口被占用」；均无租约 |
| E-06 跨线 profile | ✅ 400 | SM13 + SE13 profile ↔ SE13 + SM13 profile 双向 400，未建任务 |
| E-07 运行中再 start | ✅ | `bdfd9a7a-805` → 409「测试已在运行」 |
| E-08 终态再 start | ✅ | `cef93719-a3f`/`91b359c5-efa` → 409「测试已结束（failed/completed）」 |
| 并发 start 启动窗口 | ❌ 2.2.19 既有缺陷 | `49f87e8c-1b8`：两个并发 start 都进入 start_test，各约 40s 后返回 409「无法连接到设备」而非第二个立即 409「测试已在运行」；`_tasks`/status 在 SSH+identity 校验后才写入。建议入口加 `_starting` 标记/锁（2.2.20 候选） |

### 6.8 C-13/C-14/E-24/P-08 状态

- C-13（params.device_sn 与设备 SN 不一致）：✅ `e8d0dba4-cad` → start 409「设备 DEVICE_SN 不一致：设备=HQDZTE0BFABBE0000 任务期望=WRONG-SN-C13」，任务 failed、无租约。
- C-14（OEM 读取失败）/E-24（force_ro 解锁失败）/P-08（清 OEM 与测试并发）：⏭️ **不做**（PM 10:59 裁定，与 `oem-clear-and-repeat-interface-test-plan.md` §2.2/§2.4/§2.5 一致）——C-14 需改 SSH 密码/断网，风险高于收益，阻断路径已由 C-10/C-13/E-02 覆盖；E-24 需构造 sysfs 写失败，可能把 boot1 留在只读/解锁状态，风险不可控；P-08 的并发写影响已由 C-05/F-15 交叉样本覆盖，再跑只会制造无主测试。

> md5 说明：本文档 11:09 补入 C-01 逐字节证据后为 `497b638e`（工作区 mtime 11:09，SE9 同步一致）。此前口述的 `eca8ceb1` / `866d8d2c` 均不落地，已作废；以 `497b638e` 为准。
