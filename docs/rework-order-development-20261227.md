# 返工单（Rework Order）功能开发文档

- 版本：v1.0（2026-12-27）
- 作者：VO_product_test
- 状态：设计冻结，待 P1 开发
- 关联：IDH 返工单 P1（代码开发 `8476f49`）、PM 裁决（2026-12-27 11:12）

---

## 1. 背景

返工板已经烧过 OEM（SN/DEVICE_SN/MAC/产品字段），返工场景与正常生产不同：

1. 一批返工通常来自多张生产单，领取时下发整批 SN 清单；
2. 一批返工的行为一致：整批刷固件或整批不刷；整批保号或整批换号；
3. 允许已 PASS 的 SN 重测；
4. 存在只更换 DEVICE_SN 的需求；
5. 返工结果不能覆盖原生产单的历史与状态。

本功能在现有接口循环/产测平台上增加返工分支，并依赖 IDH 返工单接口。

---

## 2. 目标与非目标

### 2.1 目标

- 用返工单的独立产测码拉取返工批次；
- 按批次策略执行 keep/reburn、flash/no_flash 四种组合；
- 按清单认板，SN0/DEVICE_SN 按产品线区分；
- 结果回填到返工单维度，原生产单只读；
- 全流程可追溯：来源生产单、旧 DEVICE_SN → 新 DEVICE_SN、是否刷机、是否需重贴标签。

### 2.2 非目标（P1 不做）

- 不支持同一批内混用刷/不刷或保号/换号；
- 不支持修改 SN0（出厂 SN）；
- 不自动降级固件；
- 不与生产任务并发占用 TFTP（D-11 仍串行）。

---

## 3. 决策记录

| # | 决策 | 来源 |
|---|---|---|
| D1 | 返工单 = 独立工单 + 独立产测码，一码一单 | PM 11:12 |
| D2 | 返工码无连字符，如 `AATEKHP8RW1` | PM 11:12 |
| D3 | 批次级策略：`identity_policy`(keep/reburn)、`flash_policy`(flash/no_flash) | 用户 12:0x |
| D4 | 允许 passed 重测；failed/stopped/unknown 也允许；in_use/defective 拒绝 | 用户 11:5x |
| D5 | reburn 只改 DEVICE_SN，SN0/MAC 不变 | 用户 12:0x |
| D6 | SE13 标签=DEVICE_SN，reburn 必须重贴；SM13 标签=SN0，不重贴 | 用户 12:0x |
| D7 | SE13 返工清单只给 DEVICE_SN，不含 SN0 | 用户 12:0x |
| D8 | SM13 返工清单给 SN0（模组标签），DEVICE_SN 从板端读 | 用户 12:0x |
| D9 | reburn 默认 Linux 侧改 boot1，失败回退 TFTP 全量刷 | 用户 11:5x |
| D10 | 旧 DEVICE_SN 保留并标“被替换”，不作废 | 代码开发/PM |

---

## 4. 总体架构

```
IDH 返工单（wo_type=rework，独立 test_code）
        │ GET /public/test/{test_code}
        ▼
平台 idh_service.fetch_work_order()
        │ 归一化：order_type/allow_retest/origin_wo_nos/items
        ▼
接口循环任务（station + 批次策略）
        │
        ├─ 认领：按清单逐条（不走顺序领号）
        ├─ 读板端 OEM：sn0/sn1/mac0/mac1
        ├─ 身份：keep（不改） / reburn（写 new_device_sn）
        ├─ 固件：flash（TFTP/flash 路径） / no_flash（直接测试）
        ├─ 测试：19/12 步
        └─ 回填：rework_test_record（device_sn/ref_sn）
```

---

## 5. IDH 接口契约

### 5.1 拉取：`GET /public/test/{test_code}`

```json
{
  "code": 0,
  "data": {
    "order_type": "rework",
    "wo_no": "HQSN20261227001-RW",
    "wo_id": "...",
    "test_code": "AATEKHP8RW1",
    "rework_of_test_code": "AATEKHP8",
    "product_model": "SE13",
    "allow_retest": true,
    "origin_wo_nos": ["HQSN20261226001-ZB", "HQSN20261226002-ZB"],
    "sn_required": false,
    "mac_required": false,
    "inherited_from_wo_no": "HQSN20261226001-ZB",
    "test_items": [ ... ],
    "items": [
      {
        "sn": "",
        "device_sn": "HQDZTE0BFABBF0181",
        "mac0": "e0a509031214",
        "mac1": "e0a509031314",
        "source_wo_no": "HQSN20261226001-ZB",
        "source_wo_id": "...",
        "source_status": "passed",
        "new_device_sn": ""
      }
    ]
  }
}
```

字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| order_type | 是 | `production` / `rework`，旧单缺省 production |
| rework_of_test_code | 可空 | 返工单指向原生产码，用于报表/追溯；旧单无 |
| allow_retest | rework 必填 | true 表示允许已 PASS 重测 |
| ready / reason | 是 | false 时平台不建任务（见 5.4），reason 形如 `rework_sn_not_assigned` |
| origin_wo_nos | rework 必填 | 来源生产单号数组，去重 |
| sn_required | SE13 rework 为 false | device-only 单 |
| items[].sn | SM13 必填 | SM13 为模组标签 SN0 |
| items[].device_sn | SE13 必填 | SE13 为标签 DEVICE_SN |
| items[].source_wo_no | 可空 | 找不到来源时为空 |
| items[].source_status | 可空 | passed/failed/stopped/unknown |
| items[].new_device_sn | reburn 必填 | 新的 DEVICE_SN |

### 5.2 回填：`POST /public/test/{test_code}/sn`

**SM13（有 SN0）**

```json
{
  "test_type": "interface",
  "results": [
    {
      "sn": "HQDZTM0BFABBG0019",
      "device_sn": "HQDZTM0BFABBG0019",
      "ref_sn": "HQDZTM0BFABBG0019",
      "passed": true,
      "result": { "steps": [ ... ] }
    }
  ]
}
```

**SE13（device-only，省略 `sn`）**

```json
{
  "test_type": "interface",
  "results": [
    {
      "device_sn": "HQDZTE0BFABBF0181",
      "ref_sn": "HQDZTE0BFABBF0181",
      "passed": true,
      "result": { "steps": [ ... ] }
    }
  ]
}
```

- SE13 返工单**不带 `sn` 键**（SN0 可能是借用号，带上会触发“SN 已存在”或归属校验失败）；
- `ref_sn`：返工清单里的号（SE13 同 device_sn；SM13 为 SN0）；
- 幂等键：`(rework_wo_id, device_sn, test_type, test_id)`；
- 原生产单 `wo_sn.status` 不修改。

### 5.3 错误约定

| HTTP | 场景 | 平台处理 |
|---|---|---|
| 200 + `deduped=1` | 同一 `test_id` 重发 | 视为成功，记录 deduped（IDH 的正式幂等语义） |
| 400 SN 不属于工单 | 回填 SN 不在清单 | 不重试，标记证据，人工核对 |
| 409 已存在 | 兼容旧幂等实现 | 视为成功 |
| 400 产测未就绪 | readiness 失败 | 任务暂停，提示补齐配置 |
| 5xx | IDH 故障 | outbox/重试，不阻塞测试 |

### 5.4 未下发 SN（ready=false）

返工单尚未下发 SN 时，IDH 返回 HTTP 200 +：

```json
{"ready": false, "reason": "rework_sn_not_assigned",
 "sn_total": 0, "items": [], "sn_list": []}
```

平台处理：**不创建/不启动任务**，把 `reason` 显示到界面并记录；重新拉单后再建任务。

---

## 6. 平台端设计

### 6.1 数据模型

**`interface_loop_tasks` 新增列**

| 列 | 类型 | 说明 |
|---|---|---|
| `order_type` | TEXT | production/rework |
| `identity_policy` | TEXT | keep/reburn（rework） |
| `flash_policy` | TEXT | flash/no_flash（rework） |
| `relabel_required` | INTEGER | SE13 reburn 完成后置 1 |

**本地结果表不变**：返工 run 仍写 `interface_loop_runs`；`device_sn` 存测试时的 DEVICE_SN。

### 6.2 工单拉取与归一化

- `idh_service.fetch_work_order()` 保持不变，只透传新字段；
- `_normalize_order_data()` 增加：
  - `order_type`、`allow_retest`、`origin_wo_nos`、`inherited_from_wo_no`；
  - `items[].new_device_sn`；
- `_canonical_items()`：
  - SE13 rework（`sn_required=false`）按 device-only 处理，`sn_from_device=true`；
  - SM13 rework 按 SN0 处理，`device_sn` 可空，等板端回读。

### 6.3 产测码

- `normalize_test_code` 与 IDH 对齐，放宽为 `^[0-9A-Z]{4,32}$`（去空格/连字符后大写）；
- 生产码仍为 8 位；返工码无连字符，典型 `<原码>RW<n>`（如 `AATEKHP8RW1`，11 位）；
- Web 与 Qt 输入长度同步放宽（建议 maxlength=32，提示“8–12 位常用”）；
- 响应中的 `rework_of_test_code` 可选，用于界面显示与追溯。

### 6.4 认领规则

返工不走 `claim_next_work_order_sn`，新增 `claim_rework_item()`：

```
读板端 OEM → (sn0, sn1)
if line == SE13:  key = sn1（DEVICE_SN）
else:             key = sn0 优先命中清单；否则 sn1
若 key 在 items 中 → claim(test_code, key)
```

```python
def claim_rework_item(test_code: str, wo_no: str, line: str,
                      device_sn: str, sn0: str = "", task_id: str = "",
                      allow_retest: bool = True) -> tuple[bool, str]:
    """返工专用认领：先按产品线解析匹配键，再复用 claim_work_order_sn_value。"""
```

`claim_work_order_sn_value` 增加 `allow_retest: bool = False` 参数，生产路径默认 False，返工路径传 True。

- 同名 SN 已在其他返工单 claim → 拒绝；
- 同单重复领取 → 幂等返回；
- `in_use` / `defective` → 拒绝；
- passed/failed/stopped/unknown → 允许（返工单 allow_retest）。

### 6.5 批次策略

任务创建参数新增：

```json
{
  "identity_policy": "keep",
  "flash_policy": "no_flash"
}
```

- 创建时校验：`reburn` 时每个 item 必须有 `new_device_sn`；
- 批次策略写入任务行，运行期不再逐板判断；
- 版本预检：抽样板端 `bm_version` 与目标版本比对，若 `no_flash` 且版本落后 → 任务告警（不阻塞）。

### 6.6 身份处理

**keep**

- 不写 OEM；
- 读板端 OEM 校验 `device_sn` 在清单；
- 直接进入测试。

**reburn**

- 目标 DEVICE_SN = `items[].new_device_sn`；
- 刷机批次：OEM bin 的 `DEVICE_SN` 填新号，SN0/MAC 留空（U-Boot 保留）；
- 不刷批次：`oem_clear.py set-device-sn` 改 boot1（见 6.8）；
- 写后回读校验；
- SE13 置 `relabel_required=1`，任务消息提示“请重贴标签”。

### 6.7 固件处理

**flash**

- 复用现有 SM13 刷机流程：生成 OEM → 清 ATFT → TFTP root 切到对应产品线 → 重启 → U-Boot 全量刷；
- OEM bin 生成规则（`oem_text.line_fields`）：
  - keep：`SN0/MAC` 空、`DEVICE_SN=板上现号`；
  - reburn：`SN0/MAC` 空、`DEVICE_SN=new_device_sn`；
- 刷机失败停在 U-Boot → 任务停止，人工救板（fail-closed）。

**no_flash**

- 不重启、不起 reboot 驱动、不清 ATFT；
- 直接执行测试步骤；
- 若板上有产测 SD config.txt 且 ATFT 标记缺失，任何重启都会触发刷机——`no_flash` 任务禁止重启。

### 6.8 boot1 写入（reburn + no_flash）

`scripts/oem_clear.py` 新增子命令：

```
python3 scripts/oem_clear.py set-device-sn --ip <IP> --line SE13|SM13 --value <NEW_DEVICE_SN> --yes
```

流程：

1. 读取当前 512B 块并备份到 `backups/oem/`；
2. 校验 `DEVICE_SN` 偏移 `0x020`；
3. 只改 DEVICE_SN，其余字节保持；
4. 解锁 `force_ro` → 写 boot1 block0 → 上锁；
5. 执行 `read_oem.sh` 回读校验；
6. 失败自动 `restore` 备份并报错。

**长度约束（2026-12-27 真板实测）**：

- 板端 `/usr/sbin/read_oem.sh` 对 DEVICE_SN 使用 `dd count=17 skip=32`，**只读 17 字节**；
- 写入超过 17 字节会被回读截断，表现为“写入成功但校验失败并自动 restore”的假失败；
- 因此 `new_device_sn` 必须 ≤17 字节（现有 DEVICE_SN 均为 17 字节），平台在创建/认领阶段校验，脚本在写入前再次校验；
- `set-device-sn` 增加主机侧串行锁（`/tmp/oem_clear_host.lock`），锁覆盖 backup→write→readback→restore，避免并发写同一块板。

### 6.9 测试执行

- 复用现有测试步骤（SE13 12 步 / SM13 19 步）；
- 测试键使用 DEVICE_SN；
- 结果写 `interface_loop_runs`，同时回填 IDH；
- 失败项、耗时、test_id 与生产流程一致。

### 6.10 回填

`idh_service.fill_results()` 扩展：

```python
sn = str(r.get("sn") or "").strip()
device_sn = str(r.get("device_sn") or "").strip()
if not sn and not device_sn:
    continue                    # 两者都没有才跳过
item = {
    "passed": bool(r.get("passed", True)),
    "result": r.get("result") or {},
}
if sn:
    item["sn"] = sn             # SM13 / 生产单
if device_sn:
    item["device_sn"] = device_sn
    item["ref_sn"] = r.get("ref_sn") or device_sn
```

- **SE13 返工单不带 `sn`**（device-only），只带 `device_sn/ref_sn`，避免 “SN 已存在”；
- `fill_results` 不能因为 `sn` 为空就丢条目（现有 `if not sn: continue` 要改成上面逻辑）；
- HTTP **409 视为幂等成功**，返回 `{"updated": 0, "duplicate": true, "message": "已回填（幂等）"}`，不抛异常；
- 回填失败进入 outbox，不阻塞任务结束；
- 本地保留 run 证据。

---

## 7. 分线差异

| 项 | SE13 | SM13 |
|---|---|---|
| 标签号 | DEVICE_SN | SN0 |
| 清单号 | DEVICE_SN | SN0 |
| 认板键 | DEVICE_SN | SN0 优先，DEVICE_SN 兜底 |
| reburn 写入 | SSH/boot1 patch 或刷机 | 刷机或 boot1 patch |
| 重贴标签 | 必须 | 不需要 |
| OEM bin 字段 | 只写 DEVICE_SN | 只写 DEVICE_SN（keep/reburn 均保 SN0/MAC） |

---

## 8. 异常与安全

| 场景 | 处理 |
|---|---|
| 板端 DEVICE_SN 不在清单 | 任务暂停，提示换板/核对清单 |
| reburn 缺 new_device_sn | 创建任务时拒绝 |
| boot1 写入失败 | 自动 restore 备份，任务失败 |
| 刷机后回读不一致 | fail-closed，人工救板 |
| IDH 回填 400/409 | 409 视为成功；400 记录证据并告警 |
| 同一 SN 并发 | claim 表 + 工位 lease 拒绝 |
| TFTP 并发 | D-11 单 root，返工批次串行 |
| 批次策略与板端版本矛盾 | 告警，不自动切换 |

---

## 9. UI 设计

### 9.1 Web

- `IdhWorkOrderView.vue`：产测码输入 `maxlength=16`，显示 `order_type/来源单`；
- 返工任务创建弹窗：
  - 批次身份：保号 / 换号；
  - 批次固件：刷 / 不刷；
  - 版本预检结果（告警色）；
- 结果页：显示 `标签号`、`DEVICE_SN`、`ref_sn`、`relabel_required`；
- `OemBurnDialog.vue`、`TestResultsView.vue`：产测码长度放宽。

### 9.2 Qt

- `qt_console/pages/idh_page.cpp:155`：`setMaxLength(16)`；
- 生产/循环页新增返工批次策略项；
- 任务详情显示 `relabel_required` 提示。

---

## 10. 测试计划

### 10.1 单元测试

| 文件 | 用例 |
|---|---|
| `test_rework_order.py` | 产测码 4/8/11/16/32 位边界；order_type 透传；items 归一化（SE13 device-only / SM13 SN0） |
| `test_rework_claim.py` | SE13 按 DEVICE_SN 命中；SM13 按 SN0 命中；passed 允许；in_use 拒绝；跨单冲突拒绝 |
| `test_rework_fill.py` | payload 含 device_sn/ref_sn；SE13 不带 sn；409 幂等 |
| `test_rework_oem.py` | keep/reburn 的 OEM bin 字段；SN0/MAC 为空；DEVICE_SN 正确 |
| `test_rework_policy.py` | 四种批次组合；版本预检告警 |

### 10.2 集成测试

- 用模拟 IDH 响应跑四种组合；
- 并发建任务 409；
- IDH 不可达时 outbox 补发。

### 10.3 真板测试

1. SE13 keep + no_flash 单板；
2. SM13 keep + flash 单板（验证 OEM 保身份）；
3. 可牺牲板 reburn + no_flash（备份→改 DEVICE_SN→回读→restore）；
4. 可牺牲板 reburn + flash（OEM bin 新号）。

---

## 11. 发布与回滚

- 后端：`normalize_test_code` 放宽向后兼容 8 位码，可先发布；
- Web/Qt：输入长度改动需重新构建；与后端同窗口发布；
- 返工功能开关：`rework.enabled`（`cfg/rework_config.json` 的 `{"enabled": true}`），默认关闭（文件缺失/非法均按关闭），验证后开启；关闭时 `POST /api/v1/interface/loop/tasks/batch` 对返工单返回 400「返工功能未开启（rework.enabled=false）」，生产单不受影响；已存在的返工任务不因关开关而中断（回滚先停任务再关）；
- 回滚：关闭开关即可回到生产流程；DB 新列保留不影响旧逻辑。

---

## 12. 风险清单

| 风险 | 等级 | 缓解 |
|---|---|---|
| boot1 写坏导致不启动 | 高 | 先备份、只改 DEVICE_SN、回读校验、自动 restore |
| SE13 标签未重贴流入市场 | 高 | `relabel_required` 强制提示，入库前检查 |
| IDH 回填 400 导致结果丢失 | 中 | 本地 run 保留 + outbox |
| 产测码放宽影响旧校验 | 低 | 8 位仍合法；单测覆盖 |
| 批次策略选错（该刷未刷） | 中 | 创建时版本预检告警 + 二次确认 |

---

## 13. 待办与依赖

| # | 事项 | 负责 |
|---|---|---|
| 1 | IDH P1 响应示例与 `rework_test_record` 落地 | 代码开发 |
| 2 | Web/Qt 重新构建部署窗口 | PM |
| 3 | 可牺牲板用于 reburn 验证 | 现场 |
| 4 | SE13 重贴标签执行方与打印方式 | PM/产线 |
| 5 | `rework.enabled` 开关默认值与启用时间 | PM |

---

## 14. 附录

### 14.1 状态机

```
created → claiming → identity_check → (flash) → testing → filling → done
                                  ↘ (reburn) → identity_write → testing
任一失败 → paused/stopped（保留证据）
```

### 14.2 字段字典（items）

| 字段 | 类型 | 说明 |
|---|---|---|
| sn | string | SM13 为 SN0；SE13 为空 |
| device_sn | string | SE13 必填；SM13 可空 |
| mac0/mac1 | string | 可空，板端回读兜底 |
| source_wo_no | string | 来源生产单号，可空 |
| source_status | string | passed/failed/stopped/unknown |
| new_device_sn | string | reburn 时必填 |

### 14.3 参考代码位置

| 功能 | 文件 |
|---|---|
| 工单拉取/归一化 | `backend/services/idh_service.py` |
| 认领 | `idh_service.claim_work_order_sn_value` |
| 接口循环 | `backend/services/interface_loop.py` |
| OEM 字段 | `backend/services/production/oem_text.py` |
| OEM 文件 | `backend/services/production/oem_file.py` |
| OEM 读写脚本 | `scripts/oem_clear.py` |
| U-Boot 合并 | `u-boot-2021.10/cmd/cvi_oem_write.c` |
| Web | `frontend/src/views/IdhWorkOrderView.vue` 等 |
| Qt | `qt_console/pages/idh_page.cpp` |
