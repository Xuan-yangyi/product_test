# SE13 恢复与调试准备（2026-12-26，待用户通知后执行）

## 1. 现状（15:25 实测，板子已重新在线）

| 项 | 值 | 说明 |
|---|---|---|
| 连通性 | `127.0.0.1:18083` SSH 可用，`192.168.1.9` ping 通 | 用户已现场恢复 |
| SDK | SophonSDK(CV84X6) 2.4 / libsophon 0.4.16 | 与固件包一致 |
| OEM | `SN` 空、`DEVICE_SN` 空、`MAC0/MAC1=000000000000`、`DTS_TYPE` 空、`INTERFACE_FLAG=0` | 仍是我 12:25 清空后的状态 |
| 运行 DT | `compatible=linux,dummy-virt`，无 se13v1 设备节点 | 因 OEM DTS 为空，U-Boot 落回默认 DT |
| 内核 MAC | `5a:df:dd:47:be:88`（随机） | 因 OEM MAC 为空 |
| IP | `192.168.1.9/24` | DHCP（随机 MAC 的租约） |
| SD `config.txt` | `ipaddr=192.168.1.9`、`serverip=192.168.1.4` | 正确 |
| ATFT 标记 | 0 | 未置位 |

结论：板子可操作，但身份为空、DT 是默认的；需要先写回 OEM（含 DTS/MAC/SN）再重启，才能进入正常产测流程。

## 2. 目标

1. 给 SE13 写一套可用身份：**SN/MAC 取自 SM13 工单未使用行，DEVICE_SN 取自 SE13 工单**
2. 让板子用 `cv84x6_se13v1_32G` 的设备树正常启动
3. 按用户口径跑 SE13 接口测试：**只清 DEVICE_SN、不刷机**

## 3. 身份数据（已准备）

| 字段 | 值 | 来源 |
|---|---|---|
| SN | `HQDZTM0BFABBG0009` | FLOWVAL1 第一条未领取行 |
| MAC0 | `E0:A5:09:03:12:0A` | 同一行 |
| MAC1 | `E0:A5:09:03:13:0A` | 同一行 |
| DEVICE_SN | `HQDZTE0BFABBF0000` | AATEKHP8 第 0 行 |
| 产品字段 | SE13 / `cv84x6_se13v1_32G` / `0x01` / `S64-A0-A3-10` / CV84X6 / SOPHGO / V1.0 | SE13 产品定义 |

- 已生成 bin：`/data/product_test/data/Firmware/SE13/oem_se13_provision.bin`（512B，md5 `bb35fac7`）
- **注意**：SM13 的 FLOWVAL1 工单里 BG0009 仍是"未领取"，必须先占位，避免 SM13 之后领到同一个 SN。

## 4. 执行步骤（用户通知后按序执行）

### Step 1 — 占位 SM13 工单行（防串号）
在 SE9 的 `results.db` 插入一条 claim，把 FLOWVAL1/BG0009 标记为 `burned`、`task_id='se13-identity'`。这样 SM13 任何新任务都会跳过它，不会和 SE13 撞 SN。

### Step 2 — 写 SE13 OEM
```
python3 scripts/oem_clear.py restore --ip 192.168.1.9 \
  --file /data/product_test/data/Firmware/SE13/oem_se13_provision.bin --yes
```
写入后回读 `/factory/OEMconfig.ini` 校验 SN/DEVICE_SN/MAC/DTS。

### Step 3 — 固定 IP + 防误刷 + 重启
1. 置 ATFT 标记（`boot1 block1 = ATFT`），保证重启不触发自动刷机
2. netplan 把 eth0 改成静态 `192.168.1.9/24`（避免换 MAC 后 DHCP 换 IP，影响 18083 映射）
3. `reboot`

### Step 4 — 启动后校验
- `/factory/OEMconfig.ini`：SN=`HQDZTM0BFABBG0009`、DEVICE_SN=`HQDZTE0BFABBF0000`、MAC0=`e0a50903120a`、DTS=`cv84x6_se13v1_32G`
- `ip link`：eth0 MAC = `e0:a5:09:03:12:0a`
- `ip addr`：`192.168.1.9`
- live DT：应有 se13v1 对应节点（至少 `sound_*`/`pcie`/`led` 与默认 DT 不同）；若仍是 `dummy-virt`，暂停并报告（说明 boot.itb 与 OEM DTS 不匹配，需要单独分析）
- `INTERFACE_FLAG=0`

### Step 5 — SE13 产测流程（不刷机）
1. **只清 DEVICE_SN**：
   ```
   python3 scripts/oem_clear.py clear --ip 192.168.1.9 --fields device_sn --yes
   ```
   回读确认：SN/MAC0/MAC1/DTS 全部保留，DEVICE_SN 为空。
2. 用平台按工单烧 DEVICE_SN（`oem_service.burn`，SE13 分支只写 DEVICE_SN+产品字段；现在 MAC 有效，不再返回 `mac_missing`）：
   - DEVICE_SN：`HQDZTE0BFABBF0000`
3. 起接口测试任务：`test_code=AATEKHP8`、`wo_no=HQSN20261226001-ZB`、工位 1（192.168.1.9）、`profile=SE13 S64-A0-A3-10`、`test_type=se13_interface_test`、`max_cycles=1`
4. 观察：取号 → DEVICE_SN 校验 → 测试步骤 → 结果/回填；不触发刷机

### Step 6 — 记录
- 任务/测试 ID、步骤结果、板端 OEM、号池状态、IDH 回填，写入 `docs/sm13-test-plan-20261226.md` 的"执行结果"或独立 SE13 记录。

## 5. 风险与回退

- 原始 OEM 备份：`backups/oem/SE13_192.168.1.9_20261226-120030.bin`（md5 `d179a1eb`），也在 `Firmware/SE13/oem_restore.bin`
- Step 3 若启动失败：串口 UART0 在 `=>` 执行
  `setenv ethaddr 3a:2a:d9:0d:b6:7f; saveenv; cvi_auto_tftp_mark; reset`，或 `tftp oem_restore.bin; cvi_oem_write 0x1002000000 0x200 0`
- 写 OEM/改 netplan 前先确认 `leases=[]`、无活动任务
- 本流程**不刷机**；不会改动 eMMC 用户分区和数据分区

## 6. 待确认

1. 是否按上面 Step 1–6 执行（用户 15:1x 要求"先别开始，等通知"）
2. SE13 的 SN/MAC 用 FLOWVAL1 的 BG0009 这一行是否可以（会占掉该行，SM13 后续跳过）
3. SE13 接口测试是否也只用 AATEKHP8，不做老化
