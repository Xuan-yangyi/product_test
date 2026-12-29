# 固件池删除 R1/R2/R3/R5 最终复验（feature/firmware-pool-delete @ 4e0d2ee）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/firmware-pool-delete-wt`，分支 `feature/firmware-pool-delete`，HEAD `4e0d2ee`（基于 `56debd7`；未部署/未 push；工作区干净）
- 改动范围（`git diff --stat 56debd7..4e0d2ee`）：`backend/services/firmware_manager.py`（+125/-38）、`backend/tests/test_firmware_pool_delete.py`（+88）、`docs/firmware-pool-delete.md`（+18/-6）；前端未改（dist 仍为 56debd7 构建产物）
- 性质：只读复验（未改代码/未部署/未 push/未碰现网固件池；行为验证在 `/media/.../fwdel_verify3` 临时数据目录，前端 build 在 `/media/.../fwdel_build3` 临时副本，均已删除）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | R1 meta unlink best-effort + 孤立 meta 清理 | **PASS** | meta unlink 失败仍 200/success + warning，archive 与索引已删，`removed_bytes` 只算 archive；重试 404 分支清理孤立 meta 实测成功 |
| 2 | R2 共享清理不降级 identity / stale 分支 | **PASS（stale 分支存在风险，见 R2-S）** | 正常路径 SM13 identity 保持 `attested`、reasons 保留、`shared_lines=['SM13']`、warnings=[]；强制降级分支会还原 `shared_lines`（含已删 SE13，stale），后 `share_version` 会把 SE13 重新硬链接回来（实测） |
| 3 | R3 failed 审计带 reason | **PASS** | 不存在/绑定/已 apply/索引失败/文件失败 5 条路径实测均 `error="<reason>；<原错误>"`；文件失败 `bytes=0` |
| 4 | R5 `pool_index_items` shared_lines | **PASS** | 改读 `r[15]`（565）；实测 `shared_lines` 返回真实值，`imported_at`/`release_version`/`build_id`/`build_time`/`attest_by`/`attest_reason` 未偏移 |
| 5 | 回归 | **PASS** | `test_firmware_pool_delete.py` **17 passed**；全量 backend **901 passed, 1 skipped**（56debd7 897 + 4）；临时副本 `vite build` ✓ 6.12s，与提交 `frontend/dist` `diff -rq` 一致 |

## 二、分项证据与行号（`backend/services/firmware_manager.py`）

### 1) R1 PASS

- 删除顺序（1189–1230）：1189–1200 快照其它共享线 identity；1202–1215 删除 archive（`archive.unlink()` 1209；失败 1210–1215 写 failed 审计 `bytes_=0` + `_reason_msg` 并抛 `ValueError`）；1217–1229 meta 删除 best-effort：`meta_path.unlink()` 1226 成功才 `removed_bytes += msize`（1227），失败只 `warnings.append("删除 meta 失败（已忽略）: ...")`（1229）。
- 不存在分支 1133–1134：`_cleanup_orphan_meta(line, version)`（定义 1007–1019：`pool_root()/line.rglob(f"{version}.meta.json")` 逐个 unlink，忽略异常）后写 failed 审计（`_reason_msg("固件池里没有该版本", reason)`）再抛 `PoolItemNotFound`。
- 实测（临时目录，`Path.unlink` 对 meta 抛 `PermissionError`）：返回成功，`removed_bytes=100`（archive 100B；meta 未计入）、`warnings=["删除 meta 失败（已忽略）: .../v1.0.0.tgz.meta.json: meta busy"]`、`meta_warnings=[]`、`index_removed=1`；archive 已删、索引已空、meta 残留；审计 `status=success, bytes=100, error="R1-reason；删除 meta 失败（已忽略）: ..."`。恢复后再次 `delete_pool_item` 同版本 → `PoolItemNotFound`（404 语义），**meta 被 `_cleanup_orphan_meta` 清理（exists=False）**，审计 `status=failed, error="R1-retry；固件池里没有该版本"`。测试 282–311 覆盖同场景。

### 2) R2 PASS（正常路径）+ 待评估 stale 分支

- 快照：1189–1200 在 archive unlink 前（此时 `_shared_file_paths` 仍能看到本线与其它线的硬链接）用 `_identity_from_static(tline, tp)` 记录其它共享线 identity。
- 清理（`_clean_shared_meta_after_delete` 1043–1104）：
  - 1062–1076 计算 `new_shared`（去掉本线）并取 `before_ident`（优先快照）；
  - 1077–1089 若 `before_level in ("ok","attested")`，构造 `trial["identity"]=ident`（保留 level/reasons/attested_by/reason，并写入当前 `archive_size/archive_mtime`）与 `trial["identity_line"]=tline`；
  - 1092 `write_meta(tp, trial)` 持久化；1094–1095 重新 `_identity_from_static` 得 `after_level`；若 `rank(after) < rank(before)` → 1097 `write_meta(tp, meta)` 还原旧 meta（旧 `shared_lines` 含本线），并加 warning `保留 <线> shared_lines（清理会降级 identity <before>-><after>）`（1098–1102）；否则保留 trial。
- 正常路径实测（`share` 等价 meta：`shared_lines=['SE13','SM13']`、`shared_by/op`、`shared_reason/共用`，硬链接，identity 缓存无 `identity_line`）：删除 SE13 前 SM13 identity `attested` reasons `['shared_firmware(declared)']`；删除后 SM13 identity **仍 `attested`**、reasons 保留 `['shared_firmware(declared)']`、`shared_lines=['SM13']`、`identity_detail` 含 `archive_size/archive_mtime/identity_line='SM13'`、`attested_by='op'`、`reason='共用'`；`meta_warnings=[]`、`warnings=[]`；SM13 文件仍在、SE13 已删。测试 314–334 覆盖。
- **stale 分支（R2-S，中风险，需评估）**：强制让清理后 `_identity_from_static` 返回 `unknown`（monkeypatch 触发降级分支）实测：`warnings=["保留 SM13 shared_lines（清理会降级 identity attested->unknown）"]`，SM13 meta 被还原为旧 meta —— **`shared_lines` 仍为 `['SE13','SM13']`（含已删线 SE13）**；此时 `pool_items("SM13")` 显示 `shared_lines=['SE13','SM13']`、`shared_with` 为空（硬链接已断）；随后调用 `share_version("v5.0.0.tgz", ["SM13"])` 实测 **把已删除的 `firmware_pool/SE13/v5.0.0.tgz` 重新创建硬链接回来（created 列出该路径，SE13 resurrected=True）**，并把 `shared_lines` 恢复为 `['SE13','SM13']`。触发条件：清理后 identity 降级（如原 meta 无 identity 缓存、删除导致 `_shared_file_paths` 为空且 `shared_lines` 去掉本线后无声明共享/无 manifest line → unknown）。现场影响：SM13 仍能正常显示/使用，但 UI/返回的 `shared_lines` 含已删除的 SE13、后续共享/展示会“复活”已删线路径，可能与用户“已删”预期冲突。建议：还原时只保留“其它线自身的 shared_lines”（去掉已删本线）并同样持久化 identity 缓存，或在还原分支记录单独标记避免 share_version 复用；至少 warning 上报给前端/审计。

### 3) R3 PASS

- `_reason_msg(msg, reason)` 1001–1004：`f"{r}；{msg}" if r else msg`。
- 5 条 failed 路径均调用：不存在 1135、绑定 1145、已 apply 1153、索引失败 1186–1187、文件失败 1211–1214（`bytes_=0`）。
- 实测（每次传不同 reason）：
  - 不存在：`error="R3-notfound；固件池里没有该版本"`；
  - 绑定：`error="R3-bound；版本 v4.0.0.tgz 正被 SE13 绑定，不能删除（请先解绑/修改配置）"`；
  - 已 apply：`error="R3-applied；版本 v4.0.0.tgz 已 apply 到 SE13，不能删除（请先 clean/解除 apply）"`；
  - 索引失败：`error="R3-indexfail；删除固件池索引失败（文件未删，可重试）: db locked"`；
  - 文件失败：`error="R3-filefail；删除固件包文件失败（索引已删，可重试）: busy"`、`bytes=0`；随后重试 `index_removed=0` 删除成功。
- 测试 337–348 覆盖不存在/绑定两条；其余 3 条本次独立实测通过。

### 4) R5 PASS

- `pool_index_items` 552–578：565 `shared = json.loads(r[15] or "[]")`（SELECT 列序：0 id,1 line,2 sha256,3 filename,4 release_version,5 build_id,6 build_time,7 manifest,8 identity,9 inspect_state,10 inspect_error,11 eligible_auto,12 source,13 imported_by,14 imported_at,15 shared_lines,16 attest_by,17 attest_reason,18 last_used_at）。
- 实测（临时目录）：写入 `shared_lines=["SE13","SM13"]`、`release_version="rel-1"`、`build_id="bid-2"`、`build_time="bt-3"`、`attest_by="att-4"`、`attest_reason="att-r-5"` 后 `pool_index_items("SE13")` 返回：`shared_lines=['SE13','SM13']`、`imported_at='2026-12-29'`、`release_version='rel-1'`、`build_id='bid-2'`、`build_time='bt-3'`、`attest_by='att-4'`、`attest_reason='att-r-5'` —— 字段无偏移；测试 351–369 覆盖 shared_lines。
- 注意：`imported_at` 字段仍从 `r[14]` 取（正确，14 即 imported_at），未被本次改动影响。

### 5) 回归 PASS

- `PYTHONPATH=. python3 -m pytest backend/tests/test_firmware_pool_delete.py -q` → **17 passed, 801 warnings in 0.62s**（新增 4 项：282 R1 meta 失败+孤立清理、314 R2 shared identity、337 R3 failed reason、351 R5 index 列）。
- 全量 `PYTHONPATH=. python3 -m pytest backend/tests -q` → **901 passed, 1 skipped in 31.71s**（56debd7 897 + 4）。
- 前端：`git diff 56debd7..4e0d2ee -- frontend/` 无改动（dist 仍 `FirmwareManageView-CGKhH-NP.js` / `SVJLAkQY.css`）；临时副本 `vite build` ✓ 6.12s，与提交 `frontend/dist` `diff -rq` rc=0 一致。
- 正常删除/共享/锁/开关/F1–F6：本次复跑测试全部通过（正常删除 archive+meta+index 且其它版本/oem_*/TFTP 根保留；绑定/已 apply/不存在/索引失败/unlink 失败/F5/F6 清理与过滤均通过）；`py_compile` 通过。
- 文档 `docs/firmware-pool-delete.md` 已同步 R1/R2/R3 说明与 R4 已知风险（dry_run 不取锁）。

## 三、剩余风险清单

| 编号 | 级别 | 风险 | 证据 | 建议 |
|------|------|------|------|------|
| R2-S | 中 | **stale shared_lines 分支**：清理会降级 identity 时还原旧 meta，`shared_lines` 保留已删本线；后续 `share_version` 会重建已删线硬链接（实测 SE13 复活）；UI/返回展示含已删线；该分支会丢弃本次持久化的 identity 缓存 | 1095–1102；实测强制降级 + `share_version` 复活 | 还原时仅去掉本线并保留其它线 identity 缓存；或在 meta 加 `shared_removed_lines`/标记，`share_version` 不复活已删线；至少保证返回/UI 提示不一致 |
| R2-T | 低 | 还原分支把 `trial` 写过的 identity 缓存一并回滚（`write_meta(tp, meta)` 旧 meta 无缓存），若旧 meta 本来无 identity 仍会保持降级后状态（与清理前一致，非新降级，但无改善） | 1089–1097 | 同上，还原只回滚 `shared_lines` 不必回滚 identity 缓存 |
| O1 | 低 | R1 失败时 meta 残留 + `warnings`/审计有记录，但前端成功 toast 只显示 `note`，不显示 `warnings`（`FirmwareManageView.vue` 381–385 未拼 warnings）；用户可能不知 meta 残留，重试 404 时会顺带清理 | 1255 返回 `warnings`；前端未用 | 可选：前端 toast 拼 warnings，或文档说明 |
| O2 | 低 | `_cleanup_orphan_meta` 用 `rglob(f"{version}.meta.json")` 会清理该线池下任意嵌套目录同名孤立 meta（无 archive 时）；若同版本名在多目录异常存在会一并清理（当前布局无此情况） | 1007–1019 | 可接受，仅记录 |
| O3 | 低（既有） | R4 dry_run_apply 不取 `_APPLY_LOCK`/apply 预检查锁外（文档已注明本轮不改）；前端删除失败双 toast、无 reason 输入框；`_clean_shared_meta_after_delete` 写其它线 meta 失败仅 warning（best-effort） | docs/firmware-pool-delete.md:36；前轮报告 | 后续统一 |
| O4 | 低（既有观察） | 共享清理正常路径会把 SM13 的 identity 缓存写为 `identity_line='SM13'`、`shared_lines='["SE13","SM13"]'`（identity 内嵌 shared_lines 仍含已删线，仅展示用；顶层 `shared_lines` 已是 `['SM13']`） | 实测 R2 SM13 meta | 可选：同时更新 identity.shared_lines |

## 四、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启、未碰现网固件池/板卡/IDH；worktree 无改动；
- 服务层/API 实测使用临时 `Config.DATA_DIR/CFG_DIR`（`/media/.../fwdel_verify3`）、前端 build 使用临时副本（`/media/.../fwdel_build3`），完成后均已删除；pytest 使用夹具 `tmp_path` 隔离。
