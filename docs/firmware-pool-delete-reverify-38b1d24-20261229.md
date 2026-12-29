# 固件池删除 R2-S/R2-T 最终复验（feature/firmware-pool-delete @ 38b1d24）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/firmware-pool-delete-wt`，分支 `feature/firmware-pool-delete`，HEAD `38b1d24`（基于 `4e0d2ee`；未部署/未 push；工作区干净）
- 改动范围（`git diff --stat 4e0d2ee..38b1d24`）：`backend/services/firmware_manager.py`（+33/-13）、`backend/tests/test_firmware_pool_delete.py`（+78）、`docs/firmware-pool-delete.md`（+9/-4）、`frontend/src/views/FirmwareManageView.vue`（+3/-1）、`frontend/dist/**`（重建产物）
- 性质：只读复验（未改代码/未部署/未 push/未碰现网固件池；行为验证在 `/media/.../fwdel_verify4`、`/media/.../fwtmp_chk` 临时数据目录，前端 build 在 `/media/.../fwdel_build4` 临时副本，均已删除）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | 强制降级场景 | **PASS** | 删 SE13 后 SM13 `shared_lines=['SM13']`（不含 SE13）；identity 缓存写回后 `pool_items` 显示 `attested`；再次 `share_version(v,[SM13])` 返回 `shared_lines=['SM13']`、`created=[]`、SE13 路径不存在（不复活）；warning 按新文案记录 |
| 2 | 原 meta 无 identity 缓存真实路径 | **PASS** | 真实 `_identity_from_static`：清理后 meta `shared_lines=['SM13']`、`identity={level:attested, reasons:['shared_firmware(declared)'], archive_size/archive_mtime, ...}`、`identity_line='SM13'`；`pool_items` identity=`attested`；`share_version` 不复活 SE13 |
| 3 | 正常/无共享删除、R1/R3/R5、锁/开关、F1–F6 回归 | **PASS** | 正常共享删除：SM13 identity 仍 `attested`、reasons 保留、warnings=[]、SM13 文件仍在；无共享删除：`removed_bytes=143`、`index_removed=1`、warnings=[]；R1 meta best-effort + 重试清理、R3 failed reason、R5 列读取经测试/实测保持；20 单测 + 904 全量通过 |
| 4 | 孤立 meta 清理范围 | **PASS** | `_cleanup_orphan_meta`（1007–1030）只清目标线 `pool_root()/line` 下扁平 `version.meta.json` 与一级子目录 `version.meta.json`；实测扁平/一级删、两级嵌套保留、其它线 `SM13` 同名声保留；404 分支同样只清目标线 |
| 5 | 前端 warnings toast、dist/build、20 passed、全量 | **PASS** | `FirmwareManageView.vue` 382–386 拼 `warnings`（`；注意：...`）；新 dist `FirmwareManageView-CfrEk30_.js` 含 `注意：`；临时副本 `vite build` ✓ 6.20s 与提交 dist `diff -rq` 一致；`test_firmware_pool_delete.py` **20 passed**；全量 backend **904 passed, 1 skipped** |

## 二、分项证据与行号（`backend/services/firmware_manager.py`）

### 1) 强制降级场景 PASS

- 代码：`_clean_shared_meta_after_delete` 1058–1128：1097–1112 用 `before_ident`（快照）构造 `trial`（`shared_lines=new_shared`、`identity=before_ident` 冻结 level/reasons/size/mtime、`identity_line=tline`），`wrote_cache=True` 后 `write_meta(tp, trial)`（1112）；1115–1124 重算 `after_level` 发现降级时不再还原旧 meta，而是保留 `trial`（若 `wrote_cache` 再写一次 1119–1120）并追加 warning `"{tline} shared_lines 已移除 {line}，但 identity {before}->{after}（保留 shared_lines 变更）"`（1121–1124）。
- 实测（monkeypatch `_identity_from_static` 在清理后返回 `unknown` 强制降级）：
  - 返回 `warnings=["SM13 shared_lines 已移除 SE13，但 identity attested->unknown（保留 shared_lines 变更）"]`、`meta_warnings` 同；
  - SM13 meta：`shared_lines=['SM13']`、`identity.level='attested'`、`identity_line='SM13'`；
  - `pool_items("SM13")` identity=`attested`、`shared_lines=['SM13']`；
  - `share_version("v1.0.0.tgz", ["SM13"])` → `shared_lines=['SM13']`、`created=[]`、`SE13 exists=False`（**不再复活已删线**）。
- 提前引用：1115 分支内 `write_meta(tp, trial)` 虽又写一次但内容与 1112 相同（无额外副作用）。

### 2) 原 meta 无 identity 缓存真实路径 PASS

- 实测（meta 仅 `{"shared_lines":["SE13","SM13"]}`，硬链接，不 monkeypatch）：
  - 删除前 `pool_items("SM13")` identity=`attested`（shared 声明命中）；
  - `delete_pool_item("SE13", "v2.0.0.tgz", reason="real")` 后 SM13 meta：`shared_lines=['SM13']`、`identity.level='attested'`、`identity.reasons=['shared_firmware(declared)']`、`archive_size=40`、`archive_mtime=<file mtime>`、`identity_line='SM13'`；
  - 删除后 `pool_items("SM13")` identity=`attested`、`shared_lines=['SM13']`、`warnings=[]`；
  - `share_version("v2.0.0.tgz", ["SM13"])` → `shared_lines=['SM13']`、`created=[]`、`SE13 exists=False`。
- 说明：`before_ident` 来自删除前 1189–1200 快照；缓存写回后 `_cached_identity`（size/mtime/identity_line 匹配）命中，因此即使 `shared_lines` 去掉 SE13、硬链接断开，identity 仍保持 `attested`。

### 3) 回归 PASS

- 正常共享（`share_version(SE13,SM13)` 后删 SE13）：返回 `shared_lines=['SM13']`、`shared_with=[.../SM13/v4.0.0.tgz]`、`note="仍被其它线/路径共享: SM13；..."`、`warnings=[]`；SM13 meta `shared_lines=['SM13']`、SM13 `pool_items` identity=`attested`、reasons=`['shared_firmware(declared)']`、SM13 文件仍在、SE13 已删。
- 无共享删除：`removed_bytes=143`、`index_removed=1`、`shared_lines=[]`、`note=''`、`warnings=[]`、archive 已删。
- R1：meta unlink 失败仍成功 + `warnings=["删除 meta 失败（已忽略）: ..."]`、`removed_bytes=20`（仅 archive）；重试 404 清孤立 meta（已验证新 `_cleanup_orphan_meta` 仍清）。
- R3：`_reason_msg` 1001–1004；五条 failed 路径带 reason（上一轮已测，本轮未改，pytest 337–348 仍通过）。
- R5：`pool_index_items` 565 读 `r[15]`（本轮未改，pytest 351–369 通过）。
- 锁/开关/F1–F6：`with _APPLY_LOCK:` 1152 仍在（`grep _APPLY_LOCK` 仅 41/delete 1152/apply 1973）；API `enabled()` 465–469、`_active_tasks` 470 未改；F1 索引先删/文件后删、F5/F6 过滤、共享清理测试（44–368）全过。
- `py_compile` 通过（本轮未单独跑，pytest 导入即通过）。

### 4) 孤立 meta 清理范围 PASS

- `_cleanup_orphan_meta`（1007–1030）：`meta_name=f"{version}.meta.json"`（1013）；只检查 `root / meta_name`（扁平，1017）与 `root` 一级子目录 `d / meta_name`（1020–1025，跳过 `.` 开头与 `_is_temp_name`），不递归；unlink 异常忽略（1027–1028）。
- 实测：`SE13/v3.0.0.tgz.meta.json`（扁平）删除、`SE13/vdir/v3.0.0.tgz.meta.json`（一级目录）删除、`SE13/other/deep/v3.0.0.tgz.meta.json`（两级嵌套）**保留**、`SM13/v3.0.0.tgz.meta.json`（其它线）**保留**；经 `delete_pool_item` 404 分支同版本 `SE13/v3.0.1.tgz.meta.json` 删除、其它线不受影响。测试 428–452 `test_r2t_orphan_meta_cleanup_only_target_line_same_name` 同场景。
- 注意：一级版本目录布局下若该目录本身是归档目录（里面只有 `version.meta.json` 无 archive，属于孤立残留）会被清；与文档“扁平与一级版本目录两种布局，不递归”一致。

### 5) 前端与测试 PASS

- `frontend/src/views/FirmwareManageView.vue` 382–386：
  `const warns = Array.isArray(d?.warnings) ? d.warnings : []`（382）；
  toast = 原成功文案 + `note` + `(warns.length ? "；注意：" + warns.join('；') : '')`（386）。
- dist：`FirmwareManageView-CfrEk30_.js` 含 `注意：`（grep 命中）；旧 chunk 已删；`index-VbwL3RKi.js` 引用新 chunk；临时副本 `vite build` ✓ **built in 6.20s**，与 worktree `frontend/dist` `diff -rq` **rc=0 一致**。
- pytest：`backend/tests/test_firmware_pool_delete.py` **20 passed**（新增 3 项：370 R2-S、399 R2-T 强制降级、428 孤立 meta 范围）；全量 `backend/tests` **904 passed, 1 skipped in 31.60s**（4e0d2ee 901 + 3）。
- 文档 `docs/firmware-pool-delete.md` 已同步 R2-S/R2-T 说明与孤立 meta 范围（第 25–35 行附近）。

## 三、剩余风险（均为低）

| 编号 | 级别 | 风险 | 证据/说明 | 建议 |
|------|------|------|-----------|------|
| S1 | 低 | 强制降级 warning 文案写“identity attested->unknown”，但实际 `before_ident` 已写回并持久化，`pool_items` 仍为 `attested`（warning 的 before->after 是“未缓存时的重算结果”，与实际最终状态不一致，易让排障误以为 identity 真的降级） | 1115–1124；实测 warning 与最终 `attested` 并存 | 文案可改为“重算降级已由缓存兜底（缓存 level=attested）” |
| S2 | 低（既有） | `identity` 缓存内嵌的 `shared_lines` 仍为旧 `['SE13','SM13']`（顶层 `shared_lines` 已是 `['SM13']`）；`identity_detail` 展示可能看到旧 shared_lines；仅展示/审计用，不影响过滤/复活 | 实测 meta：`identity.shared_lines=['SE13','SM13']`，顶层 `['SM13']` | 可选：写缓存时同步更新 `ident["shared_lines"]=new_shared` |
| S3 | 低（既有） | R4：`dry_run_apply` 不取 `_APPLY_LOCK`、apply 部分预检查在锁外（文档第 36 行已注明本轮不改） | 前轮报告 | 后续统一 |
| S4 | 低（既有） | 前端删除失败仍双 toast（拦截器+catch）；删除无 reason 输入框（固定 `UI 手动删除`）；运行中任务仍不预判禁用 | 前轮报告 | 可选后续统一 |
| S5 | 低（既有） | `_clean_shared_meta_after_delete` 遍历 `shared_with` 及各池同名 archive 写其它线 meta，失败仅 warning（best-effort）；`_cleanup_orphan_meta` 一级目录布局下若存在版本目录内无 archive 仅 meta 会清（属孤立残留） | 1007–1030、1058–1128 | 可接受 |
| S6 | 低 | `share_version` 的 `existing` 读取 `src_meta.shared_lines`（1894–1897），本次已保证清理后不含已删线；若外部手工构造 meta 把已删线写回 `shared_lines`，share 会重建——属配置错误，脚本已 poison-pill 防护 | 1894–1897；实测不复活 | 仅记录 |

## 四、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启、未碰现网固件池/板卡/IDH；worktree 无改动；
- 行为验证使用临时 `Config.DATA_DIR/CFG_DIR`（`/media/.../fwdel_verify4`、`/media/.../fwtmp_chk`）、前端 build 使用临时副本（`/media/.../fwdel_build4`），完成后均已删除；pytest 使用夹具 `tmp_path` 隔离。
