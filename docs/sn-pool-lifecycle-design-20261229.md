# Device SN 使用与回收方案（SM13 / SE13）

- 日期：2026-12-29
- 状态：**用户已确认核心口径（2026-12-29），进入实现；仅剩 2 个技术细节待定（见 §9.7/§9.8）**
- 关联：IDH `backend/app/routers/public_test.py`、平台 `backend/services/idh_service.py`、`backend/services/interface_loop.py`
- 目标：一个工单内的 Device SN 有明确、可审计的生命周期；已 used 的 SN 绝不被再次领用；领用即占用；pass 固化、fail 回收；耗尽即停不回绕。

---

## 1. 问题与现状

### 1.1 用户口径（必须满足）

1. 工单中 SN 明确区分 **unused / used**；
2. **used 绝对不能被重新使用**；
3. 新一轮开始取到 SN 的**瞬间就变为 used**，其他工位不能再拿；
4. 测试 **pass → 保持 used**；
5. 测试 **fail → 退回 unused**，可被后续任务继续使用；
6. 100 个 SN 测到第 101 个**不许回绕到第 1 个**，应报「SN 已用完」；
7. 100 个里有漏测（仍 unused），超过 100 时先补漏测；
8. 追加 50 个 SN 并重拉产测码，新 SN 以 pending 进入 unused 池，下一轮可直接领。

### 1.2 现状（2026-12-29 代码事实）

| 层 | 现状 | 问题 |
|---|---|---|
| IDH 下发 | `_build_production_info` 只下发 `WoSn.status == 'pending'`，按 `seq_no` 升序；回填 `pending → passed/failed` | 语义基本正确，但**没有"占用中(reserved)"态**，无法表达"已被某个工位拿走" |
| IDH 领号 | **没有原子领号接口**，平台自己领 | 多平台/多工位并发时无法互斥 |
| 平台领号 | `idh_service._work_order_claim_items()` 优先读本地缓存快照 `idh_work_orders.payload_json`；`claim_next_work_order_sn()` 只信快照 + 本地 claim 表 | ①快照可能过期且含已 passed 的 SN；②本地 claim 表被当成"是否 unused"的判据；③claim 行被清理后可再次领到已测 SN → 表现为回绕 |
| 平台回收 | `release_work_order_sn_claim()` 停止任务时删除非 passed/burned 的 claim；`delete()` 保留 passed/burned | 语义散落在多处，failed 的回收时机不统一 |
| 工位并发 | station lease 只锁"工位+IP"，不锁 "SN ↔ 工位" | 两个任务/两个平台可同时拿到同一个 SN |

---

## 2. 状态机（唯一权威）

状态放在 **IDH 工单 SN 行**（`wo_sn.status`），平台只做执行与回填，不自行判定状态。

```
                    reserve (原子)
   pending ─────────────────────▶ reserved ──pass──▶ passed (终态, used)
   (unused)                          │  │
      ▲                              │  └─fail──▶ pending (回收, unused)
      │                              │                ▲
      └──────── release ─────────────┘                │
                            （任务停止/超时/服务崩溃后无结果）

   pending/passed/reserved ──手动──▶ defective (终态：不良/报废，永不领用)
```

| 状态 | 对领号可见 | 对用户文案 | 说明 |
|---|---|---|---|
| `pending` | ✅ 可领 | 未测（unused） | 初始态；新增 SN 默认此态 |
| `reserved` | ❌ 不可领 | **使用中（used）** | 领用即占，等价 used；带 lease |
| `passed` | ❌ 不可领 | 已通过（used） | 终态，永不复用 |
| `defective` | ❌ 不可领 | 不良/报废 | 终态，需人工处理 |
| `pending`（回收后） | ✅ 可领 | 未测（回收） | 由 fail/release 转回；带 `attempt_count` |

> 对用户展示时 `reserved` 与 `passed` 都算 **used**，但内部必须分开：
> - `reserved` 可以被回收；
> - `passed` **永远不能**被回收。

### 2.1 lease（占用租约）

`reserved` 必须带：

| 字段 | 含义 |
|---|---|
| `reserved_by` | 领取方：`{platform_id}/{task_id}/{station_no}` |
| `reserved_at` | 领取时间 |
| `reserve_token` | 随机 token，回填/释放必须带，防串号 |
| `lease_until` | 到期时间（默认 **60 min** = 2× 最长单板测试时间，可配） |
| `attempt_count` | 已领次数（跨任务累计） |

- 领取方必须**心跳续租**（平台每 60s 续一次，续租接口幂等）；
- 心跳超时 → 回收为 `pending`；**`attempt_count` 只在 reserve 时 +1**，回收不重复计数（否则同一次领取 +2，重试统计翻倍）；
- **只有 `reserved` 会被回收，`passed`/`defective` 永不回收**；
- 回收动作写审计：时间、原因（fail/timeout/cancel）、上一次归属。

---

## 3. 原子领号（IDH 侧唯一入口）

### 3.1 接口

```
POST /public/test/{test_code}/sn/reserve
     {station_no, platform_id, task_id, test_type: interface|aging}
  → {device_sn, sn, mac0, mac1, reserve_token, lease_until, attempt_count, reserved_from_status}

POST /public/test/{test_code}/sn/result
     {device_sn, reserve_token, passed: bool, test_type, data?}
  → 成功：status = passed | pending（fail 回池）

POST /public/test/{test_code}/sn/release
     {device_sn, reserve_token, reason: cancel|timeout|crashed}
  → status = pending

GET  /public/test/{test_code}/sn/summary
  → {total, pending, reserved, passed, defective, used=reserved+passed}
```

### 3.2 领号的原子性（SQL 级）

```sql
UPDATE wo_sn
   SET status='reserved', reserved_by=:who, reserved_at=now(),
       reserve_token=:tok, lease_until=now()+interval '60 min',
       attempt_count=attempt_count+1
 WHERE id = (
   SELECT id FROM wo_sn
    WHERE wo_id=:wo_id AND status='pending'
    ORDER BY attempt_count ASC, seq_no ASC
    LIMIT 1
    FOR UPDATE SKIP LOCKED
 )
RETURNING device_sn, sn, mac0, mac1, reserve_token, lease_until, attempt_count;
```

- 无返回行 → **`200 {code:0, data:{status:"exhausted", total, pending:0, reserved, passed}}`**（不用 204：平台 `idh_service._request` 对 2xx 一律按 JSON 解析且要求 `code==0`，204 无 body 会解析失败）；**绝不回绕**；
- `ORDER BY attempt_count ASC, seq_no ASC`：先补漏测/回收的，再取新号；fail 回收的 SN 不会永远插队；
- `FOR UPDATE SKIP LOCKED` 保证多工位/多平台并发不抢同一行。

### 3.3 回填规则

| 测试结果 | 状态变化 | 说明 |
|---|---|---|
| pass | `reserved → passed` | 终态 |
| fail（**已确认默认**） | `reserved` 保持「使用中」 | 同一块板在本工位重测，不能放号；任务停止/取消时才回 `pending` |
| fail（任务停止/取消） | `reserved → pending` | 可复用；`attempt_count` 已 +1 |
| 无结果但心跳过期 | `reserved → pending` | 回收 |
| 手动不良 | 任意 → `defective` | 需管理员 |

**任务完成判定**：`pending == 0 且 reserved == 0` 才算工单测完；只判 pending 会在工位领号后误标 completed（现有 `_report_sn_results` 就是这个逻辑，必须改）。

**重试次数不设上限（2026-12-29 用户口径）**：fail 回池后可被反复领用；`attempt_count` 只用于排序与统计。
`attempt_count >= 3` 时在 UI 标红并写告警日志（**不阻断、不自动转 defective**），提醒现场这块板可能硬件有问题、需要人工判不良。`defective` 只能由人工判定产生。

---

## 4. 平台侧改造

1. **删除"本地快照当判据"**：`_work_order_claim_items()` 不再决定可领性，只用于展示；领号一律走 IDH `reserve`。
2. 本地 `interface_loop_sn_claims` 降级为**执行镜像**（记录 reserve_token、最近一次结果），可随时由 IDH 重建。
3. 每个工位任务：
   - 启动/每轮开始前调用 `summary`，无 pending 立即暂停并提示「SN 已用完（total=X, used=Y）」；
   - 领到后立即把 SN 写进任务行（UI 立刻显示"使用中"）；
   - 每 60s `reserve` 续租（心跳），暂停时不续租但保留租约至 `lease_until`；
   - 停止/取消：无结果则 `release`；已有结果则不动。
4. **IDH 不可达**：任务暂停，提示「工单平台不可达，无法确认 SN 状态」；**禁止**回退旧快照领号。
5. 返工单（reburn）：`new_device_sn` 作为新 SN 走同一状态机；旧号按策略置 `defective` 或 `replaced_by` 留痕，不与生产号混用。
6. **老化：只借号，不消号**（用户 2026-12-29 明确）：
   - aging 走 `reserve(test_type=aging)` 借号，但**不写 `wo_sn.status`**，改用独立的借用字段
     `borrow_token / borrow_by / borrow_until`；
   - 产测 reserve 的候选查询必须排除"借用未到期"的行：
     `status='pending' AND (borrow_until IS NULL OR borrow_until < now())`；
   - aging 结果只写老化记录；结束/超时只清借用字段，**status 从头到尾不变**；
   - aging 借号**不增加 `attempt_count`**；
   - `summary` 单独给 `borrowed` 计数；`used = reserved + passed`，**不含** aging 借用。
   这样 pending 借出去做老化时，产测领不到；老化结束后 pending 仍 pending，不会被算成 used。
7. **老客户端门禁**：平台请求带 `X-Client-Version` / `X-Platform-Id`；IDH 增加 `sn_pool_lease_required` 开关。开启后：
   - 旧 `/sn` 回填只允许作用于 `pending` 行；`reserved` 无 token → 409；`passed`/`defective` 拒绝覆写；
   - 无 `reserve` 能力的旧客户端不能创建新测试任务（提示升级），避免两台旧盒子同抢一个 SN；
   - `GET /public/test/{code}` 继续只返回 pending（旧客户端仍可展示，但不可领号）。
8. **release-identity 收紧**：管理员解绑不再允许把 `passed` 打回 `pending`；要走"强制释放"（二次确认 + 审计）且仅限 reserved。
9. 平台回填 fail 时若任务仍在本工位重测，**保持 reserved 不 release**；任务停止/取消才 release。

---

## 5. 回收（recycle）策略汇总

| 场景 | 动作 | 结果 |
|---|---|---|
| 测试 fail | 平台 result(passed=false) | `pending`，可再次被领 |
| 测试 pass | result(passed=true) | `passed`，永不回收 |
| 任务取消/停止（未出结果） | release | `pending` |
| 平台崩溃/断电 | 心跳停止 → lease 到期 | 后台回收 `pending` |
| 连续 fail（不限次数） | result 判定 | 回 `pending`；≥3 次仅标红告警，不阻断 |
| 人工判不良/报废 | API/页面 | `defective` |
| 返工换号（reburn） | result/换号流程 | 新号走全流程；旧号 `defective`/`replaced_by` |

回收是后台任务：IDH 每分钟扫描 `status='reserved' AND lease_until < now()`，置回 `pending` 并写审计（原因 `lease_expired`）。

---

## 6. UI

### 6.1 IDH 工单详情
- SN 列表增加「状态」列：未测 / 使用中（工位N，剩余租约） / 已通过 / 不良；
- 顶部计数：`总数 / 未测 / 使用中 / 已通过 / 不良`；
- 支持按状态筛选；「使用中」可查看归属，管理员二次确认后即可强制释放（无离线/超时限制），写审计。

### 6.2 平台任务页
- 当前 Device SN 旁显示 `使用中`（reserved）或 `已通过`；
- SN 用完时任务卡直接显示：`SN 已用完：total=100, passed=99, reserved=1, pending=0`；
- 操作的「释放SN」改为调用 `release`（带 token），不再本地删 claim。

---

## 7. 数据迁移

1. IDH `wo_sn` 增加列：`reserved_by, reserved_at, reserve_token, lease_until, attempt_count, result_at`（产测占用）+ `borrow_token, borrow_by, borrow_until`（aging 借号，不改 status）；
2. 存量状态映射：`passed → passed`；`failed → pending`（`attempt_count=1`，**仅限未发货工单**）；`stopped → pending`（`attempt_count=1`，否则永久卡死不可领）；`shipped` 保持终态不可领；`registered` 保持原状（非 pending，不参与领号）；迁移前备份，down 不可恢复 failed；
3. 平台本地 claims：有结果且 passed 的保留为只读镜像，其余在首次领号时按 IDH 重建；
4. 迁移脚本幂等，先备份 DB。

---

## 8. 分期与验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| P1 | IDH：状态机 + reserve/result/release/summary + 后台租约回收 | 并发 10 工位领 100 个 SN 无重复；第 101 次返回 SN_EXHAUSTED |
| P2 | 平台：改为走 IDH 领号；耗尽即停；心跳续租 | 3 个 SN 全 pass 后新建任务立即暂停并显示计数；不回绕 |
| P3 | fail 回收 + defective（人工） | fail 的 SN 回到未测且被下一个任务领到；3 次后仅标红，不转不良 |
| P4 | IDH 工单 UI + 平台任务 UI | 状态列/计数/筛选可见；使用中可强制释放（审计） |
| P5 | 返工换号 | reburn 旧号 defective + replaced_by，新号入池正确 |

**必测场景**（product_test 已按此出用例）：
1. 3 SN 全 pass → 第 4 次领号必须 `SN_EXHAUSTED`；
2. 测 1、3，留 2 → 第 4 次领到 2；
3. 追加 2 个重拉码 → 领到新增，不重领 1/3；
4. fail 回收后可被重新领到，attempt_count 递增；
5. IDH 不可达 → 任务暂停，不领号；
6. 并发：两工位同时领号不重复；
7. 返工单回归。

---

## 9. 需要确认的口径（review 时定）

1. ~~"SM9"是否指 SM13？~~ **已确认（2026-12-29）**：本文覆盖的产品线是 **SM13 + SE13**；SE9 只是承载产测的平台，不是被产测产品线，不单独建 SN 池；老化只借号不消号（见 §4.6）。
2. ~~fail 回收的重试上限~~ **已确认（2026-12-29）：不限次数**；`attempt_count` 只用于排序与告警，不自动转 defective。
3. ~~lease 时长~~ **已确认（2026-12-29）**：60 min（= 2× 最长单板测试时间），心跳 60s。
4. ~~fail 回收的 SN 排序~~ **已确认（2026-12-29）**：按本文策略 `attempt_count` 升序 + `seq_no` 升序（先补没测过的）。
5. ~~返工换号后旧号~~ **已确认（2026-12-29）**：旧号 A 退役，置 `defective` 并记 `replaced_by=B`；新号 B 正常进入池子。
7. ~~fail 后立即回池还是保持占用~~ **已确认（2026-12-29）**：fail 时保持 `reserved`（使用中），任务停止/取消才回 `pending`；本工位恢复继续测同一块板。
8. ~~老化是否消耗号池~~ **已确认（2026-12-29）**：老化**只借号不消号**——reserve(test_type=aging) 占用，结果不改状态，释放恢复借出前状态，不计 attempt_count。
6. ~~强制释放~~ **已确认（2026-12-29）**：二次确认后即可释放，不要求工位离线或租约超时；写审计。

---

## 10. 开发只读核对结论（2026-12-29，代码开发）

核对基线：poe-team `25b7ec7`、product_test `a5977e2`，未改代码。已并入本文的修正：

1. **`attempt_count` 只在该次 reserve 时 +1**，租约回收不重复计数；
2. **耗尽响应改为 `200 {code:0, data:{status:"exhausted",...}}`**，不用 204（平台 `_request` 解析不了空 body）；
3. **迁移链头**：新 Alembic 版本 `down_revision` 必须接当前 head `e6a7b8c9d0e1`；`wo_sn.status` 是 `String(20)`，加 `reserved/defective` 无需改类型；
4. **建议索引**：`(status, lease_until)`（回收扫描）、`(wo_id, status, attempt_count, seq_no)`（reserve 子查询）、`reserve_token` partial unique；
5. **任务完成判定**：`pending=0 且 reserved=0`；只判 pending 会把"已领号在测"误判完成；
6. **SQLAlchemy async**：用 `UPDATE ... WHERE id=(SELECT ... FOR UPDATE SKIP LOCKED) RETURNING` 单语句，避免 `db.begin()` already-begun；`SKIP LOCKED` 需真实 PG 集成测试（SQLite 不支持）；
7. **release-identity 与旧 `/sn` 回填**必须加状态机校验，否则可把 passed 打回 pending / 覆写 reserved；
8. **旧平台（≤2.2.35）会绕过租约**：无版本头、无 reserve，两个旧盒子可抢同一 SN。需要版本门禁（§4.7），因此**上线新池必须先升级平台**。

未定项见 §9。

---

## 10. 接口约定（按平台 `_request` 解析习惯定稿）

### 10.1 通用

- 成功/业务结果一律 **HTTP 200 + `{"code":0,"message":"...","data":{...}}`**；
- 错误体 `{"detail":{"code":<int|string>,"message":"中文","reason":"machine_code"}}`；
- **409 只用于幂等重复**（同 test_id 同结果 → 200 + `deduped:1`，不用 409）；
- token/状态冲突用 **422**（`reason=token_mismatch|state_conflict|lease_expired|already_passed`）；
- 工单取消 410；旧客户端门禁 426（`reason=legacy_client_disabled`，带 `min_version`）；
- 限流 429，**必须带 `Retry-After`**（现有 `enforce_rate_limit` 缺该 header，要补）；
- SN 池接口使用**独立限流桶**（心跳 60s/工位，10 工位=10 次/分，且与 public 通用桶分开）。

### 10.2 接口清单（5 个）

| 接口 | 说明 |
|---|---|
| `POST /public/test/{code}/sn/reserve` | 原子领号；`test_type=interface\|aging`（aging 只写 borrow_*，不改 status）；无 pending → 200 `data.status="exhausted"` |
| `POST /public/test/{code}/sn/renew` | **新增第 5 个接口**：心跳续租 `{device_sn,reserve_token}` → 延长 `lease_until`，**不 +attempt_count**、状态不变；token 不符 422 |
| `POST /public/test/{code}/sn/result` | 回填；pass→passed；**fail→保持 reserved 只记结果**（用户口径）；aging→不改状态只写记录 |
| `POST /public/test/{code}/sn/release` | 产测：`reserved → pending`（**无论 attempt_count**，不转 defective）；aging：只清 borrow_*；passed 拒绝回收 |
| `GET /public/test/{code}/sn/summary` | `{total,pending,reserved,borrowed,passed,defective,failed,stopped,shipped,used,exhausted,complete}` |

### 10.3 result 语义（与用户口径对齐）

- **产测 pass**：`reserved → passed`；
- **产测 fail**：状态**保持 `reserved`**，只写结果与 `result_at`；`attempt_count` 不在这里变（reserve 已 +1）；
- **无 max_attempts**：release 一律回 `pending`，**不因 attempt_count 转 defective**；`attempt_count>=3` 仅标红告警；
- **任务停止/取消/租约到期**：release → `pending`；
- **aging**：reserve 只写 `borrow_token/borrow_by/borrow_until`，status 不变；result 只写老化记录；release/超时只清 borrow 字段；不增加 `attempt_count`。

**耗尽 vs 完成**（两个不同判定，平台文案要分开）：
- `exhausted = pending == 0`：当前**没有可领的号**（可能还有 reserved/borrowed 在使用中）→ 任务暂停，提示「暂无可领 SN（pending=0, reserved=N）」；
- `complete = pending == 0 且 reserved == 0 且 borrowed == 0`：工单**真正测完** → 任务完成。
只按 pending==0 标完成会在工位领号后被误判为完成（现有 `_report_sn_results` 就是这个 bug）。

### 10.4 客户端版本门禁

- 平台所有 IDH 请求带 `X-Client-Version`、`X-Platform-Id`；
- IDH 配置 `sn_pool_lease_required`（默认 **false**）：
  - false：旧 `/sn` 可用，但只允许作用于 `pending` 行；`reserved` 无 token 拒绝；`passed/defective` 拒绝覆写；
  - true：无版本头/旧版本 → 426，必须升级平台后才能建新任务。

---

## 11. 上线顺序（避免把现网盒子锁死）

| 步 | 动作 | 门禁 | 风险控制 |
|---|---|---|---|
| 1 | IDH 跑迁移（`e6a...` + 新迁移），上线 5 个接口 | `sn_pool_lease_required=false` | 备份 IDH 库；新列 nullable/server_default，在线加列 |
| 2 | 升级 SE9_1 / SE9_2 平台到新版本（带版本头、走 reserve） | 仍 false | 需维护窗口：两台现各有 paused/failed 任务（VTEST234、5EHWKWSA），先清理/确认再重启 |
| 3 | 观察期：IDH 记录客户端版本分布，确认不再有旧版本活跃 | 仍 false | 旧盒子的回绕 bug 在此期间仍存在，只能靠 IDH 拒绝覆写 passed 兜底 |
| 4 | 打开 `sn_pool_lease_required=true` | true | 未升级盒子建新任务会 426（明确提示升级），不再能抢号 |
| 5 | 平台侧删除快照领号路径，claim 表降级为镜像 | true | 回归 6 条用例后收尾 |

**限流配套**：平台 `rate_limit 25/60s` 与 IDH public 桶 120/60s 共用；SN 池心跳建议按盒聚合（一台一次 `summary` + 每工位 60s `renew`），并在 IDH 给 SN 池单独桶，避免顶到上限。
