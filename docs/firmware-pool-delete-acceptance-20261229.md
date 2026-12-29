# 固件池删除功能只读验收（feature/firmware-pool-delete @ 4ca39ff）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/firmware-pool-delete-wt`，分支 `feature/firmware-pool-delete`，HEAD `4ca39ff`（基于 `3121c30` / 2.2.31，未部署/未 push；工作区干净）
- 改动范围（`git diff --stat 3121c30..4ca39ff`）：`backend/api/firmware_api.py`（+29）、`backend/services/firmware_manager.py`（+111）、`backend/tests/test_firmware_pool_delete.py`（+167）、`docs/firmware-pool-delete.md`（+51）、`frontend/src/views/FirmwareManageView.vue`（+51/-3）、`frontend/dist/**`（重建产物，含新 `FirmwareManageView-BypjCIsf.js` / `VD-eM3S5.css`）
- 性质：只读验收（未改代码/未部署/未 push/未碰现网固件池；服务层/API 在 `/media/.../fwdel_verify` 临时数据目录执行，前端 build 在 `/media/.../fwdel_build` 临时副本执行，均已清理）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | 服务层 `delete_pool_item` | **PASS（reason 未落审计为待修项）** | 正常删除/404/409/400/共享硬链接/审计 success+failed 实测全部符合；`reason` 参数被接收但未写入任何日志/返回值（仅 `operator` 入日志） |
| 2 | API `DELETE /api/v1/firmware/pool/{line}/{version}` | **PASS（1 项一致性风险：未检查 `enabled()`）** | 200/400/404/409 与 `_active_tasks` 409 实测正确；但 apply/clean/import 都有 `enabled()` 409 检查，delete 没有 |
| 3 | 原子性风险 | **存在（中风险，需修或接受）** | `archive.unlink()`+meta 删除先于 index DELETE；index 删除失败时接口报失败但文件已丢、索引残留、重试变 404；见第三节 |
| 4 | 前端 | **PASS（含 1 项小观察）** | 禁用条件/确认框/失败 detail/删除后 `load()` 刷新均具备；dist 含新 chunk 且重建结果逐字节一致；build 通过 |
| 5 | 回归 | **PASS** | `test_firmware_pool_delete.py` 7 passed；全量 backend **891 passed, 1 skipped**（2.2.31 基线 884 + 新增 7） |

## 二、分项证据与行号

### 1) 服务层 `delete_pool_item`（`backend/services/firmware_manager.py:1001–1102`）

- 校验：`valid_line` 1001/1013–1015、`valid_version` 1016–1018（`../etc`、`../v1.tgz`、`v1..2.tgz`、空串、`a/b.tgz` 实测均抛 `ValueError`）。
- 查找 archive：`_iter_archives(line)` 1019–1020（支持扁平与一级版本目录；临时 `.chunks/.parts/.incoming`、`*.part/.tmp` 不识别）；不存在 → 写 failed 审计 1021–1023 → `PoolItemNotFound`（1023）。
- 绑定版本：1025–1031 `line_config(line)["version"] == version` → 写 failed 审计 → `PoolDeleteConflict`；文件未删。
- 已 apply：1032–1038 `read_applied(line)["version"] == version` → 写 failed 审计 → `PoolDeleteConflict`；文件未删。
- 共享/硬链接：1041–1052 读取 `meta.shared_lines`、`_shared_file_paths(line, archive)`（同 inode 的其它线池文件及 `Firmware/<其它线>/tftp.tgz`）、`nlink`；`nlink > 1` 时把共享路径的线名补进 `shared_lines`。
- 删除动作：1062 `archive.unlink()`；1064–1068 `meta_path.unlink()`；1069–1076 `DELETE FROM firmware_pool_index WHERE line=? AND filename=?`（按 `line+filename`，而非 sha256）；`except` 1077–1083 写 failed 审计（`bytes_=removed_bytes`）并抛 `ValueError`。
- 返回：1089–1101 含 `line/version/removed_bytes/archive/shared_lines/shared_with/nlink/note/index_removed`。
- 审计：`add_log(..., "delete", "failed"/"success", bytes_=..., operator=..., source="manual", error=...)` 共 5 处（1021/1029/1036/1078/1086）；审计表 `firmware_apply_log` 无独立 `reason` 列（2245–2259），其它动作把 reason 放进 `error`（如 `share_version` 1758 `error=reason`、save_line_config 1252、apply 1842、dry_run 2135）；**delete 未把 `reason` 写入 `error`/`source`/返回值**（1101 行内 `reason` 仅出现在函数签名 1002 行，函数体无任何使用；实测传 `reason="cleanup-reason-XYZ"` 后 `fm.logs(10)` 全文搜索为 False）。

独立实测（临时 `Config.DATA_DIR/CFG_DIR`，不入现网）：
- 正常：`v1.0.0.tgz` 100B + meta + index → 删后 archive/meta 不存在、`fm.pool_index_items` 仅剩 `v1.0.1.tgz`、`oem_10.80.40.64.bin` / TFTP 根 `tftp.tgz` / 其它版本均保留；`removed_bytes=233`、`index_removed=1`；审计 `action=delete,status=success,operator=tester,version=v1.0.0.tgz,bytes=233,source=manual,error=""`。
- 不存在：`PoolItemNotFound("固件池里没有该版本: v9.9.9_nope.tgz")`，审计 `delete/failed, error=固件池里没有该版本`。
- 非法 line/version：均 `ValueError`（400 语义），不写审计。
- 绑定：`PoolDeleteConflict("版本 v2.0.0.tgz 正被 SE13 绑定，不能删除（请先解绑/修改配置）")`，文件仍在，审计 `delete/failed`。
- 已 apply：`PoolDeleteConflict("版本 v3.0.0.tgz 已 apply 到 SE13，不能删除（请先 clean/解除 apply）")`，文件仍在；删除 `.applied_version` 后可删。
- 共享（`os.link` 硬链接 SE13/SM13 同 inode）：返回 `shared_lines=["SM13"]`、`shared_with=[.../SM13/v4.0.0.tgz]`、`nlink=2`、`note="仍被其它线/路径共享: SM13；.../SM13/v4.0.0.tgz"`、`index_removed=1`；SE13 路径删除、SM13 文件仍在且 SM13 索引行保留；审计 `error` 含共享说明。用 `share_version` 生成共享（meta.shared_lines=['SE13','SM13']）再删 SE13：返回 `shared_lines=['SE13','SM13']`（**含本线自身**，为小瑕疵：note 写“仍被其它线/路径共享: SE13；SM13；...”），SM13 文件仍在。
- 嵌套目录布局（`firmware_pool/SE13/<dir>/v8.0.0.tgz`）：文件与 meta 删除，空目录保留（未 rmdir）。

### 2) API `DELETE /api/v1/firmware/pool/{line}/{version}`（`backend/api/firmware_api.py:453–479`）

- 453 `@router.delete("/pool/{line}/{version}")`，参数 `operator`/`reason` Query（455–456）。
- 400：非法 line（461–462）、非法 version（463–464）；`ValueError` 兜底 400（477–478）。
- 404：`PoolItemNotFound`（473–474）。
- 409：`PoolDeleteConflict`（475–476）；`_active_tasks(line)`（465–469，复用 39–62：interface_loop running/pausing/paused 且 test_type 含 line、production_loop running/pausing/paused/interrupted 且 line 匹配）。
- 200：`{"code": 0, "data": {...}}`（479）。
- 实测（FastAPI TestClient + 临时数据目录 + monkeypatch `_active_tasks`）：
  - `DELETE /pool/BAD!/v6.0.0.tgz` → 400 `产品线非法: BAD!`；
  - `DELETE /pool/SE13/v1..2.tgz` → 400 `版本名非法: v1..2.tgz`；
  - `DELETE /pool/SE13/nope.tgz` → 404 `固件池里没有该版本: nope.tgz`；
  - `DELETE /pool/SE13/v6.0.1.tgz`（绑定）→ 409 `版本 v6.0.1.tgz 正被 SE13 绑定，不能删除（请先解绑/修改配置）`；
  - `_active_tasks -> ["interface_loop:t1"]` → 409 `SE13 有运行中任务，暂不能删除：interface_loop:t1`，文件仍在；
  - 正常 → 200，返回 `code=0,data.version/removed_bytes/...`；删后 `GET /pool/SE13/v6.0.0.tgz` → 404 `固件版本不存在`；
  - 路径带编码斜杠 `/pool/SE13/v1%2F2.tgz` → 405 Method Not Allowed（路由不匹配，非 400，可接受）。
- 路由顺序：DELETE 453 在 GET 482 之前，方法不同无冲突；`GET /pool/resolve` 81 在 `GET /pool/{line}/{version}` 482 之前，未被遮蔽。
- **一致性观察（低-中）**：`post_apply` 308、`import_start` 361、`import_remote` 380、`post_clean` 435 都有 `if not firmware_manager.enabled(): raise 409`，而 `delete_pool_item` 没有 `enabled()` 检查（453–479）；即“固件版本管理”开关关闭时仍可 DELETE 删除池文件。文档 `docs/firmware-pool-delete.md:42` 写“与现有 apply/clean 一致，不增加额外权限模型”，与代码实际不一致（apply/clean 检查 enabled，delete 不检查）。

### 3) 原子性风险

- 代码顺序（1060–1083）：`archive.unlink()`（1062）→ `meta_path.unlink()`（1064–1068）→ 打开 index 连接并 `DELETE` + `commit`（1069–1076）；整个块在同一 `try` 中，失败写 failed 审计并抛 `ValueError`（1077–1083）。无临时改名/回收站/事务补偿。
- 实测（monkeypatch `_pool_index_conn` 抛 `sqlite3.OperationalError("simulated disk full")`）：
  - 返回 `ValueError("删除固件包失败: simulated disk full")`（API 400）；
  - **archive 与 meta 已被删除**（`exists=False`），index 行 `v5.0.0.tgz` **仍残留**；
  - 审计写 `delete/failed, bytes=163, error=删除固件包失败: simulated disk full`；
  - **重试**同版本 → `PoolItemNotFound`（404）+ 再写一条 failed 审计；用户从此无法通过接口重试清理索引。
  - 后续 `GET /pool/SE13` 由 `pool_items` 扫描真实文件，不会列出该版本；但 `resolve_pool_package` 只读索引（实查残留行 `inspect_state=unknown/identity=unknown` 时返回 `not_ready`；若残留行原本是 `identity=ok, eligible_auto=1`，resolve 理论上仍可返回 `ok` 指向已不存在文件，需 apply 阶段再失败）；`rebuild_pool_index` 不会自动清残留行。同上，若 `_pool_index_conn()` 本身失败（index.db 只读/磁盘满/被锁），同样进入“文件已删、索引仍在”的分裂状态。
- 现场影响：磁盘满/权限/DB 锁是小概率，但一旦发生，用户看到“删除失败”但压缩包已经没了、索引残留；重试 404；审计有 failed 记录可追；需要人工 `DELETE FROM firmware_pool_index` 或 `rebuild` 才能根治。

### 4) 前端 `frontend/src/views/FirmwareManageView.vue`

- 操作列宽 300→370（179），新增 danger/text「删除」按钮（189–196），外包 `el-tooltip`。
- 禁用条件 350–352：`!!row?.applied || (!!row?.version && row.version === cfg.version)`；tooltip 文案 354–360 分别提示已 apply 需先 clean、被当前线绑定需先解绑。与后端 409 两个拒绝条件对应；**运行中任务** 前端不预判（不显示 active_tasks 禁用），点击后由后端 409 detail 返回。
- 确认框 371–374：`ElMessageBox.confirm`，标题「确认删除固件包」，内容含 line、version、size_mb、共享信息（`row.shared_lines` / `row.shared_with`，字段确由 `pool_items` 978–981 返回），说明“删除压缩包、meta 与索引行；不影响 TFTP 根、其他版本与 oem_*”。
- 调用 378–380：`http.delete('/firmware/pool/<line>/<version>', { params: { operator: cfg.operator || '' } })`；**未传 `reason`**（输入框的 reason 在页面顶部，属于配置保存/apply；删除无原因输入框，接口 reason 参数空）。
- 成功 381–386：ElMessage 展示 version/removed_bytes/index_removed/note；若 `cfg.version === row.version` 清空（因按钮已禁用，正常不可达，仅并发兜底）；然后 `await load()` 同时刷新 pool/state/logs（270–284 一次取三样）。
- 失败 387–390：`e?.response?.data?.detail || e?.detail || e?.message || '删除失败'` 弹出后端 detail；注意 `api/http.ts` 响应拦截器在非 `silent` 时已先 `ElMessage.error(detail)`，catch 中再弹一次，会出现两次错误提示——与现有 apply/clean/saveConfig 的写法一致（既有行为，不新增问题）。
- 构建产物：`frontend/dist/index.html` 入口改为 `index-DVBb2gQ4.js`，新 chunk `FirmwareManageView-BypjCIsf.js`（含 `firmware/pool`、`确认删除固件包`、`该版本已 apply`、`该版本已被`、`只删除本线路径`、`删除失败`）与 `FirmwareManageView-VD-eM3S5.css`；旧 chunk 已删除，index js 内引用新 chunk 2 处。
- `npm run build`（临时副本 + 主仓 `frontend/node_modules` 符号链接，执行 `./node_modules/.bin/vite build`，即 package.json `"build": "vite build"`）：**✓ built in 6.16s**；与 worktree 已提交 `frontend/dist` `diff -rq` **完全一致（无差异）**。

### 5) 回归

- `PYTHONPATH=. python3 -m pytest backend/tests/test_firmware_pool_delete.py -q` → **7 passed, 798 warnings in 1.72s**。
- `PYTHONPATH=. python3 -m pytest backend/tests -q` → **891 passed, 1 skipped in 31.45s**（2.2.31 基线 884 + 7 项新增；上一分支 fc95cc9 全量 884 passed/1 skipped，无新增失败）。
- 测试覆盖：7 项覆盖正常删除、404、非法 400、绑定 409、apply 409、共享硬链接、API 200/400/404/409+`_active_tasks`；**未覆盖**：index 删除失败原子性、`reason` 审计、`enabled()` 开关、并发 apply 竞态。

## 三、风险清单

| 编号 | 级别 | 风险 | 证据 | 建议 |
|------|------|------|------|------|
| F1 | 中 | **原子性分裂**：archive/meta 先删、index 后删；index 删除/连接失败时报 400/失败但文件已丢失、索引残留、重试 404、resolve 可能引用已删文件（见上）；非原子且无可回滚 | 1060–1083；实测模拟 index 失败 | 调整顺序（先删 index 或在事务中最后删文件/失败回滚索引）或失败时降级为“文件已删仅索引清理失败”的明确结果并允许幂等重试清理索引 |
| F2 | 中 | **`reason` 未落审计**：接口/服务接收 `reason`，但函数体完全不使用，审计表也独立 `reason` 列缺失；其它动作（share/apply/attest）会把 reason 写 `error`/`source`，delete 不写 → 无法追溯删除原因 | 1002 签名，1101 无 reason；实测 `logs()` 全文无 `cleanup-reason-XYZ`；审计表 2245–2259 | 将 `reason` 写入 `add_log(..., error=reason or note)` 或 `source`（如 `manual:<reason>`），或加列；前端补删除原因输入（可选） |
| F3 | 中低 | **`enabled()` 开关未校验**：apply/clean/import 在功能开关关闭时 409，delete 不做检查，开关关闭也能删除池文件；与文档第 42 行“与 apply/clean 一致”不符 | api 308/361/380/435 有，453–479 无；docs 47 | 与 apply/clean 对齐加 `if not firmware_manager.enabled(): 409`，或明确文档写删除不受开关限制 |
| F4 | 中低 | **并发竞态**：`apply_version` 用 `_APPLY_LOCK` 串行，`delete_pool_item` 不加锁；`_active_tasks` 只查 interface_loop/production_loop 任务，不感知正在进行的 apply/dry_run 请求 → 管理员 A 删除版本时管理员 B 正 apply 该版本，apply 可能因 archive 消失失败 | apply 1767–1794（锁在 1794）、delete 1001–1102 无 `_APPLY_LOCK`；API 465 | delete 也获取 `_APPLY_LOCK`（或共享锁），或 apply 也登记为占用 |
| F5 | 低 | 共享包删除后，另一线的 meta `shared_lines` 仍包含已删线名（删除只删本线 meta，未更新其它线 meta）；若之后调用 `share_version` 会把已删线重新硬链接回来（resurrect），且其它线 `pool_items` 的 `shared_lines` 展示含已不存在的线 | 1041–1052 只读 meta，删除段 1060–1088 未改其它线 meta；`share_version` 1715–1744 用 union 重建 | 删除后更新其它共享线的 meta `shared_lines`（去掉本线），或说明现状 |
| F6 | 低 | `shared_lines` 返回值可能包含本线（用 `share_version` 的 meta 里 `shared_lines` 含自身），导致 `note` 写成“仍被其它线/路径共享: SE13；SM13；...”，提示不准确 | 实测 share 后删 SE13：`shared_lines=['SE13','SM13']` | 过滤掉 `line` 自身再拼 note（`[x for x in shared_lines if x != line]`） |
| F7 | 低 | 嵌套布局删除后空目录保留（未清理）；`index_removed=0` 不视为错误（索引缺失仍成功删文件，合理但无提示） | 实测 nested `dir still exists: True, dir contents: []` | 可选：删后清理空版本目录 |
| F8 | 低 | 前端删除无 `reason` 入参；删除失败时拦截器与 catch 双重 toast（重复提示，既有模式） | 378–380；`api/http.ts` 10–22 | 可选：删除确认框加原因输入；`silent: true` 或 catch 不重复弹（与现有页面一并统一） |
| F9 | 低 | API `DELETE /pool/SE13/v1%2F2.tgz` 返回 405 而非 400（编码斜杠不走路径参数）；`..` 已由 valid_version 400 拦截 | 实测 | 仅记录，安全（不遍历） |

## 四、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启、未碰现网固件池/板卡/IDH；未改主工作区文件；
- 服务层/API 实测使用临时 `Config.DATA_DIR/CFG_DIR`（`/media/.../fwdel_verify`）、前端 build 使用临时副本（`/media/.../fwdel_build`），完成后均已删除；pytest 使用夹具自带 `tmp_path` 隔离。
