# 老化历史 — IDH 平台接口规范（待 IDH 开发）

> 目标：产测盒把每次老化记录按 **SN / Device SN** 上传到 IDH；成功上传轻量 summary，
> 失败上传完整 full（含模块日志/设备 results）。IDH 上每个 SN 都能查到历史并下载归档。

## 1. 总体约定

- 产测盒主动调用，公开接口，用 8 位 **产测码**定位工单；与现有 `/public/test/...` 一致；
- 限流：按客户端 IP，建议 ≥ 60 次/60s（文件上传单独限流）；
- 文件存储：IDH 的 `uploads/aging_history/<test_code>/<sn>/<test_id>/`，静态托管返回 URL；
- 幂等键：`(test_code, test_id, kind)`；重复上传同名 kind 覆盖旧文件；
- 时间：`tested_at/finished_at` 用产测盒时间（ISO8601），IDH 另存接收时间；
- SN 统一用 **Device SN** 作为查询键，同时保存 SN；二者都可查。

## 2. 数据表（IDH 侧）

```sql
CREATE TABLE wo_sn_aging_history (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  wo_id UUID NOT NULL,
  wo_sn_id UUID NOT NULL,
  tenant_id UUID NOT NULL,
  sn VARCHAR(100) DEFAULT '',
  device_sn VARCHAR(100) NOT NULL,
  test_code VARCHAR(32) NOT NULL,
  test_id VARCHAR(64) NOT NULL,            -- 产测盒 test_id，幂等键
  product_model VARCHAR(64) DEFAULT '',
  status VARCHAR(16) DEFAULT '',            -- completed/failed/stopped
  result VARCHAR(16) DEFAULT '',            -- pass/fail/risk
  aging_time INTEGER DEFAULT 0,             -- 秒
  loop INTEGER DEFAULT 0,
  reboot INTEGER DEFAULT 0,
  max_temp REAL,
  avg_temp REAL,
  module_summary JSONB DEFAULT '{}'::jsonb,
  fail_items JSONB DEFAULT '[]'::jsonb,
  ai_level VARCHAR(32) DEFAULT '',
  ai_summary TEXT DEFAULT '',
  source VARCHAR(32) DEFAULT 'product_test',
  summary_url TEXT DEFAULT '',              -- 成功归档（小）
  full_url TEXT DEFAULT '',                 -- 失败完整归档（大）
  summary_size BIGINT DEFAULT 0,
  full_size BIGINT DEFAULT 0,
  started_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  received_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE(test_code, test_id)
);
CREATE INDEX ix_aging_sn ON wo_sn_aging_history(device_sn);
CREATE INDEX ix_aging_wo ON wo_sn_aging_history(wo_id, received_at DESC);
```

## 3. 接口

### 3.1 上传老化历史元数据

```http
POST /public/test/{test_code}/aging/history
Content-Type: application/json
```
```json
{
  "test_id": "47b43448-fbb",
  "sn": "HQDZTE0BFABBE0000",
  "device_sn": "HQDZTE0BFABBE0000",
  "wo_no": "HQSN20261225001-ZB",
  "product_model": "SE13",
  "status": "completed",
  "result": "pass",
  "aging_time": 60,
  "loop": 0,
  "reboot": 0,
  "max_temp": 39.6,
  "avg_temp": 38.1,
  "module_summary": {"TPU": 9, "VPU_DECODER": 65},
  "fail_items": [],
  "ai_level": "PASS",
  "ai_summary": "…可选，规则/AI 结论…",
  "started_at": "2026-12-25T13:58:11+08:00",
  "finished_at": "2026-12-25T14:02:46+08:00"
}
```
响应：
```json
{"code":0,"data":{"history_id":"uuid","test_id":"47b43448-fbb","sn":"HQDZTE0BFABBE0000"}}
```
- 校验 SN/Device SN 属于该工单（与现有 aging 结果一致）；
- 同一 `test_id` 重复上传：更新元数据（幂等）；
- 若 `sn` 为空但工单是 Device-SN-only，用 `device_sn` 定位。

### 3.2 上传归档文件（summary / full）

```http
POST /public/test/{test_code}/aging/history/{history_id}/file
Content-Type: multipart/form-data
  file = 归档 zip（≤ 200MB；full 可能几十~几百 MB）
  kind = summary | full
```
响应：
```json
{"code":0,"data":{"url":"/uploads/aging_history/AX4C35AZ/HQDZTE0BFABBE0000/47b43448-fbb/full.zip",
                  "size":12345678,"kind":"full"}}
```
- 文件类型：zip（或 tar.gz），存盘后给静态 URL；
- 同名 kind 重传覆盖，旧文件可保留 `.bak`；
- 建议流式落盘，避免整包进内存。

### 3.3 查询老化历史（公开，供产测盒/联调）

```http
GET /public/test/{test_code}/aging/history?sn=&device_sn=&wo_no=&limit=50
```
```json
{"code":0,"data":{"items":[
  {"history_id":"...","sn":"...","device_sn":"...","test_id":"...",
   "status":"completed","result":"pass","max_temp":39.6,"ai_level":"PASS",
   "summary_url":"/uploads/...","full_url":"","received_at":"..."}
]}}
```

### 3.4 IDH 前端（登录态）查询接口

```http
GET /work-orders/{wo_id}/aging-history?sn=&device_sn=&page=&page_size=
GET /sn/{sn_id}/aging-history
```
返回同上，供 SN 详情页/工单详情页展示：
- 列表：时间、结果、时长、最高温度、AI 等级、SN/Device SN；
- 详情：模块摘要、失败项、AI 分析、下载 summary/full；
- 建议在「SN 产测历史」弹窗中新增「老化历史」tab。

## 4. 产测盒上传策略（已实现）

- 老化结束归档后调用：
  - **通过**：上传元数据 + `summary.zip`（平台 aging/syslog 日志 + meta + 设备 aging_summary）；
  - **失败**：上传元数据 + `full.zip`（含设备 `results/`、`logs/`、模块日志，按 365 天保留）；
- 上传成功后把 `summary_url/full_url` 写回本地记录 `idh_log_url/idh_sync_status=ok`；
- 上传失败写入 outbox（`data/aging_idh_outbox.json`），每 10 分钟按指数退避重试（5min 起，最多 6h），成功后自动移除；
- 元数据接口按 `test_id` 幂等：重复上传更新同一条记录，便于补传；
- 每台设备（SN/Device SN）都有一条记录，可按 SN 查询。

## 5. 验收用例（IDH）

| Case | 预期 |
|---|---|
| 上传通过记录 + summary | 返回 history_id/url；SN 可查到；summary 可下载 |
| 上传失败记录 + full | full_url 可下载；文件大小/内容正确 |
| 同一 test_id 重复上传 | 幂等更新，不产生重复 SN 历史 |
| SN 不属于工单 | 400，提示 SN 不匹配 |
| 文件超限/非 zip | 400 |
| 工单 Device-SN-only（SN 为空） | 用 device_sn 查询/上传成功 |
| 前端 SN 详情 | 显示老化历史列表、AI 等级、下载链接 |

## 6. 安全/运维

- 公开接口沿用产测码 + IP 限流；文件上传单独限额（并发/大小）；
- `/uploads/aging_history/...` 仅静态下载，禁止目录遍历；
- 归档含 SN/MAC，按租户隔离；清理策略由 IDH 侧配置（建议 summary 365 天、full 365 天或按容量）；
- 建议 IDH 记录 `source`，便于区分不同产测盒/版本。
