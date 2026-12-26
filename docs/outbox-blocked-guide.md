# IDH 回填待回传队列（idh_outbox）blocked / dead / pending 处置指引（P1-3）

适用：product_test 产测平台 · 2026-12-26（SE9 当前冻结基线 **2.2.19**；本文的 2.2.10 执行记录为当时现场，outbox/IDH 接口在 2.2.19 无变化）

## 1. 先看队列状态

```bash
# 本机 HTTP（SE9 上 ssh 进去 curl；或走本地隧道）
curl -s http://127.0.0.1:8099/api/v1/idh/outbox?limit=50 | python3 -m json.tool
```

返回统计：`pending`（待补传，后台每 60s 自动重试）/ `sent` / `dead`（失败达上限，冷却 30 分钟后自动重试）/ `blocked`（身份冲突，不自动重试）/ `discarded`（已人工丢弃）。

- 前端/接口：`GET /api/v1/idh/outbox` 带 `pending/sent/dead/blocked/discarded` 5 个计数；
  `POST /api/v1/idh/outbox/retry` = `flush_outbox(force=True)`（人工「立即补传」）；
  `POST /api/v1/idh/outbox/discard` = 人工丢弃（不删行，状态改 `discarded`，保留 `last_error` 审计）。
- 也可直接查 SQLite：

```bash
sqlite3 /data/product_test/data/results.db \
  "select status,count(*) from idh_outbox group by status;"
sqlite3 /data/product_test/data/results.db \
  "select id,sn,status,attempts,last_error,updated_at from idh_outbox where status in ('blocked','dead','pending') order by id;"
```

## 2. 状态含义

| status | 含义 | 是否自动重试 | 典型 last_error |
|---|---|---|---|
| pending | 断网/超时/429/500 入队；**重启后 dead 冷却到期也会被回收成 pending（attempts 归 0）** | 是（60s 循环，退避 30/60/300s，上限 10 次转 dead） | 无法连接 IDH 平台 / timed out / HTTP 429/500 / 4xx 参数错误 |
| sending | 正在补传（崩溃残留 10 分钟后自动回收 pending） | 是 | — |
| dead | 连续失败达到 `MAX_ATTEMPTS=10` | 冷却 `DEAD_RETRY_SECONDS=1800`（30 分钟）后 `_recover_outbox_rows` 自动改回 pending（attempts 归 0）再试 | 平台持续故障 / 4xx 永久错误 |
| blocked | **身份回传冲突**（SN/MAC 已被旧工单占用） | 否（重试不会成功；需人工解绑 + force retry） | `SN 已存在: xxx（Device SN xxx）` / `MAC 地址已存在` |
| superseded | 同一工单/SN 重测成功后被新结果作废旧记录 | 否 | — |
| discarded | 人工丢弃（终态，保留 last_error 便于审计） | 否 | — |

> blocked 只出现在**身份回传**（`kind=identity`）。原因多半是同一块板参加过旧工单试产，
> SN/MAC 还绑在旧工单某行上。dead→pending 自动回收是设计行为：只有 `blocked` 需要解绑，
> `dead/pending` 在 4xx 永久错误（如「Device SN 不属于该工单」）下会每 30 分钟循环重试一次。

## 3. 处理 blocked（二选一）

### 方案 A：仍要把这块板的身份补传到 IDH（推荐流程，仅当目标工单仍存在）

1. 在 IDH 旧工单找到占用该 SN/MAC 的行（IDH 前端「工单 → SN 管理」或 API）；
2. 管理员在旧工单对该行执行「解绑 SN/MAC」：
   `POST /work-orders/{wo_id}/sn/{sn_id}/release-identity`（仅 `sophgo_admin` / `factory_admin`；已发货行不可解绑）；
3. 回 product_test 点「立即补传」：`POST /api/v1/idh/outbox/retry`（`flush_outbox(force=True)`，忽略退避，含 blocked/dead），成功后对应行变 `sent`。

> 若目标工单在当前 IDH 已不存在（例如旧远程 IDH 时代的 `6AAN2NJJ`），方案 A **不可行**——没有可解绑的工单行，只能走方案 B。

### 方案 B：确认不再需要补传（丢弃，不删行）

```bash
# 丢弃全部 blocked
curl -s -X POST http://127.0.0.1:8099/api/v1/idh/outbox/discard \
  -H 'Content-Type: application/json' -d '{"status":"blocked"}'
# 按 SN 精确丢弃
curl -s -X POST http://127.0.0.1:8099/api/v1/idh/outbox/discard \
  -H 'Content-Type: application/json' -d '{"status":"blocked","sn":"HQDZTE0BFABBC0001"}'
# pending 必须显式给 ids；dead 可只给 status
curl -s -X POST http://127.0.0.1:8099/api/v1/idh/outbox/discard \
  -H 'Content-Type: application/json' -d '{"status":"pending","ids":[1,2,3,4]}'
```

- 可丢状态：`blocked` / `dead` / `superseded`；`pending` 必须显式给 `ids`（防误删断网待补传结果；dry-run 先给一个不存在的 id 可验）。
- `pending/dead` 行会在 30 分钟内互转，清理时要**按 ids 分别对 `pending` 与 `dead` 各调一次**（同一行可能在两次调用之间转了状态）。
- 丢弃后行还在表里（`status=discarded`），`/api/v1/idh/outbox` 的 `discarded` 计数 +1；不物理删除。

## 4. 现场 backlog 与处置建议（SE9，2026-12-26 07:06 实测）

当前统计：`pending=4 / sent=8 / dead=0 / blocked=11 / discarded=0`（共 23 行）。

### 4.1 变化说明（为什么 05:04 看到 dead=4，现在却是 pending=4 / dead=0）

1. 04:10 前后 4 条旧 `6AAN2NJJ` identity 行（`HQATEVBAIAIAJ0019`×3、`HQDZTM0BFABBB0045`×1，错误「Device SN 不属于该工单」）pending，attempts 递增；
2. 05:04:47 attempts 达 `MAX_ATTEMPTS=10` → `status=dead`（当时看到 dead=4）；
3. 2.2.10 于 05:36:40 重启（换包/Uvicorn 重启触发后台 `outbox_loop`），此时这些 dead 行已过 30 分钟冷却（05:34:47）→ `_recover_outbox_rows` 把它们**改回 pending 且 attempts=0**；
4. 之后每 60s 后台补传：每轮 4 条各 retry 一次（IDH 对 `/HQSN20261223002-ZB/6AAN2NJJ/identity` 固定 400），07:04:48 时 attempts=7、`next_retry_at=07:09:48`，约 07:09 后会再次到 10 转 dead → 30 分钟后再回 pending，如此循环。
   **这是 outbox 的既有设计行为（dead 冷却回收 + 4xx 永久错误不区分），不是数据回退/重传成功。**

### 4.2 15 条清单与建议处置

| ids | status（07:06） | test_id / sn | attempts | last_error | 归属/建议 |
|---|---|---|---|---|---|
| 13–23（11 条） | blocked | `identity:6AAN2NJJ:HQDZTE0BFABBC0001` / `HQDZTE0BFABBC0001` | 0 | `SN 已存在: HQDZTM0BFABBB0044（Device SN HQDZTM0BFABBB0044）` | 旧远程 IDH 时代（2026-12-24 17:12–18:52 写入）。旧工单 `6AAN2NJJ` 在当前 IDH 不存在（`work_order` 仅 5 个新工单）→ 无法解绑；建议 `discard status=blocked`（或按 sn） |
| 1–3（3 条） | pending | `identity:6AAN2NJJ:HQATEVBAIAIAJ0019` / `HQATEVBAIAIAJ0019` | 7 | `以下 Device SN 不属于该工单: HQATEVBAIAIAJ0019` | 同上，旧 `6AAN2NJJ` 工单不存在，4xx 永久错误，重试永不成功；建议 `discard {"status":"pending","ids":[1,2,3]}` |
| 4（1 条） | pending | `identity:6AAN2NJJ:HQDZTM0BFABBB0045` / `HQDZTM0BFABBB0045` | 7 | `以下 Device SN 不属于该工单: HQDZTM0BFABBB0045` | 同上；建议 `discard {"status":"pending","ids":[4]}` |
| 5–12（8 条） | sent | 旧 `6AAN2NJJ:HQDZTE0BFABBC0000` identity | 1–11 | — | 历史成功，无需处理 |

**推荐一次性处置（待 PM/人工确认后执行，我不擅自操作）：**

1. `POST /api/v1/idh/outbox/discard {"status":"blocked"}` → 预期 `discarded: 11`（ids 13–23）
   （若要只清这个 SN：`{"status":"blocked","sn":"HQDZTE0BFABBC0001"}`）
2. 等一轮 `outbox_loop`/查询确认 ids 1–4 当前状态是 `pending` 还是 `dead`（两者会互转），**按 ids 对两个状态各调一次**：
   - `POST /api/v1/idh/outbox/discard {"status":"pending","ids":[1,2,3,4]}`
   - 若返回 `discarded:0`，看最新列表状态；若为 `dead` → `POST /api/v1/idh/outbox/discard {"status":"dead","ids":[1,2,3,4]}`
   - 不要用 `{"status":"dead"}` 不带 ids 的批量形式（避免误伤未来真正的 dead 记录）。
3. 执行前再查一次 `GET /api/v1/idh/outbox?limit=200`，核对 pending/blocked 行 ids 没变（可能有新记录进来）；
4. 预期结果：`pending=0 / sent=8 / dead=0 / blocked=11→0 / discarded=15`（若 1–4 全丢）或 `discarded=11+4`；总行数仍 23，不物理删。

> 说明：这 15 条全部是 2026-12-24 旧远程 IDH 时代的 `identity:6AAN2NJJ:*` 记录，
> 与当前本地 IDH（工单 `HQSN20261225001-ZB` 等）无关；清理只为去日志/重试噪音。
> 新回填不受影响：2.2.10 上 60s 老化 `bf7f22b8-29c` 已正常回填（history/test_record 各 1 条）。

## 5. 执行记录：方案 B 清理 15 条（2026-12-26 07:08，SE9）

授权：VO_product2 批准（outbox 方案 B，discard 15 条，保留审计不删行）；执行：代码开发；平台基线 2.2.10（后端冻结未重启）。

| 步骤 | SE9 时间 | 请求 | 返回 | 结果统计（pending/sent/dead/blocked/discarded） |
|---|---|---|---|---|
| 1. 执行前核对 | 07:08:22 | `GET /api/v1/idh/outbox?limit=200` | 23 行 | 4 / 8 / 0 / 11 / 0（pending ids 1–4：HQATEVBAIAIAJ0019×3 + HQDZTM0BFABBB0045×1，att=7；blocked ids 13–23：HQDZTE0BFABBC0001，att=0） |
| 2. 丢弃 blocked | 07:08:34 | `POST /outbox/discard {"status":"blocked"}` | HTTP 200 `discarded:11`（ids 13–23） | 4 / 8 / 0 / 0 / 11 |
| 3. 丢弃 pending（显式 ids） | 07:08:38 | `POST /outbox/discard {"status":"pending","ids":[1,2,3,4]}` | HTTP 200 `discarded:4` | 0 / 8 / 0 / 0 / 15 |
| 4. 复核 | 07:08:4x | `GET /outbox?limit=200` + SQLite `idh_outbox` | 23 行，无 pending/dead/blocked 残留 | **0 / 8 / 0 / 0 / 15**，总行数 23 |

- SQLite 复核：`select status,count(*) from idh_outbox group by status` → `[('discarded', 15), ('sent', 8)]`；discarded ids = 1,2,3,4,13–23；行仍在表内，`last_error` 保留（审计），未物理删除。
- 说明：执行时 ids 1–4 全部处于 `pending`（att=7，next_retry_at 07:09:48 尚未到），所以 dead 分支未触发；之后 `outbox_loop` 不会再重试（discarded 为终态），IDH 日志的 `6AAN2NJJ/identity` 400 噪音停止。
- 未触碰：ids 5–12（sent）保持；无任何新 enqueue 受影响；IDH 侧 5 条老化证据未动。
- 复核（07:12–07:17 SE9 / IDH 日志）：clean 后 `GET /outbox` 稳定为 pending=0/sent=8/dead=0/blocked=0/discarded=15、items=23；IDH 侧 `6AAN2NJJ/identity` 在 07:08:38 之后 0 次请求（最后一条 07:09:19 是丢弃前 wheel 最后一轮），无重试噪音。
- 代码确认 discarded 不会进入任何统计/重试：
  - `list_outbox()` 分别 `WHERE status=...` 计数，pending 只算 `status IN ('pending','sending')`；discarded 仅在 `discarded` 计数中出现；
  - `flush_outbox()` 只选 `status='pending'`（force 时 `pending/blocked/dead`）；`_recover_outbox_rows()` 只处理 `sending` 残留与冷却到期 `dead` → 均不触及 `discarded`；
  - `_enqueue()` 只对 `status='pending'` 做同 test_id+sn 合并，否则新插一行，不会复活 discarded 旧行；
  - `discard_outbox()` 只 `UPDATE ... SET status='discarded'`，不删行；行内 `last_error`/`attempts` 保留审计；
  - IDH 侧上报链路（`upload_aging_history`、`auto_fill_on_complete`、`upload_test_log`、identity）不受 outbox 统计影响：只读 outbox 表做补传，discarded 行不再被选中，新结果照常 `POST /public/test/...`。

## 6. 与 IDH 侧契约的关系

- 身份回传冲突判定见 `docs/aging-history-idh-api.md` / IDH `docs/public-test-api.md` 3.0.3：
  返回 400「SN 已存在 / MAC 地址已存在（Device SN xxx）」时，product_test 直接标记 blocked，不会丢弃 SN 只传 MAC。
- 「Device SN 属于该工单」校验：IDH 对 `wo_no/test_code` 下不属于工单的 device_sn 返回 400（例如 `6AAN2NJJ` 工单不存在/SN 未导入）。
- IDH 侧对应解绑接口：`POST /work-orders/{wo_id}/sn/{sn_id}/release-identity`（已有；仅当工单仍存在时可用）。

> 冻结说明（2026-12-26 09:50 PM 最终拍板）：SE9 最终基线 **2.2.19**（后端 09:26:55 / console 09:27:11，resource_pool 6c8538ee）；**2.2.20 不打包不部署**（aging_archive 90cca253 留在工作区作下一批候选）；IDH 侧无代码改动。本文件第 5 节执行记录（2.2.10 现场）保持不变；2.2.19 现场 outbox 为 pending=0 / sent=8 / dead=0 / blocked=0 / discarded=15（items=23），IDH aging_history 5 条证据保留，全程只读。
