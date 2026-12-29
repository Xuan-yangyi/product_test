# 固件池删除固件

## 行为

固件升级页「固件池」列表操作列新增「删除」按钮，用于从固件池移除指定产品线的一个固件版本。

服务层：`backend/services/firmware_manager.py::delete_pool_item(line, version, operator="", reason="")`

- 校验 `line`（`valid_line`）与 `version`（`valid_version`，仅允许字母数字 `. _ -`）。
- 查找该产品线池内同名 archive；不存在 → `PoolItemNotFound`（API 404）。
- 拒绝条件（抛 `PoolDeleteConflict`，API 409，文件不删除）：
  - 该 `line` 有运行中任务（API 层 `_active_tasks(line)` 判断，409）；
  - `version == line_config(line)["version"]`（当前绑定版本，需先解绑/修改配置）；
  - `version == read_applied(line)["version"]`（已 apply 到 TFTP 根，需先 clean/解除 apply）。
- 并发：服务层用 `with _APPLY_LOCK:` 串行化「查状态 + 删索引 + 删文件」，与 apply/dry_run 串行。
- 原子性（先索引后文件）：
  1. 先删除 `firmware_pool_index` 中 `line + filename` 对应行并 commit；
     索引删除失败 → archive/meta 保持不变，抛 `ValueError`（可重试）。
  2. 索引删除成功后再 unlink archive；
     archive unlink 失败 → 索引已删但文件保留，抛 `ValueError`（重试时 `index_removed=0` 仍可删文件）。
  不会出现「索引残留但文件已删」。
  3. archive 删除成功后，`_meta_path(archive)` sidecar 删除为 best-effort：
     meta 删除失败只写 `warnings` / 审计，不改变删除成功结果；`removed_bytes`
     只计实际删除的文件（meta 未删不计入 `bytes`）。
  4. 版本不存在（`PoolItemNotFound` / 404）时，best-effort 清理目标线池目录下
     与 version 同名的孤立 `.meta.json`（扁平与一级版本目录两种布局，不递归），
     避免重试 404 后永久残留，也不误删嵌套同名 meta。
- 删除范围：仅该版本池内 archive 文件 + sidecar + `firmware_pool/index.db` 对应行。
  不删除 TFTP 根、其他版本、`oem_*`。
- 共享包：若 `meta.shared_lines` / 硬链接 `nlink > 1` / `_shared_file_paths` 显示被其它线共享，只删除本线路径（unlink 本路径，不影响其它线的硬链接）；返回值包含 `shared_lines`（已过滤本线自身）、`shared_with`、`note`、`warnings`、`meta_warnings`。
  删除成功后 best-effort 清理其它共享线 meta 的 `shared_lines` 中指向本线的条目（失败只记 `meta_warnings`，不影响删除结果）。
  R2-S/R2-T：清理后无论 identity 是否降级，其它线 `shared_lines` 都必须去掉本线
  （不回滚，避免后续 `share_version` 把已删线硬链接复活）；删除前快照的
  `before_ident`（ok/attested）连同 `archive_size`/`archive_mtime`/`identity_line`/
  `reasons` 写入新 meta 的 `identity` 缓存以保持 identity 不降级；若重算仍降级，
  保留新 `shared_lines` + 写回 identity 缓存并追加 warning（不回滚、不丢弃缓存）。
- 写审计：`add_log(line, version, "delete", "success"|"failed", bytes_=..., operator=..., source="manual", error=...)`；
  成功时 `error` 写入 `reason`（有共享 note/提示时按 `reason；note；warnings` 拼接）；
  所有 failed 路径（不存在/绑定/已 apply/索引失败/文件失败）的 `error` 都以
  `reason；<原错误>` 形式携带请求 reason（无 reason 则保持原错误）（R3）。
- 已知风险（R4，本轮不改）：`dry_run_apply` 不取 `_APPLY_LOCK`，`apply_version`
  的部分预检查在锁外；与并发 delete 的极端交错仍可能发生，后续统一收口。
- 返回：
  ```json
  {
    "line": "SE13",
    "version": "v1.0.0.tgz",
    "removed_bytes": 123456,
    "archive": "/data/.../firmware_pool/SE13/v1.0.0.tgz",
    "shared_lines": [],
    "shared_with": [],
    "nlink": 1,
    "note": "",
    "meta_warnings": [],
    "index_removed": 1
  }
  ```

## API

`DELETE /api/v1/firmware/pool/{line}/{version}?operator=&reason=`

- 非法 `line` / `version` → 400
- 固件版本管理未启用（`firmware.version_management.enabled=false`）→ 409（文案与 apply 一致）
- 不存在 → 404
- 该线有运行中任务 / 已绑定 / 已 apply → 409
- 成功 → `{"code": 0, "data": {...}}`
- 与现有 apply/clean 一致，不增加额外权限模型，保持当前无鉴权口径。

## 前端

`frontend/src/views/FirmwareManageView.vue`：

- 操作列新增「删除」按钮（danger/text），列宽从 300 调整为 370。
- `row.applied` 或 `row.version === cfg.version` 时禁用按钮并 tooltip 说明不可删除原因。
- 点击弹出 `ElMessageBox.confirm`，展示版本、大小与共享信息；确认后调用 DELETE，
  成功后清空已选绑定（若删除的是当前绑定）并刷新 pool/state/logs；失败展示后端 detail。
  请求携带 `reason=UI 手动删除`（写入审计）。
