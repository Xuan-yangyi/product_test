# v2.2.30 tag/push 只读核验 + IDH 老化多指标曲线（Phase 2）验收清单与首轮结果

- 日期：2026-12-29
- 执行：代码测试员（只读；未改代码、未部署、未重启、未 push）
- 对象：
  - product_test（主工作区 `feature/qt-main-parity`）：`5a3a4ff`、tag `v2.2.30`
  - IDH（`/media/cvitek2/martin.xuan/IDH_CRM/poe-team`）：`539480d`（Phase 2）+ `fe697ce`（docs），已部署 `idh-backend:539480d` / `idh-frontend:539480d`，alembic `e6a7b8c9d0e1`

## 1. v2.2.30 tag/push 只读核验（PASS）

`git ls-remote origin 'refs/heads/feature/qt-main-parity' 'refs/tags/v2.2.30*'`：

```
5a3a4ff18277440584b3624ec1f7045093581ec8	refs/heads/feature/qt-main-parity
8e983886d8657144a8b86c1b87c34e47445c2eec	refs/tags/v2.2.30
5a3a4ff18277440584b3624ec1f7045093581ec8	refs/tags/v2.2.30^{}
```

- 远端分支 = `5a3a4ff`（`chore(release): VERSION 2.2.30 (aging metrics Phase 1)`），本地 HEAD 同。
- `v2.2.30` 为 annotated tag（tag object `8e98388…`），解引用指向 `5a3a4ff`；Tagger `martin.xuan`，Date 2026-12-29 09:33:35 +0800。
- 只读执行，未动本地分支。

## 2. IDH Phase 2 验收清单

| # | 项 | 验证方法 | 期望 |
|---|---|---|---|
| A1 | 迁移/模型 | `alembic_version`；`wo_sn_aging_history` 列 `metrics_url`/`metrics_size` | `e6a7b8c9d0e1`，两列存在且默认 `''`/`0` |
| A2 | 后端单测 | `pytest backend/tests/test_aging_metrics.py backend/tests/test_aging_history.py` | 全 pass |
| A3 | 前端构建 | `npm run build-only`、`npm run type-check` | build 通过；type-check 新增文件无报错 |
| B1 | 新记录（归档含 `aging_metrics.jsonl.gz`） | 上传 summary/full 后看 `metrics_url`/`metrics_size`、metrics 接口 | 自动抽出独立 `metrics.jsonl.gz`；接口 `count` 正确 |
| B2 | 老记录（无独立 metrics，需从 summary/full 提取） | 对 `VTEST234 / 2d948b2d-788` 调 metrics 接口 | 首次访问提取并回写 `metrics_url`，返回 117 点；二次访问读文件 |
| B3 | 无 metrics 记录（老 zip 无 `aging_metrics.*`） | 对 `3f01d72e-663`（full.zip）、`AX4C35AZ / bf7f22b8-29c`（summary.zip）调接口 | 200、`count=0`、`data=[]`、`summary={}`、`metrics_url=""`、不写新文件不写库 |
| B4 | 坏行/空值/异常形状 | 独立脚本：坏 JSON 行、空行、`[]` 行、`thermal_c:null`、`fan_rpm:null`、`vdec` 多核、`venc`/`jpu` 对象 | 坏行跳过；空值保留为 null；vdec 多核求和；不抛异常 |
| B5 | downsample/max_points | `downsample` 0/1/10/11/2500/5000 点；接口 `max_points=5/10/5000/abc` | ≤max_points 且保留首末点；越界 422；`abc` 422 |
| B6 | 权限/租户隔离 | 无 token、错 tenant token、错 wo_id、错 history_id | 401 / 404 / 404 / 404（或 422） |
| B7 | 前端空态/图例 | `AgingMetricsChart.vue`：无数据 el-empty、有数据分组 6 图、图例/悬停/断线 | 无数据提示“没有可绘制指标”；有数据按温度/风扇/频率/电压/使用率/帧率分组 |
| B8 | summary 口径 | 对比产测 `/api/v1/tests/{id}/metrics` 与 IDH `summary` | 字段基本一致；差异仅记录（见 §4） |
| B9 | 部署后只读冒烟 | 容器镜像、health、`2d948b2d-788` 117 点、公网入口、前端 chunk 含“多指标曲线” | PASS |

## 3. 首轮执行结果（只读）

- A1：PASS —— 容器 `idh-backend:539480d` / `idh-frontend:539480d`；`alembic_version=e6a7b8c9d0e1`；`2d948b2d-788` 行 `metrics_url=/uploads/aging_history/VTEST234/VTSN26122300002/2d948b2d-788/metrics.jsonl.gz`，`metrics_size=6350`。
- A2：PASS —— 10 passed（`test_aging_metrics.py` 6 + `test_aging_history.py` 4）。
- A3：build PASS（`✓ built in 1.00s`）；`type-check` 33 条既有错误（`WorkOrderList.vue` 等，非 Phase 2 新增文件；`SnGeneration.vue`/`AgingMetricsChart.vue`/`production.ts` 0 条）。
- B1：PASS（代码路径 `_store_aging_archive` 上传即抽 metrics）。
- B2：PASS —— `GET /api/work-orders/11111111-2222-4333-8444-555555555555/aging-history/22f1a189-f082-4e6a-a6cd-b80969abb7a5/metrics?max_points=1000` → 200，`count=117`、`len(data)=117`、首点 `2026-12-29T09:04:10+08:00`（thermal `[55.0,54.3,51.0]`、fan 2506、cpu 2300、tpu 1900、cpu/tpu 930mV、`cpu_util=null`、`tpu_util=24`、fps 0），末点 `09:16:35`（thermal `[59.3,65.9,62.3]`、fan 2838、cpu_util 5.6、tpu_util 0）；`summary` temp min 51/max 70.1/avg 65.6、fan 2506–2987、cpu_util max 96.8/avg 93.4、tpu_util max 70/avg 31.4；`metrics_url` 已回写；zip 内 `aging_metrics.jsonl.gz` 117 行全部有效 JSON。
- B3：PASS —— `d29b63c4…`（full.zip 无 metrics）与 `c4d2546a…`（summary.zip 无 metrics）均 200、`count=0`、`summary={}`、`metrics_url=""`；目录与 DB 行均未变化（未写坏数据）。
- B4：PASS —— 2 个有效样本，坏行/空行/`[]` 跳过；`vdec` 多核 10+20=30；`venc` 5、`jpu` 7；空值保留 null。
- B5：PASS —— `11→10`（保留首 0 末 10）、`2500→1000`（首 0 末 2499）、`5000→1000`（首 0 末 4999）、`100→10`（首 0 末 99）；接口 `max_points=10` → 10 点；`5000` → 117 点；`5`/`abc` → 422。
- B6：PASS（基本）—— 无 token 401；错 tenant token 404；错 wo_id 404；**但非法 UUID 作为 `history_id`（如 `2d948b2d-788`）→ 500 Internal Server Error**（见 §4）。
- B7：静态审阅 PASS（空态 el-empty、6 组图、图例、悬停读数、空值断线、单点圆点）。
- B9：PASS —— 公网 `123.56.73.173:8081/api/health` 200 `{"status":"ok"}`、`/` 200；前端 `assets/index-Cwo4ukov.js` 引用，chunk `SnGeneration-Dp04e82t.js` 含“多指标曲线”；近 30 分钟 backend 日志 `aging-history/.../metrics` 仅 1 次 500（即下表非法 UUID 探针）。

## 4. 发现/观察（不阻塞，建议修）

1. **metrics 接口对非法 `history_id`（非 UUID）返回 500**：`GET .../aging-history/2d948b2d-788/metrics`（用 test_id 误当 history_id）→ asyncpg `ValueError: invalid UUID '2d948b2d-788'` → 500。前端传的是 `h.history_id`（完整 UUID），正常页面不会触发；但手工访问/脚本误用会 500。建议接口先校验 UUID（400/404）或把 `history_id` 解析失败统一 404。（同类问题 `wo_id` 也是 UUID 类型，但路径中 wo_id 走查询条件，实测错 wo_id 返回 404。）
2. **summary 口径与产测 /metrics 有细微差异**：IDH 的 `temp` 无 `last` 字段；`cpu_util/tpu_util` 多了 `min`、`venc/vdec/jpu` 多了 `min`，且有 `cpu_mv/tpu_mv`。前端只按 max/avg 展示，不影响曲线；文档“口径与产测 /metrics 一致”建议改为“字段兼容、略有扩展”。
3. **type-check 33 条既有错误**（`WorkOrderList.vue` 等）与本次无关，但 `npm run type-check` 整体非绿，建议后续单列。
4. **B1 新记录上传路径**：本次只读验收未新建上传；代码路径（`_store_aging_archive` 中 kind=summary/full 自动抽 `aging_metrics.jsonl.gz`，kind=metrics 直传转 gzip）已审阅，待后续有真实上传时再确认落盘与 `metrics_url`。
5. 题外观察：`3f01d72e-663` 的 `full.zip` 旁有历史遗留 `full.zip.bak`（非本次引入）。

## 5. 复跑命令

```bash
# 1) product_test tag/push
git ls-remote origin 'refs/heads/feature/qt-main-parity' 'refs/tags/v2.2.30*'
# 2) IDH 后端单测
cd /media/cvitek2/martin.xuan/IDH_CRM/poe-team && PYTHONPATH=backend backend/venv/bin/python -m pytest backend/tests/test_aging_metrics.py backend/tests/test_aging_history.py -q
# 3) IDH 前端构建
cd frontend && npm run build-only
# 4) 只读接口（token 由 backend/venv 本地签发，factory_admin）
curl -s -H "Authorization: Bearer $TOK" "http://123.56.73.173:8081/api/work-orders/11111111-2222-4333-8444-555555555555/aging-history/22f1a189-f082-4e6a-a6cd-b80969abb7a5/metrics?max_points=1000"
```
