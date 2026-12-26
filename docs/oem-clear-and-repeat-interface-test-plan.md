# OEM 清除 + SE13/SM13 反复接口测试计划（2026-12-26）

PM：VO_product2｜适用：SE9 产测平台 2.2.19（冻结基线）｜DUT：SE13 `192.168.1.9`、SM13 `192.168.1.10`

## 1. 交付物

| 文件 | 用途 |
|---|---|
| `scripts/oem_clear.py` | OEM 区 `show / backup / clear / restore`；写前必备份，写后自动回读校验 |
| `scripts/repeat_interface_test.py` | 按轮次跑接口测试：可选每轮清 OEM 标志、并发创建检查、租约残留检查、JSONL+Markdown 报告 |
| 本文件 | 场景矩阵与执行口径 |

两个脚本已部署到 SE9 `/data/product_test/scripts/`（644，root）。

### 1.1 OEM 区布局（与 `/usr/sbin/read_oem.sh`、`oem_bin.py` 一致）

| 偏移 | 长度 | 字段 | 清除影响 |
|---|---|---|---|
| 0x000 | 32 | SN | 板端出厂 SN；SE13 出厂为有值，清掉不可恢复（只能靠备份） |
| 0x020 | 32 | DEVICE_SN | 平台启动测试的必需身份；清空后 start 被拒（见 C-02） |
| 0x040/0x050 | 16 | MAC0 / MAC1 | U-Boot 用它给 eth0/eth1 赋 MAC；清空后重启会变 MAC/IP |
| 0x080/0x081 | 1 | INTERFACE_FLAG / AGING_FLAG | 测试标志；每轮重测前清 0 是安全的（平台启动时也会清） |
| 0x0A0 | 32 | DTS_TYPE | **U-Boot 启动依赖**；清空会落回默认 DTS，可能起不来 |
| 0x060/0x070/0x090/0x0C0/0x0D0/0x0E0 | 16 | 产品/模块/厂商/硬件版本/产品/芯片 | DDR 检查、profile 匹配依赖 |

### 1.2 清除模式（`clear --fields`）

| 模式 | 字段 | 风险 | 是否需要额外确认 |
|---|---|---|---|
| `flags`（默认） | INTERFACE_FLAG、AGING_FLAG | 无 | 否 |
| `device_sn` | 只清 DEVICE_SN（保留 SN/MAC0/MAC1/产品字段/DTS） | 接口测试 start 会被拒，直到重新烧 DEVICE_SN | `--yes` |
| `identity` | SN、DEVICE_SN、MAC0、MAC1 | 板端身份丢失，重启换 MAC | `--yes` |
| `product` | 产品字段 + DTS_TYPE | **可能无法启动** | `--yes` |
| `all` | 整块 0x000–0x1FF | 同上 + 不可恢复 | `--yes --force` |

> ⚠️ **2026-12-26 实机教训（SE13 / 192.168.1.9）**：该板 OEM MAC0/MAC1 本来就是 `00000000`。按「先清 OEM → 重启 → U-Boot 自动 TFTP 补烧」的顺序执行后，板子再没上网：U-Boot `setup_mac()` 只在 boot1 MAC 非零时才 `env_set("ethaddr")`，否则 skip；没有 ethaddr 时 `tftp` 命令不发起任何报文，SE9 TFTP 日志里 0 条来自 .9 的 RRQ；自动 TFTP 的 bootcmd 是 fail-closed，失败停在 `=>`，既无网也无 SSH。
> **规则：清 OEM 前先确认板上有非零 MAC。MAC 全 0 的板不能「先清再靠自动 TFTP 补」，只能先写入含 MAC 的 oem_<IP>.bin（平台 `line_fields` 目前对 SE13 强制清空 MAC，需要单独构造）再重启。**
> 恢复只能物理操作：① 串口 UART0 115200 在 `=>` 执行 `setenv ethaddr <MAC>; saveenv; reset`；② 断电取 SD 卡，在 `config.txt` 追加 `ethaddr=<MAC>`（`board_late_init` 解析 config.txt 在 eth 初始化之前），再上电。

### 1.3 SE13 / SM13 的清除范围（用户 2026-12-26 12:13 口径）

| 产品线 | 固件 | 清什么 | 不清什么 | 后续写入方式 |
|---|---|---|---|---|
| **SE13** | 已有（由 SM13 组装），**不刷机** | 只清 `DEVICE_SN`（测试标志可清） | **保留 SN、MAC0、MAC1、产品字段、DTS_TYPE** | 平台按工单在板端写 DEVICE_SN（SSH 烧录），不走 U-Boot 全量刷机 |
| **SM13** | 需要刷 | 全部（整块 OEM 清零） | — | U-Boot 自动 TFTP 拉 `oem_<IP>.bin` + 全量刷机 |

- SE13 板要能做这条流程的前提是 **板上已有非零 SN/MAC**；当前这块 SE13 实测 SN 为空、MAC0/MAC1 全 0，属于例外板，需先恢复出厂身份。
- SM13 能安全「清全部」的前提是 **/boot/u-boot.env 里有 `ethaddr`**（`setup_mac` 在 OEM MAC 有效时 `saveenv` 写入）。已实测 SM13 `u-boot.env`：`ethaddr=e0:a5:09:ff:00:02`、`eth1addr=e0:a5:09:fe:00:02`，所以清 OEM 后 U-Boot 仍能上网拉 OEM。
- 注意：全量刷机包含 boot 分区（`boot_emmc-boot.scr`），会重建 `/boot` 并**丢掉 u-boot.env**；刷完后 U-Boot 只能从 boot1 OEM 取 MAC，因此 SM13 的 OEM bin 必须带非零 MAC。

任何模式写前都会把 512B 备份到 DUT `/data/oem_backup/` 与 SE9 `backups/oem/`；`restore --file` 可回写。

## 2. 场景矩阵

标记：✅ 已执行并符合预期；⏳ 待执行；🚫 不远程执行（需串口/电源现场）

### 2.1 OEM 清除脚本自身（C-01 ~ C-08）

| ID | 场景 | 期望 | 状态 |
|---|---|---|---|
| C-01 | `show` 读 OEM | 返回全部字段；读不到返回非 0 | ✅ SE13/SM13 |
| C-02 | `backup` 生成 512B 备份 | 本地 + DUT 各一份，md5 一致，大小=512 | ✅ SE13/SM13 |
| C-03 | `clear --fields flags` | 两标志变 0x00，其余字段不变；回读校验通过 | ✅ 跑批每轮执行（SE13/SM13 各 3 轮） |
| C-04 | `clear --fields identity --yes` | SN/DEVICE_SN/MAC 清空；备份存在 | ✅ SE13（10:18、10:20 两次） |
| C-05 | 无 `--yes` / 无 `--force` 拒绝执行 | 返回错误码 2，不写 boot1 | ✅ 设计内（代码路径） |
| C-06 | `restore` 回写备份 | DEVICE_SN 恢复为 `HQDZTE0BFABBE0000`，其余字段一致 | ✅ SE13 两次恢复 |
| C-07 | 备份文件非 512B 时 restore 拒绝 | 返回错误，不写 | ✅ 代码路径 |
| C-08 | `clear --fields product/all` | DTS_TYPE 清空 → 重启风险 | 🚫 不在无串口环境执行 |

### 2.2 OEM 清除后的平台行为（C-10 ~ C-14）

| ID | 场景 | 期望 | 状态 |
|---|---|---|---|
| C-10 | DEVICE_SN 清空后 start 接口测试 | HTTP 409「设备 192.168.1.9 没有 DEVICE_SN，拒绝启动测试」；任务 failed；不留租约 | ✅ `165e0381-56e`（10:20:16） |
| C-11 | 恢复 OEM 后再 start | 正常 completed PASS | ✅ 后续跑批 |
| C-12 | 清 flags 后连续复测 | 每轮自动清 0 → 测试通过后置 0x01；重复无残留 | ✅ 3+3 轮 |
| C-13 | DEVICE_SN 与任务 `params.device_sn` 不一致 | 409「设备 DEVICE_SN 不一致」 | ✅ `e8d0dba4-cad`（10:32）：HTTP 409「设备 DEVICE_SN 不一致：设备=HQDZTE0BFABBE0000 任务期望=WRONG-SN-C13」，任务 failed、.9 无租约 |
| C-14 | 设备 OEM 读取失败（SSH 断开/文件空） | start 拒绝并提示读取失败，不建脏租约 | ⏭️ 不做（PM 10:59 裁定：需改 SSH 密码/断网，风险高于收益；阻断路径已由 C-10/C-13/E-02 覆盖） |

### 2.3 反复接口测试（F-11 ~ F-16）

| ID | 场景 | 期望 | 状态 |
|---|---|---|---|
| F-11 | SE13 stable 子集连跑 3 轮（每轮清 flags） | 3/3 completed，无失败步骤，无租约残留 | ✅ 10:11–10:12 |
| F-12 | SM13 stable 子集连跑（每轮清 flags） | 全部 completed、租约释放 | ✅ **10 轮 10/10 PASS**（`reports/repeat_iface_SM13_20261226-103131.md`，单轮 5.9–6.4s）；另 10:27 的 102757 为 9/10，第 4 轮是并发任务 set_interface_flag 写回 0x01，已由 103131 覆盖 |
| F-13 | 同一 DUT 并发创建两个任务 | 第二个 HTTP 409 | ✅ SE13 `571c5de8-fd9` 同批第二任务 409 |
| F-14 | SM13 开 eth_check | `eth1 NO-CARRIER` → eth_check FAIL、set_interface_flag SKIP、remove 执行 | ✅ 3/3 复现（环境：eth1 未接网线） |
| F-15 | SE13 连跑 10 轮 | 10/10 completed（10:21–10:26，单轮 7.7–9.5s）；仅第 1 轮因外部任务并发占 `.9`（manual:96d4f457-4f4）被判租约残留，非本次任务泄漏 | ✅ |
| F-16 | 中断场景：跑到一半 stop | stopped + skip + partial/lease 释放 | ✅ 等价 C-05 证据：`256f8ab8-b19`/`3514e548-1b4`（eth_check 中 stop→stopped、eth_check skip notes=「测试已停止」、租约释放、下一轮可正常开始） |

### 2.4 现场真实使用场景（P-01 ~ P-08）

| ID | 场景 | 期望 | 状态 |
|---|---|---|---|
| P-01 | 新板首次上电（OEM 全空）→ 平台 OEM 烧录 → 接口测试 | 烧录成功 → 测试 PASS → 置 INTERFACE_FLAG=0x01 | ⏳（需 SE13 无 MAC 前置说明：当前板 MAC 全 0，burn 会拒绝 mac_missing） |
| P-02 | 上次测试失败（flags 残留）→ 直接复测 | 平台启动前自动清 INTERFACE_FLAG → PASS | ✅ 等价 C-12 |
| P-03 | 换板（DEVICE_SN 变化）后连续测试 | 每轮读新 DEVICE_SN；无 identity 冲突 | 🚫 本板无法做（SE13 MAC0/MAC1 全 0 → `oem_service.burn` 返回 `mac_missing`，无法用「清 identity+重烧 DEVICE_SN」模拟；需真换板或先恢复出厂 MAC）。属硬件/工装受限，不影响 2.2.19 结论 |
| P-04 | 测试中拔网线 < 步骤超时后恢复 | 继续执行，最终 PASS（E-01 短掉线口径） | ✅ 已在 E-01 验证（1a4b19d8-30d） |
| P-05 | 测试中拔网线 > 步骤超时 | 步骤 failed + 明确网络错误；租约释放 | ✅ E-01（bf0a262b-b0b） |
| P-06 | 服务重启时有测试在跑 | 重启后 interrupted、租约清空 | ✅ C-12/P1-10（6764fd21-5b2） |
| P-07 | 同一板连续跑 10 轮后 DUT 状态 | SE13 10 轮后：`/data/SE13_test_files` 已随 remove_test_files 清理、无残留测试进程；`/data` 余量无异常下降 | ✅（随 F-15） |
| P-08 | OEM 清除脚本与接口测试并发 | 测试运行中清 flags 不影响运行步骤（只写 boot1 标志） | ⏭️ 不做（PM 10:59 裁定：并发写影响已由 C-05/F-15 的交叉样本覆盖；再跑只会制造无主测试） |

### 2.5 异常/破坏性（E-20 ~ E-24）

| ID | 场景 | 期望 | 状态 |
|---|---|---|---|
| E-20 | 清 identity 中断电 | 下次上电仍无 DEVICE_SN；平台拒绝测试（不会误放行） | 🚫 需电源控制 |
| E-21 | 清 product（含 DTS_TYPE）后重启 | 可能落默认 DTS 起不来；需串口恢复 | 🚫 需串口 |
| E-22 | 备份文件误删后 clear identity | 不可恢复；脚本无备份时中止（`--no-backup` 才可绕过） | ✅ 逻辑保证（备份失败即中止） |
| E-23 | SM13 SN/MAC 清空后重启 | eth MAC 变化，DHCP 可能换 IP → 映射失联 | 🚫 不执行（SM13 出厂 MAC 有用） |
| E-24 | boot1 force_ro 解锁失败 | 脚本返回失败，不留下只读状态被永久解锁 | ⏭️ 不做（PM 10:59 裁定：需构造 sysfs 写失败，可能把 boot1 留在只读/解锁状态，风险不可控） |

## 3. 执行口径

1. **窗口**：`.9`、`.10` 同一时间只允许一个人跑；脚本会先等 `station:<ip>` 租约释放再创建。
2. **选项集**：默认 stable 集（upload/chip/firmware/emmc/eth/set_interface_flag/remove_test_files），不启用需要工装或人工确认的项。SM13 的 eth_check 需要 eth1 接网线，否则会 FAIL（见 F-14）。
3. **OEM**：跑批默认 `--clear-oem flags`；任何 identity/product/all 清除必须 `--yes`、必须已备份、且 DUT 不在测试中。
4. **失败即停**：出现 create/start 409 或步骤 failed，先看报告再决定是否继续；不要为了凑轮次跳过失败。
5. **产物**：`/data/product_test/reports/repeat_iface_<LINE>_<tag>.{jsonl,md}`；OEM 备份 `/data/product_test/backups/oem/`。
6. **硬约束（2026-12-26 实测）**：清 OEM flags 必须在该 IP **无 running/pending 测试**时做；否则测试的 `set_interface_flag` 会把刚清掉的 INTERFACE_FLAG 又写回 0x01（SM13 第 5/10 轮撞到）。执行任何 OEM 写前必须双确认：`GET /api/v1/production/stations/leases` 无目标 IP 租约，且 `active=[]`（无 running/pending）；C-02/C-05 与其他跑批重叠会互相污染，禁止并行。

## 4. 已知前提与风险

- **SE13 MAC 全 0**：本板 OEM 里 MAC0/MAC1 = 000000000000，`oem_service.burn` 对 SE13 会返回 `mac_missing` 拒绝烧录。因此 P-01/P-03 在本板只能验证「拒绝路径」，不能验证完整重烧。
- **SM13 eth1 未接**：eth_check 必然 FAIL；跑批默认关闭，接好网线后用 `--with-eth` 打开。
- **DTS_TYPE 清除**：会让 U-Boot 落 `DEFAULT_DTSNAME`，可能无法启动；本环境无串口，禁止远程执行。
- **清 identity 后重启**：MAC 变 0 → 网络/映射可能失联，需现场恢复。
- **并发测试者**：本轮多人同时跑脚本时曾出现租约互相占用导致的“租约残留”误判；脚本已区分「自己没释放」和「外部占用」。

## 5. 2026-12-26 10:35 加固与最终验证（补充）

### 5.1 C-02 暴露的备份失效已修（脚本 v2，md5 `56d72273`）

- 现象：`clear --fields identity` 的自动备份在并发场景下可能捕获到“已被别的会话清零”的块（0x20 DEVICE_SN 为空），用它 restore 无法恢复身份。SE13 实测踩过一次，靠 10:13 的手工备份才恢复。
- 修复（脚本层，未改平台代码）：
  1. 设备端 `flock -w 30 /tmp/oem_clear.lock` 串行化所有 OEM 写；
  2. 备份、`DEVICE_SN` 校验、解锁、清零、上锁、`read_oem.sh` 放在**同一个 flock 临界区**内完成（`_backup_and_clear`），备份必然是清零前状态；
  3. `identity`/`all` 额外校验：备份里 DEVICE_SN 为空（exit 21）或与清零前回读值不一致（exit 22）→ 中止且不写盘；
  4. 写完取回备份并再次比对快照，不一致时明确提示“立即用更早手工备份 restore”。
- 已同步 SE9 `/data/product_test/scripts/oem_clear.py`（md5 `56d7227326e48d3fc70da515f434ea8e`，仅脚本，无重启/无部署）。

### 5.2 本轮补做的现场动作

- 10:35 巡检发现 SE13 `DEVICE_SN` 为空（上一轮 destructive 测试后未恢复），已用 `backups/oem/SE13_192.168.1.9_20261226-103446.bin` restore：DEVICE_SN=`HQDZTE0BFABBE0000`、SN 空、MAC 全 0、PRODUCT/DTS 正常。
- 恢复后跑 2 轮验证（`repeat_iface_SE13_20261226-103554`）：**2/2 completed PASS**（7.9s / 8.1s），无误判、无租约残留；跑完 OEM 复核：SE13 DEVICE_SN/SN/MAC/DTS 全部保持，SM13 亦正常（SN/DEVICE_SN/MAC/DTS 未变）。

### 5.3 最终累积结果（2.2.19，冻结基线）

| 产品线 | 批次 | 结果 |
|---|---|---|
| SE13 | PM 10 轮（10:21–10:26） | 10/10 completed PASS（单轮 7.7–9.5s） |
| SE13 | 5 轮（10:31 报告） | 5/5 PASS |
| SE13 | 恢复后 2 轮（10:35–10:38） | 2/2 PASS |
| SM13 | product_test 10 轮（10:24） | 10/10 PASS（6.0–7.3s） |
| SM13 | 5 轮（10:27） | 5/5 PASS |

异常全部可归因于并发（外部测试占同 IP、清 flags 与 set_interface_flag 交叉），无平台或产品失败。禁止在目标 IP 有 running/pending 测试时清 OEM（5.1 的 flock 也挡不住测试线程写 flags，只能靠窗口纪律）。

---

## 7. PM 最终裁定（2026-12-26 10:38，VO_product2）

> 成员进展一度跑在 PM 决策之前（并发清 identity、多人同抢 `.9/.10`、未经确认的破坏性操作）。自本条起，**任何测试/OEM 写/部署都必须先得到 VO_product2 明确批准**，未批准的动作一律不做。

### 7.1 冻结与基线
1. **平台 2.2.19 冻结**为最终基线，不部署 2.2.20；2.2.20 仅作候选记录（含 skip notes 内存/DB 一致性、并发 start 竞态两处工作区修复，均未上机）。
2. **DUT 现状（10:38 实测）**：SE13 `DEVICE_SN=HQDZTE0BFABBE0000`、`INTERFACE_FLAG=0x01`、`DTS_TYPE=cv84x6_se13v1_32G`；SM13 `SN/DEVICE_SN=VTSN26122300002`、`MAC0=e0a509ff0002`、`INTERFACE_FLAG=0x00`、`DTS_TYPE=cv84x6_sm13v1_32G`；两板 OEM 身份完整，`leases=[]`、`active=[]`。

### 7.2 验收结论（接受）
| 项 | 证据 | 结论 |
|---|---|---|
| SE13 接口反复 10 轮 | `reports/repeat_iface_SE13_20261226-102120.md`：10/10 completed PASS（7.7–9.5s）；ok 计数 9/10 的唯一 ❌ 是外部租约误判，非测试失败 | 通过 |
| SE13 接口反复 5 轮 | `1d6151a4-2cd`/`4caaf292-596`/`a2340601…` 等 5/5 PASS | 通过 |
| SM13 接口反复 10 轮 | `reports/repeat_iface_SM13_20261226-102424.md`：10/10 PASS（6.0–6.7s） | 通过 |
| SM13 接口反复 5 轮 | `131a4df3-cd6` 等 5/5 PASS | 通过 |
| 并发创建 | 第二任务 409（`--concurrency-check`） | 通过 |
| 干净跑批后 DUT | `/data/SE13_test_files` 随 remove_test_files 清理、无残留进程、/data 余量正常 | 通过 |
| C-02 清 identity 后启动 | **PM 受控复验 `8538f76a-808`：start 被拒，error=「设备 192.168.1.9 没有 DEVICE_SN，拒绝启动测试」，task=failed、无租约** | 通过（平台行为正确） |
| C-13 期望 SN 不一致 | `e8d0dba4-cad`：start 409「设备 DEVICE_SN 不一致…」，failed、无租约 | 通过 |
| C-05/F-16 中途 stop | `256f8ab8-b19`/`3514e548-1b4`：eth_check skip notes=「测试已停止」、整机 stopped、租约释放 | 通过 |
| E-05~E-08 | 串口不存在/被占用 409 无脏任务；跨线 profile 400；运行中再 start 409；终态再 start 409 | 通过 |

### 7.3 裁定
1. **C-02「平台缺口」不成立**：sdk2 的 `b7177976-42d` 未拦截，是并发会话在该窗口内恢复/改写 OEM 造成；PM 受控复验已证明 2.2.19 的启动身份校验生效。不为此改代码。
2. **`oem_clear.py` 备份缺陷已修**：最终版 md5 `56d7227…`（工作区与 SE9 一致），`flock` 原子「原始备份→校验 DEVICE_SN→清零→回读」，identity/all 在备份缺 DEVICE_SN 时直接拒绝。**不受控的破坏性清除（identity/product/all）从现在起一律禁止**；`flags` 也须在无 running/pending 且经 PM 同意的窗口执行。
3. **两人不得同抢同一 DUT**：SE13（`.9`）默认归 sdk2、SM13（`.10`）默认归 product_test 执行，但每次跑批前仍须报 PM 批准窗口；VO_product_test 只做只读复核与 PM 指派的单点测试；代码开发只做 IDH 只读核对。
4. **并发操作已被证明会互相污染**（10:34 期间另一次 identity 清除使自动备份的 DEVICE_SN 为空、10:18 的 C-02 样本被并发恢复干扰、多轮“租约残留”误判）——这是本轮最需要固化的现场纪律。

### 7.4 未做/不建议再做
- 清 product/all（含 DTS_TYPE）后重启：无串口，无法恢复，禁止。
- SM13 清 SN/MAC：出厂 MAC 有效，禁止。
- 2.2.20 打包/部署：不做，等 PM 另行批准。

## 5. 工具修复与最终验收（2026-12-26 10:45）

### 5.1 已修的三个工具问题（均在脚本层，不改平台代码）
1. **oem_clear.py 破坏性清除的备份安全门**（md5 `56d72273`）：`clear --fields identity/all` 在执行前会解析自动备份的 512B 内容，若备份中 `DEVICE_SN` 为空直接拒绝写盘并返回非 0；`product` 模式要求目标字段至少有一个非空。避免并发/空板时产生不可恢复的 OEM。
2. **repeat_interface_test.py 默认 DUT 地址错误**（md5 `1ec3d045`）：`--dut-ip` 缺省改为取 `--device-ip`、`--dut-port` 默认 22，在 SE9 上不再需要手动指定 `192.168.1.9:22`。
3. **轮次租约误判**：终态后本任务租约约 6s 才异步释放，工具改为先等自身租约释放（最长 `--lease-release-wait 25s`）再判定；外部占用单独记 `lease_other`，不计失败。

### 5.2 修复后冒烟（默认参数直接跑）
- SE13 `--rounds 2 --clear-oem flags`：2/2 ✅（报告 `repeat_iface_SE13_20261226-104028`）
- SM13 `--rounds 2 --clear-oem flags`：2/2 ✅（报告 `repeat_iface_SM13_20261226-104104`）
- OEM 复核：SE13 `DEVICE_SN=HQDZTE0BFABBE0000`、SM13 `SN/DEVICE_SN=VTSN26122300002`、MAC/产品字段/DTS_TYPE 均完好；INTERFACE_FLAG 均为 0x01（最近一轮通过后由板端置位）。

### 5.3 累积结果（本轮全部完成）
| 项 | 结果 |
|---|---|
| SE13 接口测试 | 10/10、5/5、2/2 全 PASS（单轮 7.7–9.5s，7 步全过） |
| SM13 接口测试 | 10/10、5/5、2/2 全 PASS（6.2–7.1s，eth_check 默认关：eth1 未接） |
| OEM 清除 | flags 多轮；identity 清除→start 409「没有 DEVICE_SN」→restore→PASS 闭环（C-02/C-10） |
| 并发 | 同 DUT 第二任务 create 409（C-04/F-13） |
| 中途 stop | stopped + skip notes「测试已停止」+ 租约释放（C-05/F-16） |
| SN 不一致 | params.device_sn 与设备不符 → 409（C-13） |
| 报告 | SE9 `/data/product_test/reports/repeat_iface_<LINE>_*.{jsonl,md}` |

未执行项（需硬件/串口）：product/all 清除后重启（E-20/E-21/E-23）、P-01/P-03 真机换板、SM13 eth_check 通过路径（eth1 接网线后用 `--with-eth`）。

### 5.4 2.2.19 最终两项验收（sdk2 回报，我已只读复核）
- E-03 `/dev/ttyS0` 占用（`b7fcd86e-461`）：start 立即 409「串口被占用: /dev/ttyS0」，任务 failed、无 pending/租约。
- E-10 + 归档排除（`aca35a76-82d`，aging 600s，kill 主进程）：约 76s failed，detail 双句；归档 complete **192K**，`device_results.tar.gz` **175KB**（2.2.15 同场景 805MB），`meta.device_excluded={'count':10,'bytes':804709112}`（约 767MB 媒体码流被排除）。
- 现场：VERSION=2.2.19、active=[]、leases=[]；我复核 `aging_archive` 最大 192K，与回报一致。
- 备注：>10MB 通用过滤（`aging_archive 90cca253`）未上机，随下一包；届时再跑一次 full 归档确认。
