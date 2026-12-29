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
- 删除范围：仅该版本池内 archive 文件 + `_meta_path(archive)` sidecar + `firmware_pool/index.db` 中 `line + filename` 对应行。
  不删除 TFTP 根、其他版本、`oem_*`。
- 共享包：若 `meta.shared_lines` / 硬链接 `nlink > 1` / `_shared_file_paths` 显示被其它线共享，只删除本线路径（unlink 本路径，不影响其它线的硬链接）；返回值包含 `shared_lines`、`shared_with`、`note`，审计日志 `error` 字段注明仍被哪些线/路径共享。
- 写审计：`add_log(line, version, "delete", "success"|"failed", bytes_=..., operator=..., source="manual", error=...)`。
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
    "index_removed": 1
  }
  ```

## API

`DELETE /api/v1/firmware/pool/{line}/{version}?operator=&reason=`

- 非法 `line` / `version` → 400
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
