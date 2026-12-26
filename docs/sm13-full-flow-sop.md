# SM13 全流程测试执行手册（SOP）

版本：v1（2026-12-26 15:4x）
适用：SM13 单板（`192.168.1.10`，工位 2），平台 SE9 `2.2.19-hf2`
用途：给其他 agent 照着手动执行，不依赖上下文记忆。

---

## 0. 一分钟速览

| 模式 | 适用 | 关键动作 | 耗时 |
|---|---|---|---|
| **A 真实刷机** | 换新板、验证刷机/OEM 段 | 清 OEM → 清 ATFT → 重启 → **1 秒内建任务** | ~3.5 min |
| **B 快速流程** | 只验证平台逻辑 | 清 OEM → SSH 写 OEM → 建任务 | ~1 min |

**铁律**：
1. 清全部 OEM 前，确认板上有有效 MAC；MAC 全 0 的板清完会困在 U-Boot（无 ethaddr，TFTP 不发起）。
2. 模式 A 的时序：**OEM bin + TFTP 必须在 U-Boot 取 OEM 之前就绪**，所以任务是"重启后 1 秒内"创建，不是之后。
3. 任何会重启板的操作前，先确认 `leases=[]`、无活动任务。

---

## 1. 访问方式

从**有反向隧道的机器**（本机 `10.80.40.57`，即 `martin.xuan`）执行：

```bash
export SSHPASS=linaro
# SE9（产测平台）
sshpass -e ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 18024 linaro@127.0.0.1
# SM13（DUT）
sshpass -e ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 18020 linaro@127.0.0.1
# SE13（另一块板）
sshpass -e ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 18083 linaro@127.0.0.1
```

- 平台 API 只在 SE9 设备内可用：`http://127.0.0.1:8099`
- SE9 上没有 `sshpass`；**板端 SSH 必须从隧道机器发起**，或用 SE9 上的 python 脚本（`oem_clear.py` 内部用 paramiko）
- 设备密码统一 `linaro`；sudo 密码同为 `linaro`

关键路径（SE9）：
- 平台代码：`/data/product_test`
- 工单/结果库：`/data/product_test/data/results.db`
- OEM 备份：`/data/product_test/backups/oem/`
- TFTP 根：`/data/product_test/data/Firmware/SM13/`（按产品线切换）
- 日志：`/data/product_test/log/`（`syslog_<test_id>.log`、`manual_release.log`）

---

## 2. 关键概念

### 2.1 号池 claim（`interface_loop_sn_claims`）
| 状态 | 含义 | 会被新任务复用吗 |
|---|---|---|
| `in_progress` | 已领取、未确认烧录 | 否（不同 task） |
| `burned` | OEM 回读确认已烧入 | 否 |
| `passed` | 测试通过 | 否 |
| `failed` | 测试失败 | 否 |
| `defective` | 人工标不良 | 否 |
| （行不存在） | free | 会（按 seq 顺序取第一条） |

- `stop` 时只有"能证明未烧录"才删行释放；`delete` 保留 passed/burned/failed，只删 oem_failed 类。
- 人工释放 API：`POST /api/v1/interface/loop/tasks/{id}/release-claim`（需 `confirm=true` + `reason`），**删除行 → SN 回到 free → 下次领回同一条**。

### 2.2 租约（station lease）
- `station:<ip>`：同工位独占；任务停止/完成后释放。
- `tftp:<root>`：同产品线共享；刷机期间持有。
- 查询：`GET /api/v1/production/stations/leases`

### 2.3 两个标志位
- `ATFT`（boot1 block1）：U-Boot 自动 TFTP 的"已完成"标记。**置位=跳过自动刷机**；清 0=下次重启会尝试刷机。
- `INTERFACE_FLAG`（OEM 0x80）：测试通过后由 `set_interface_flag` 置 `0x01`；任务启动前会清 0。

---

## 3. 模式 A：真实刷机全流程（逐步）

### A1 预检（只读）

```bash
export SSHPASS=linaro
sshpass -e ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 18024 linaro@127.0.0.1 '
  echo "== health =="; curl -s http://127.0.0.1:8099/api/health
  echo; echo "== stations =="; curl -s http://127.0.0.1:8099/api/v1/production/stations
  echo; echo "== leases =="; curl -s http://127.0.0.1:8099/api/v1/production/stations/leases
  echo; echo "== tftp =="; curl -s http://127.0.0.1:8099/api/v1/production/tftp/status | head -c 200
'
sshpass -e ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 18020 linaro@127.0.0.1 '
  echo "== oem =="; grep -E "^(SN|DEVICE_SN|MAC0|MAC1|DTS_TYPE|INTERFACE_FLAG)" /factory/OEMconfig.ini
  echo "== sd =="; grep -E "ipaddr|serverip" /mnt/sd/config.txt
  echo "== ip/mac =="; ip -4 addr show eth0 | grep inet; ip link show eth0 | grep ether
  echo "== marker =="; echo linaro | sudo -S -p "" dd if=/dev/mmcblk0boot1 bs=512 skip=1 count=1 2>/dev/null | xxd -l 8
'
```

通过条件：`health=ok`；工位 2 = `192.168.1.10`；`leases=[]`；SD `ipaddr=192.168.1.10`、`serverip=192.168.1.4`；TFTP 运行。

### A2 生成 OEM bin（不碰设备）

```bash
sshpass -e ssh -p 18024 linaro@127.0.0.1 '
  cd /data/product_test && python3 scripts/build_oem_bin.py \
    --test-code FLOWVAL1 --wo-no HQSN20261226003-ZB \
    --line SM13 --station-ip 192.168.1.10 --out /tmp/oem_sm13.bin
'
```

预期输出含 `TARGET`（本次会领到的 SN）、`WROTE /tmp/oem_sm13.bin 512`、`PARSE`（SN/MAC/DTS）。
记下 `TARGET.device_sn`——建任务后应领到同一个。

### A3 清全部 OEM（破坏性，先备份）

```bash
sshpass -e ssh -p 18024 linaro@127.0.0.1 '
  cd /data/product_test && python3 scripts/oem_clear.py clear \
    --ip 192.168.1.10 --line SM13 --fields all --yes --force
'
```

预期 `"ok": true`、`"verify": {"ok": true}`；板端 `SN/DEVICE_SN/MAC/DTS` 全空。

### A4 清 ATFT 标记

```bash
sshpass -e ssh -p 18020 linaro@127.0.0.1 '
  echo linaro | sudo -S -p "" sh -c "
    echo 0 > /sys/block/mmcblk0boot1/force_ro
    dd if=/dev/zero of=/dev/mmcblk0boot1 bs=512 seek=1 count=1 conv=notrunc 2>/dev/null
    sync; echo 1 > /sys/block/mmcblk0boot1/force_ro"
  echo linaro | sudo -S -p "" dd if=/dev/mmcblk0boot1 bs=512 skip=1 count=1 2>/dev/null | xxd -l 8
'
```

预期最后一行全 0。

### A5 重启 + 1 秒内建任务（关键时序）

```bash
export SSHPASS=linaro
# 1) 后台发重启（命令返回后 SSH 会断）
( sshpass -e ssh -o ConnectTimeout=4 -o StrictHostKeyChecking=no -p 18020 linaro@127.0.0.1 \
    'echo linaro | sudo -S -p "" sh -c "sync; sleep 1; reboot"' >/dev/null 2>&1 & )
sleep 1
# 2) 立刻建任务（只有一个工位任务，会自动替换旧任务）
sshpass -e ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 18024 linaro@127.0.0.1 '
  curl -s -m 40 -X POST http://127.0.0.1:8099/api/v1/interface/loop/tasks/batch \
    -H "Content-Type: application/json" \
    -d "{\"station_nos\":[2],\"test_code\":\"FLOWVAL1\",\"wo_no\":\"HQSN20261226003-ZB\",\
\"profile\":\"SM13 S64-N3-83-10\",\"test_type\":\"sm13_interface_test\",\
\"product_model\":\"SM13\",\"max_cycles\":1}"
'
```

预期返回 `{"items":[{"id":"...","status":"running","current_device_sn":"HQDZTM0BFABBG00xx"}]}`，且 SN 与 A2 的 `TARGET` 一致。

### A6 监控（每 9–15 秒一次）

```bash
sshpass -e ssh -p 18024 linaro@127.0.0.1 '
  curl -s http://127.0.0.1:8099/api/v1/interface/loop/tasks/<TASK_ID> | python3 -c "
import sys,json;t=json.load(sys.stdin);t=t.get(\"data\") or t
print(t.get(\"status\"),t.get(\"current_step\"),t.get(\"total_pass\"),t.get(\"total_fail\"))"
  curl -s http://127.0.0.1:8099/api/v1/production/tftp/status | python3 -c "
import sys,json;d=json.load(sys.stdin);ts=d.get(\"transfers\") or []
print(\"xfer\",len(ts), ts[-1].get(\"file\") if ts else \"-\")"
'
```

正常轨迹：`writing_oem → oem_fetched → waiting_ssh → 测试步骤 → stopped/done`；
期间 TFTP 会出现 `//recovery.1-of-1.gz`、`//rootfs.N-of-41.gz`、`//rootfs_rw.N-of-10.gz` 传输。

### A7 验证（四件套）

1. **任务/测试**
```bash
sshpass -e ssh -p 18024 linaro@127.0.0.1 '
  curl -s http://127.0.0.1:8099/api/v1/interface/loop/tasks/<TASK_ID>
  curl -s http://127.0.0.1:8099/api/v1/tests/<TEST_ID>
'
```
预期 14 pass / 0 fail / 1 skip（HDMI 相机无人值守跳过），`status=completed`。

2. **板端**
```bash
sshpass -e ssh -p 18020 linaro@127.0.0.1 '
  grep -E "^(SN|DEVICE_SN|MAC0|MAC1|DTS_TYPE|INTERFACE_FLAG)" /factory/OEMconfig.ini
  ip -4 addr show eth0 | grep inet
  echo linaro | sudo -S -p "" dd if=/dev/mmcblk0boot1 bs=512 skip=1 count=1 2>/dev/null | xxd -l 8
'
```
预期：SN=DEVICE_SN=工单 SN；MAC=工单 MAC；DTS=`cv84x6_sm13v1_32G`；`INTERFACE_FLAG=0x01`；ATFT 已置位。

3. **号池**
```bash
sshpass -e ssh -p 18024 linaro@127.0.0.1 "python3 - <<'EOF'
import sqlite3
con=sqlite3.connect('/data/product_test/data/results.db'); con.row_factory=sqlite3.Row
print([(r['device_sn'],r['status']) for r in con.execute(
 'select device_sn,status from interface_loop_sn_claims where test_code=?',('FLOWVAL1',))])
EOF"
```
预期该 SN = `passed`。

4. **租约**：`GET /api/v1/production/stations/leases` → `{"leases":[],"count":0}`

### A8 收尾

- 刷机后 rootfs 的 netplan 会回默认 DHCP，可能换 IP；如影响映射，重新设静态 `.10`：
```bash
sshpass -e ssh -p 18020 linaro@127.0.0.1 'echo linaro | sudo -S -p "" tee /etc/netplan/01-netcfg.yaml >/dev/null <<EOF
network:
  version: 2
  renderer: networkd
  ethernets:
    eth0: {dhcp4: no, addresses: [192.168.1.10/24], routes: [{to: default, via: 192.168.1.1}], optional: yes}
    eth1: {dhcp4: no, addresses: [192.168.150.1/24], optional: yes}
    usb0: {dhcp4: yes, optional: yes}
EOF
chmod 600 /etc/netplan/01-netcfg.yaml; netplan apply'
```
- 把 ATFT 置回（防误刷）：`printf ATFT | dd of=/dev/mmcblk0boot1 bs=512 seek=1 count=1 conv=notrunc`（先解 force_ro）。
- 记录证据（见 §6）。

---

## 4. 模式 B：快速流程（不刷机）

```bash
export SSHPASS=linaro
# 1) 生成 OEM
sshpass -e ssh -p 18024 linaro@127.0.0.1 'cd /data/product_test && python3 scripts/build_oem_bin.py \
  --test-code FLOWVAL1 --wo-no HQSN20261226003-ZB --line SM13 --station-ip 192.168.1.10 --out /tmp/oem_sm13.bin'
# 2) 清 OEM（可选；若板端已有同一 SN 可跳过）
sshpass -e ssh -p 18024 linaro@127.0.0.1 'cd /data/product_test && python3 scripts/oem_clear.py clear \
  --ip 192.168.1.10 --line SM13 --fields all --yes --force'
# 3) 写 OEM（等价于 U-Boot 合并后的结果）
sshpass -e ssh -p 18024 linaro@127.0.0.1 'cd /data/product_test && python3 scripts/oem_clear.py restore \
  --ip 192.168.1.10 --file /tmp/oem_sm13.bin --yes'
# 4) 建任务（同上 A5 第 2 步，无需重启）
```

注意：快速流程板端 MAC 不会立即变（内核还在用旧 MAC），但 `/factory/OEMconfig.ini` 已是新值，
`_verify_oem` 读 ini，所以任务能通过；**重启后** 内核 MAC 才会切到新值。

---

## 5. 监控与判据

| 阶段 | 正常 | 异常处理 |
|---|---|---|
| 建任务 | `running`，`current_device_sn` = 预期 SN | 409/400 → 看 message；SN 不一致 → 不要重试，先查 claim |
| `writing_oem` | 日志"已生成 OEM" | 失败 → 查 `Firmware/SM13` 写权限/磁盘 |
| `oem_fetched` | TFTP 事件 `transfer_done` | 无事件 → U-Boot 未进流程（见 §7.1） |
| `waiting_ssh` | 2–5 分钟内变 `device_ready` | 超 300s → 任务 paused；查 IP/网线 |
| 测试 | 步骤逐个 pass | 失败集合固定 = 夹具问题 |
| 结束 | `stopped/done`、`pass=1` | `failed` → 看测试详情 |

---

## 6. 证据采集（每次执行必须留）

| 项 | 命令/来源 | 文件 |
|---|---|---|
| 任务快照 | `GET /tasks/{id}` | `docs/test-runs/SM13-<日期>-<用例>.md` |
| 测试详情 | `GET /tests/{id}` | 同上 |
| 板端 OEM/标志/DT | `/factory/OEMconfig.ini`、`/proc/device-tree` | 同上 |
| 号池 | `interface_loop_sn_claims` SQL | 同上 |
| 租约 | `GET /stations/leases` | 同上 |
| TFTP 传输 | `GET /production/tftp/status` 或服务日志 | 同上 |
| IDH 回填 | 工单行状态 / `test_record` 计数 | 同上 |

---

## 7. 常见异常与处理

### 7.1 重启后 TFTP 没有任何请求（板子直接正常启动）
- 检查：ATFT 是否已清 0；SD `config.txt` 是否在（`/mnt/sd/config.txt`）；`serverip` 是否 `192.168.1.4`
- 说明：任务创建太晚（U-Boot 已过取 OEM 阶段）也会这样；重来一次，确保"重启后 1 秒内建任务"
- 若条件全满足仍无请求：U-Boot 侧未进入分支，需要串口看 `config.txt found on SD` 那行

### 7.2 板子失联（无 ping/无 SSH）
- 若 ATFT 已置位：直接重启即可正常启动
- 若 OEM 为空且 ATFT 清 0：可能困在 U-Boot；串口 `=>` 执行
  `setenv ethaddr 3a:2a:d9:0d:b6:7f; saveenv; cvi_auto_tftp_mark; reset`
  或 `tftp 0x1002000000 oem_restore.bin; cvi_oem_write 0x1002000000 0x200 0`

### 7.3 任务 `oem_failed`：DEVICE_SN/MAC 不一致
- 先对账：工单行 vs 板端 ini vs OEM bin
- MAC 带冒号 vs 无冒号已由 hf1 修复；若仍报，检查是否用了旧版本

### 7.4 DDR 容量检查失败
- 看 `syslog_<test_id>.log` 的 `实际 XGB / 期望 YGB`
- 期望值来自 `DTS_TYPE` 的 `_(\d+)G`；不一致说明工单产品型号与板卡不符

### 7.5 刷机后 IP 变了
- rootfs 回默认 DHCP；用 §A8 设回静态，再 `resume` 任务（300s 内）

### 7.6 任务 paused（SN 不丢）
- `POST /tasks/{id}/resume`，会沿用同一 SN 并重写 OEM

---


### 7.7 ATFT 与固件更新（重要）

- ATFT 只控制 **SD 自动 TFTP** 这一条全量刷机路径；它不等于"固件版本锁"。
- 固件更新有三条路，互不影响：
  1. **OTA（推荐，板子在线时）**：把固件包放到板上（如 `/data/ota`），执行包内 `ota_update.sh`；不经过 U-Boot，与 ATFT 无关。
  2. **串口 U-Boot**：在 `=>` 下按 `production_config.uboot.command_sequence` 的 tftp + `cvi_oem_write`/`source` 流程刷。
  3. **SD 自动 TFTP**：必须先清 ATFT，再重启，且 `oem_<IP>.bin` 与固件包都在 TFTP root。
- 清/置/查 ATFT 用工具（已部署 SE9）：
  `python3 scripts/oem_clear.py autotftp --ip 192.168.1.10`（只查）
  `python3 scripts/oem_clear.py autotftp --ip 192.168.1.10 --clear --yes`
  `python3 scripts/oem_clear.py autotftp --ip 192.168.1.10 --set --yes`
- 设计原则：**测试失败不会自动清 ATFT**。否则夹具类失败会让板子每次重启都进全量刷机；是否重刷由人显式决定。


### 7.8 SM13 自动刷机模式（2.2.19-hf7，默认开启）

- 口径：SM13 产测每个任务**都要刷机**，ATFT 不再作为人工前置。
- 平台行为（`interface_loop` + `oem_service.clear_autotftp_marker`）：
  1. 建任务/每轮写 `oem_<IP>.bin` 后，**自动清 ATFT**（boot1 block1）
  2. `_check_device` 遇到 OEM 不匹配时不再立刻 `oem_failed`，而是进入 `waiting_flash` 等重启刷机（最多 300s）
  3. 操作员/脚本重启板子 → U-Boot 拉 OEM + 全量固件 → 启动后校验通过 → 跑测试
  4. 刷机成功后 U-Boot 会重新置位 ATFT；下个任务开始时平台再清
- 关闭方式（只用于纯流程验证、不刷机）：`production_config.json` 设 `uboot.sm13_auto_flash=false`
- 实测（16:31–16:34）：任务 `10ce27806c94`，测试 `eaab32b7-894`；平台自动清标记 → 重启 → 全量刷机 → 启动 `BG0016`/MAC `…1211` → 16 pass / 2 fail（两路 USB-UART 回环未插）


### 7.9 ATFT 字节序（务必注意）

- U-Boot 的 magic 是 u32 `0x41544654`，小端落盘字节为 **`54 46 54 41`（ASCII "TFTA"）**。
- **不要**用 `printf ATFT | dd ...`（写成 `41 54 46 54`，U-Boot 不认，会误进自动刷机流程）。
- 正确置位：`python3 scripts/oem_clear.py autotftp --ip X --set --yes`（已按 TFTA 修正，md5 `7105f68d`）。
- 清除（写 512B 零块）不受字节序影响。

## 8. 号池查询与扩容

```bash
sshpass -e ssh -p 18024 linaro@127.0.0.1 "python3 - <<'EOF'
import sqlite3
con=sqlite3.connect('/data/product_test/data/results.db'); con.row_factory=sqlite3.Row
for code in ('FLOWVAL1','9JP3UBCN','AATEKHP8'):
    rows=list(con.execute('select status,count(*) c from interface_loop_sn_claims where test_code=? group by status',(code,)))
    print(code, {r['status']:r['c'] for r in rows})
EOF"
```

- 待测 = 工单总行数 − 已 claim 行数
- FLOWVAL1 待测 < 20 时，通知「代码开发」扩 200 套（新 MAC 段、同 test_items）

---

## 9. 禁止事项

1. MAC 全 0 的板**不要**清 identity/all 后直接重启（会困在 U-Boot）
2. ATFT 清 0 且 TFTP 没准备好时**不要**重启（fail-closed 停在 `=>`）
3. 有活动任务/租约时不要清 OEM、改 netplan、重启平台
4. 不要修改 `idh_config` 的 test_code/wo_no
5. 不要删备份/日志，除非 PM 批准
6. 刷机后先确认 IP，再动工位配置
7. **9JP3UBCN 是正式工单，禁止使用**；SM13 测试只用 FLOWVAL1（平台黑名单会直接 400）

---

## 10. 版本记录

| 日期 | 变更 |
|---|---|
| 2026-12-26 | v1：基于 SM13 真板 4 轮真实刷机 + 8 轮快速流程总结 |
