# 固件池删除 F1–F6 复验（feature/firmware-pool-delete @ 56debd7）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/firmware-pool-delete-wt`，分支 `feature/firmware-pool-delete`，HEAD `56debd7`（基于 `4ca39ff`；未部署/未 push；工作区干净）
- 改动范围（`git diff --stat 4ca39ff..56debd7`）：`backend/api/firmware_api.py`（+5）、`backend/services/firmware_manager.py`（+161/-63）、`backend/tests/test_firmware_pool_delete.py`（+112）、`docs/firmware-pool-delete.md`（+18/-6）、`frontend/src/views/FirmwareManageView.vue`（+1/-1）、`frontend/dist/**`（重建产物）
- 性质：只读复验（未改代码/未部署/未 push/未碰现网固件池；行为验证在 `/media/.../fwdel_verify2` 临时数据目录，前端 build 在 `/media/.../fwdel_build2` 临时副本，均已删除）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | F1 原子顺序 | **PASS（附 1 项新发现风险 R1：meta unlink 失败）** | 索引失败→文件全保留、重试成功；archive unlink 失败→索引已删、文件保留、重试 `index_removed=0` 成功；不会出现“索引残留但文件已删”。但 **archive unlink 成功、meta unlink 失败会留孤立 meta、接口报失败、重试 404** |
| 2 | F2 reason 审计 | **PASS（成功路径）；失败路径未写 reason（低风险）** | 成功 `error=reason；note；meta_warnings`；前端 DELETE 携带 `reason=UI 手动删除`。失败审计（索引/文件/冲突/不存在）不含 reason |
| 3 | F3 enabled 409 | **PASS** | 开关关闭 DELETE → 409「固件版本管理未启用…」，文件未删 |
| 4 | F4 并发锁 | **PASS（实测阻塞）** | delete 全程 `with _APPLY_LOCK`（1060）；实测持锁期间 delete 线程阻塞、archive 仍在，释放后完成；测试 237–257 真实阻塞（join(0.2) 未完成 + 解锁后完成），非仅源码断言（另有 `inspect.getsource` 断言）。注意 `dry_run_apply` 不加锁 |
| 5 | F5/F6 共享清理与自线过滤 | **PASS（附 2 项副作用风险）** | 其它线 meta `shared_lines` 移除本线、返回/note 不含本线、测试 260–273 通过；但 **其它线包 identity 会从 attested 降为 unknown**，且清理后其它线若仍持硬链接，其 `_shared_file_paths` 为空 → 失去声明共享身份（见 R2） |
| 6 | 回归 | **PASS** | `test_firmware_pool_delete.py` **13 passed**；全量 backend **897 passed, 1 skipped**（4ca39ff 891 + 新增 6）；前端 build ✓ 6.03s 且与提交 dist `diff -rq` 完全一致；正常删除/TFTP 根/`oem_*`/其它版本不受影响 |

## 二、分项证据与行号

### 1) F1（`backend/services/firmware_manager.py:1039–1165`）

- 锁：1060 `with _APPLY_LOCK:` 包住“查 archive/校验绑定/已 apply/删索引/删文件/写审计/清理共享 meta”，缩进至 1165 返回。
- 索引先删：1099–1115 `_pool_index_conn()` → `DELETE FROM firmware_pool_index WHERE line=? AND filename=?`（1105）→ `commit`（1107）；失败 1108–1115 写 `delete/failed` 审计（`error="删除固件池索引失败（文件未删，可重试）: ..."`）并 `raise ValueError`；此时 archive/meta 未动。
- 文件后删：1117–1138 `archive.unlink()`（1124）→ `meta_path.unlink()`（1130）；失败 1131–1137 写 failed 审计（`bytes_=removed_bytes`、`error="删除固件包文件失败（索引已删，可重试）: ..."`）并抛 `ValueError`。
- 实测（临时目录）：
  - **A 索引失败**（`_pool_index_conn` 抛 `RuntimeError("db locked")`）：`ValueError("删除固件池索引失败（文件未删，可重试）: db locked")`；archive/meta 仍在、索引仍在、审计 `delete/failed`；恢复后重试 `index_removed=1`、archive 已删、成功审计 `error=reason`。**无“索引残留文件已删”**。
  - **B archive unlink 失败**（`Path.unlink` 对 archive 抛 `PermissionError`）：`ValueError("删除固件包文件失败（索引已删，可重试）: busy")`；索引已空、archive/meta 保留、审计 `delete/failed bytes=50`；恢复后重试 `index_removed=0`、archive 删除成功。
  - **C 额外项（R1）**：archive unlink 成功、meta unlink 抛 `PermissionError("meta busy")`：抛 `ValueError("删除固件包文件失败（索引已删，可重试）: meta busy")`；**archive 已被删除，meta 孤立残留（存在），索引已删除**；审计 `delete/failed bytes=193`（含未删掉的 meta 大小，`removed_bytes` 统计偏大）；重试同版本 → `PoolItemNotFound`（404）+ 审计 `delete/failed 固件池里没有该版本`；**孤立 meta 无任何清理路径**（`_iter_archives` 只认 archive 后缀，`rebuild_pool_index` 不删 meta）。
  - 说明：C 的数据库状态是“索引已删、archive 已删、meta 残留”，不是“索引残留但文件已删”，但接口误报失败、重试 404、meta 永久残留。

### 2) F2 reason 审计

- 成功审计 1147–1152：`full_error = "；".join([reason, note, *meta_warnings])` → `add_log(..., error=full_error)`；实测 `reason="UI 手动删除"` → `logs(1)[0]["error"] == "UI 手动删除"`；共享时实测 `R-share；仍被其它线/路径共享: SM13；...`。
- 前端 378–380：`{ params: { operator: cfg.operator || '', reason: 'UI 手动删除' } }`（`FirmwareManageView.vue`）；新 dist `FirmwareManageView-CGKhH-NP.js` 含 `UI 手动删除` 1 处。
- API 470–475 透传 `operator`/`reason` 到服务层（API 实测 200 且审计 `UI 手动删除`）。
- **失败路径未含 reason**：不存在 1064–1068、绑定 1074–1079、已 apply 1081–1086、索引失败 1111–1114、文件失败 1133–1136 的 `failed` 审计 error 只有固定文案/异常（实测 `reason="R-index"` 的索引失败日志只有 `删除固件池索引失败（文件未删，可重试）: db locked`，无 `R-index`）→ 失败删除的原因不可追溯（低风险）。

### 3) F3 enabled 409（`backend/api/firmware_api.py:465–469`）

- 实测 `fm.set_enabled(False)` + `DELETE /api/v1/firmware/pool/SE13/v6.0.0.tgz` → **409** `{"detail":"固件版本管理未启用（firmware.version_management.enabled=false），请先打开开关再删除"}`；文件未删（`_make_pkg` 后未进入服务层）。顺序在 400 校验（460–464）之后、`_active_tasks`（470）之前。
- 测试 171–176 `test_api_delete_pool_item_disabled_409` 覆盖。

### 4) F4 并发锁

- 服务层 1060 `with _APPLY_LOCK:`（锁定义 41）；apply 1856 同在 `_APPLY_LOCK`；`grep _APPLY_LOCK` 仅 41/1060/1856。
- 实测：主线程持有 `_APPLY_LOCK`，启动 delete 线程 + 另一 acquire 线程 → 0.3s 后两者均未完成、archive 仍在；释放后 delete 先完成、archive 删除、另一线程随后获取锁。delete 线程阻塞真实发生。
- 测试 237–257 `test_delete_uses_apply_lock`：`inspect.getsource` 断言 `with _APPLY_LOCK:`（242）；持锁后 `t.join(0.2)` 断言未完成且文件仍在（250–253），释放后完成（256–257）——**真实阻塞验证**。
- 残留：`dry_run_apply`（2144 起）不取 `_APPLY_LOCK`，只做解压/校验不碰 TFTP 根，但会读 archive；delete 持锁期间 dry_run 若并发读到已删 archive 会报 `池内压缩包不存在`/解压失败（轻微，非破坏）。apply 中 `pool_items` 与 `is_file` 检查在锁外（1846–1855），若 delete 先删则 apply 在锁内 `_measure_identity` 读 archive 失败（已有 400/错误处理，不会写坏 TFTP 根）。属可接受，仅记录。

### 5) F5/F6

- F6：1085–1086 `shared_lines` 过滤本线（大小写不敏感）、1097 二次过滤；1090–1095 追加 `shared_with` 的线名跳过本线；测试 260–273 `test_delete_cleans_other_line_shared_meta_and_filters_self` 通过。
- F5：`_clean_shared_meta_after_delete` 1001–1036：对 `shared_with` 路径 + 全池同名其它线 archive 的 meta 去掉本线（1027–1033）；实测（`share_version` SE13+SM13 后删 SE13）：返回 `shared_lines=['SM13']`、`note="仍被其它线/路径共享: SM13；.../SM13/v8.0.0.tgz"`、`meta_warnings=[]`；SM13 meta 由 `['SE13','SM13']` 变 `['SM13']`；SE13 文件删除、SM13 文件仍在。
- 副作用（R2）：清理后 SM13 的包 `pool_items` 中 `identity` 从 `attested` 降为 `unknown`（实测 before attested → after unknown）：`_identity_from_static`（1713–1746）在 `shared_lines` 去掉 SE13 后不再命中 `shared_declared`，缓存又因 `identity_line` 不匹配/缺失失效。若后续该线要 apply，会要求 `allow_unverified + reason`；若现场依赖共享声明的 attested 自动放行，行为会变。建议：清理 meta 时保留其它线自身仍共享的语义，或在删除前提示；至少在文档注明。
- 另观察（既有，非本 commit）：`pool_index_items` 546–578 读 `shared_lines` 用 `r[14]`（实际 SELECT 第 15 列 index 15 才是 shared_lines，r[14] 是 `imported_at`），实测 SM13 索引行 `shared_lines` 永远返回 `[]`；与本轮删除无直接关系，仅记录。

### 6) 回归

- `PYTHONPATH=. python3 -m pytest backend/tests/test_firmware_pool_delete.py -q` → **13 passed, 801 warnings in 0.60s**（新增 6 项：disabled 409、索引失败重试、unlink 失败重试、reason 审计、锁阻塞、共享清理+自线过滤）。
- 全量 `PYTHONPATH=. python3 -m pytest backend/tests -q` → **897 passed, 1 skipped in 31.64s**（4ca39ff 全量 891 + 6）。
- 前端：临时副本 `vite build` ✓ built in 6.03s；与 worktree 已提交 `frontend/dist` `diff -rq` **一致（rc=0）**；新 chunk `FirmwareManageView-CGKhH-NP.js` 含 `firmware/pool`、`UI 手动删除`；`index-CtqPD99e.js` 引用它；旧 chunk 已删。
- 正常删除/TFTP 根/`oem_*`/其它版本：实测 `v9.0.0.tgz` 删除后 `v9.0.1.tgz`、`oem_10.80.40.64.bin`、TFTP 根 `tftp.tgz` 保留；索引只剩 `v9.0.1.tgz`；审计 `delete/success operator=op error=UI 手动删除`。
- Python 语法 `py_compile` 通过；`git status` 干净（仅未跟踪文件由主仓其它目录 `artifacts/`、`reports/` 引起，worktree 本身无改动）。

## 三、剩余风险清单

| 编号 | 级别 | 风险 | 证据 | 建议 |
|------|------|------|------|------|
| R1 | 中低 | **meta unlink 失败场景**：archive 已删、meta 孤立残留、索引已删，接口报 `ValueError`（400）失败，重试 `PoolItemNotFound` 404，孤立 meta 永不清理；审计 `bytes` 把未删的 meta 大小算进 `removed_bytes`（193 含 meta） | 1124–1137；实测 C | 把 meta unlink 单独 try/except：失败时记 warning 并尝试继续/返回成功（文件主体已删），或重试逻辑允许“archive 不存在但 meta 存在”时清理 meta；`removed_bytes` 只统计实际删掉的文件 |
| R2 | 中低 | **F5 清理使其它线包的 identity 降级**：其它线 meta `shared_lines` 去掉本线后，`_identity_from_static` 不再判 `attested`，`pool_items` 显示 `unknown`（实测 attested→unknown）；若该线随后 apply 需 `allow_unverified+reason` 或重新 attest；共享语义/审计残留（`shared_reason/shared_by` 仍在）可能误导 | 1001–1036 清理只改 `shared_lines`；`_identity_from_static` 1713–1746；实测 D/v8 | 清理后为其它线补写/刷新其自身 identity（或保留“共享已解除但原 identity 有效”的判定）；至少在文档/删除提示中说明 |
| R3 | 低 | **失败审计未记录 reason**：不存在/绑定/已 apply/索引失败/文件失败的 failed 审计 `error` 只有原因文案或异常，不含请求 `reason`；成功才写入 `full_error` | 1064–1114、1131–1136；实测索引失败带 reason 未落审计 | 失败路径也拼接 `reason`（如 `reason；msg`），或按现有 `source` 约定携带 |
| R4 | 低 | **dry_run_apply 未持 `_APPLY_LOCK`**：与 delete 并发时可能读到已删 archive 报“池内压缩包不存在/解压失败”；apply 的 pool_items/is_file 检查在锁外（1846–1855），delete 先跑会让 apply 锁内 `_measure_identity` 失败（有错误处理，不写坏 TFTP 根） | 2144 起；1846–1856 | 可选：apply 预检查也放入锁内或 dry_run 加共享读锁；现场影响小 |
| R5 | 低（既有观察） | `pool_index_items` 读取 `shared_lines` 列偏移错（r[14] 实为 imported_at），索引行 `shared_lines` 恒为 `[]`；不影响本次删除，但会掩盖共享信息 | 552–578 | 另单修为 r[15]（与本 commit 无关） |
| R6 | 低 | `_clean_shared_meta_after_delete` 遍历全池同名 archive 的 meta，具有 side-effect 写其它线文件；写入失败只进 `meta_warnings` 并拼接审计，删除仍成功（符合 best-effort 设计）；若 meta 只读会留下 `shared_lines` 含本线（旧问题） | 1001–1036、1145–1150 | 可接受；如需强一致可改失败回滚，但现场不建议让删除因 meta 写失败而失败 |
| R7 | 低 | 前端删除失败仍双 toast（拦截器+catch），已有模式；删除无 reason 输入框（固定“UI 手动删除”）；运行中任务仍不预判禁用 | 380/387–390；前轮 F8 | 可选后续统一 |

## 四、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启、未碰现网固件池/板卡/IDH；worktree 无改动；
- 服务层/API 实测使用临时 `Config.DATA_DIR/CFG_DIR`（`/media/.../fwdel_verify2`）、前端 build 使用临时副本（`/media/.../fwdel_build2`），完成后均已删除；pytest 使用夹具 `tmp_path` 隔离。
